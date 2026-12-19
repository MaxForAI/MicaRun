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
