"""Specialize the pinned Fish S2 Pro text-to-speech route for one utterance."""


def lightweight_layers(decoder):
    """Repack only the two autoregressive stacks in this private worker.

    Keep the input embeddings, output head and audio codec at source precision.
    Materialize one matrix at a time so the full-precision model is never resident.
    """
    import mlx.core as mx
    import mlx.nn as nn

    count = 0
    for layer in decoder.layers + decoder.fast_layers:
        for op in layer.modules():
            if not isinstance(op, nn.QuantizedLinear):
                continue
            if (op.bits, op.group_size, op.mode) != (8, 64, "affine"):
                raise ValueError("Unexpected Fish linear format")
            dense = mx.dequantize(op.weight, op.scales, op.biases, group_size=64, bits=8)
            weight, scales, biases = mx.quantize(dense, group_size=64, bits=4)
            mx.eval(weight, scales, biases)
            op.weight, op.scales, op.biases, op.bits = weight, scales, biases, 4
            del dense
            count += 1
    if count != 200:
        raise ValueError("Unexpected Fish transformer layout")
    mx.clear_cache()


class SpeechEmbedding:
    """Full input vocabulary, sparse output projection for speech.

    Fish only permits the semantic IDs and the message terminator at output.
    Keep their original positions in the logits array so masking, sampling,
    repetition handling and the seeded random stream are unchanged.
    """
    def __init__(self, base, first, last):
        self.base = base
        self.begin = first // 64 * 64
        self.end = min(base.weight.shape[0], (last//64 + 1)*64)
        self.right = base.weight.shape[0] - self.end
        if not 0 <= self.begin <= first <= last < self.end:
            raise ValueError("Incompatible Fish speech token range")

    def __call__(self, ids):
        return self.base(ids)

    def as_linear(self, x):
        import mlx.core as mx
        embed = self.base
        rows = slice(self.begin, self.end)
        scores = mx.quantized_matmul(x, embed.weight[rows], scales=embed.scales[rows],
                                     biases=embed.biases[rows], group_size=embed.group_size,
                                     bits=embed.bits, mode=embed.mode, transpose=True)
        return mx.pad(scores[:, -1:, :], [(0,0)]*(x.ndim-1)+[(self.begin,self.right)])


def prepare_speech_model(network):
    from mlx_audio.lm.models.cache import KVCache
    from mlx_audio.tts.models.fish_qwen3_omni.tokenizer import IM_END_TOKEN

    decoder = network.model
    stop = network.tokenizer.get_token_id(IM_END_TOKEN)
    lo, hi = network.config.semantic_start_token_id, network.config.semantic_end_token_id
    decoder.embeddings = SpeechEmbedding(decoder.embeddings, min(stop,lo), max(stop,hi))
    # Each fast cache is discarded at the next semantic frame. Size it for
    # the fixed number of codebooks, not a long text context.
    count = len(decoder.fast_layers)
    capacity = decoder.num_codebooks

    def fast_cache():
        layers = [KVCache() for _ in range(count)]
        for layer in layers:
            layer.step = capacity
        return layers
    decoder.make_fast_cache = fast_cache


def code_batches(sequence):
    """Short first packet (~279 ms at normal speed), then ~743 ms each."""
    from itertools import islice
    frames = iter(sequence)
    count = 6
    while batch := list(islice(frames, count)):
        yield batch
        count = 16


def streamed_fish(model, text, speed, limit):
    """Decode a short first packet, then amortize codec work over longer packets."""
    import mlx.core as mx
    from mlx_audio.tts.models.fish_qwen3_omni.prompt import Message, TextPart
    from mlx_audio.tts.models.fish_qwen3_omni.fish_speech import _adjust_speed

    batches = model._split_generation_text(text, 300)
    if len(batches) != 1:
        # Preserve upstream conversation history for multi-speaker turns.
        for piece in model.generate(text=text, max_tokens=limit, verbose=False, stream=True,
                                    speed=speed, streaming_interval=.5):
            if int(piece.sample_rate) != 44100:
                raise ValueError("Invalid speech rate")
            if piece.audio.size:
                yield piece.audio
        return
    prompt = model._build_conversation([], [])
    prompt.append(Message(role="user", parts=[TextPart(batches[0])],
                          add_im_start=True, add_im_end=True))
    model.codec.reset_streaming_state()
    # Use the pinned model's normal sampler and causal codec state. The chunk
    # plan stays fixed on replay, including after memory-pressure eviction.
    sequence = model._iter_codes_for_batch(conversation=prompt, batch_text=batches[0],
                                           max_new_tokens=limit, top_p=.7,
                                           top_k=30, temperature=.7)
    for frames in code_batches(sequence):
        codes = mx.stack(frames, axis=1).astype(mx.int32)
        yield _adjust_speed(model.codec.streaming_step(codes[None])[0, 0], speed)
