"""Model-specific local speech prompts and memory-bounded decoding."""
import re


def fish_text(text, instructions):
    """S2 Pro uses inline cues. A system style prompt may itself be spoken."""
    cue = " ".join(instructions.split())
    if not cue:
        return text
    if not re.fullmatch(r"(?:\[[^][\n]+\]\s*)+", cue):
        cue = "[" + cue.replace("[", "（").replace("]", "）") + "]"
    return cue + text


def prepare_fish_decoder(codec):
    """Discard reference-audio layers after loading the verified Fish S2 Pro DAC."""
    if not codec.causal or codec.sample_rate != 44100 or codec.frame_length != 2048:
        raise ValueError("Unexpected Fish S2 Pro codec")
    # Text-only synthesis uses streaming_step -> decode_step, which consumes
    # the codebooks, post_module, upsample and decoder. Never trim a codec
    # that is expected to encode a reference recording.
    del codec.encoder
    del codec.quantizer.pre_module
    del codec.quantizer.downsample


class VoxDecoder:
    # At 25 frames/s, this bounds each decode to 5.12 seconds of speech plus
    # the left context. The MLX limit is a per-process guideline, not a cap.
    window = 128
    memory_hint = 3400 * 1024**2

    def __init__(self, vae):
        self.vae = vae
        self.latent_dim = vae.latent_dim
        self.decode_chunk_size = vae.decode_chunk_size
        rates = tuple(vae.config.decoder_rates)
        if (rates != (8, 6, 5, 2, 2, 2) or self.decode_chunk_size != 1920 or
                vae.config.use_noise_block):
            raise ValueError("Unexpected VoxCPM2 audio decoder")
        # Receptive field of the 7-tap output convolution and the three
        # dilated residual convolutions per block. Each transpose convolution
        # sees one extra frame at its left edge. Include the 7-tap input layer.
        history = 6
        for stride in reversed(rates):
            history = (history + 6*(1+3+9) + stride - 1)//stride + 1
        self.history = history + 6

    def decode(self, z, sr_cond=None):
        import mlx.core as mx

        if z.shape[1] <= self.window:
            return self.vae.decode(z, sr_cond)
        mx.eval(z)
        audio = []
        for i in range(0, z.shape[1], self.window):
            start = max(0, i-self.history)
            frame = self.vae.decode(z[:, start:i+self.window, :], sr_cond)
            # The odd-stride transposed convolution adds a short right tail.
            # Retain that padding only once, at the end of the entire utterance.
            offset = (i-start)*self.decode_chunk_size
            stop = offset+self.window*self.decode_chunk_size if i+self.window < z.shape[1] else None
            keep = frame[:, offset:stop]
            mx.eval(keep)
            audio.append(keep)
        return mx.concatenate(audio, axis=1)

    def incremental(self, patches, first=4, following=5):
        """Decode causal patches while the text model is still running.

        Four patches cover 0.64 s, including typical leading silence. Two
        can deliver an empty-sounding packet before the next decode.
        Each item is (B x patch_frames x features, final). Bound the history
        even for very long sentences. Do not emit convolution padding twice.
        """
        import mlx.core as mx

        pending, left = [], None
        target = first
        for patch, final in patches:
            pending.append(patch)
            if not final and len(pending) < target:
                continue
            n = left.shape[1] if left is not None else 0
            joined = mx.concatenate(([left] if n else []) + pending, axis=1)
            stop = None if final else joined.shape[1]*self.decode_chunk_size
            audio = self.vae.decode(joined)[:, n*self.decode_chunk_size:stop].reshape(-1)
            left = joined[:, -self.history:, :]
            mx.eval(audio, left)
            pending.clear()
            target = following
            yield audio


def vox_patches(model, text, style, limit, *, steps=10):
    """Text-only VoxCPM2 generation using the bundled MLX Audio model layers.

    Keep both autoregressive caches across chunks. With no audio prompt every
    prefill position is text, so the reference feature and FSQ masks are zero.
    """
    import mlx.core as mx
    import mlx.nn as nn

    encoded = model._tokenize(f"({style}){text}" if style else text)
    tokens = mx.array([encoded + [model.audio_start_token]], dtype=mx.int32)
    cfg = model.args.lm_config
    text_embed = model.base_lm.embed_tokens(tokens) * (cfg.scale_emb if cfg.use_mup else 1.0)
    hidden, primary = model.base_lm(inputs_embeds=text_embed)
    fusion = model.fusion_concat_proj(mx.concatenate([hidden, mx.zeros_like(hidden)], axis=-1))
    extra, secondary = model.residual_lm(inputs_embeds=fusion)
    context = mx.zeros((1, model.audio_vae.latent_dim, model.patch_size))
    for index in range(limit):
        last = hidden[:, -1]
        control = mx.concatenate([model.lm_to_dit_proj(last),
                                  model.res_to_dit_proj(extra[:, -1])], axis=-1)
        stop = mx.argmax(model.stop_head(nn.silu(model.stop_proj(last))), axis=-1)
        context = model.feat_decoder.sample(mu=control, n_timesteps=steps, patch_size=model.patch_size,
                                            cond=context, cfg_value=2.0)
        frames = context.transpose(0, 2, 1)
        mx.async_eval(stop, frames)
        final = index+1 == limit or (index>2 and stop.item()==1)
        yield frames, final
        if final:
            return
        feature = model.feat_encoder(frames[:, None].astype(text_embed.dtype))
        features = model.enc_to_lm_proj(feature)
        hidden, primary = model.base_lm(inputs_embeds=features, cache=primary)
        hidden = model.fsq_layer(hidden)
        fusion = model.fusion_concat_proj(mx.concatenate([hidden, features], axis=-1))
        extra, secondary = model.residual_lm(inputs_embeds=fusion, cache=secondary)
