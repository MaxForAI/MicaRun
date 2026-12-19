"""Offline 4 → 3 bit recalibration. Imported only in the conversion child."""
from functools import lru_cache


_SOURCE = r"""
    // One SIMD group shares a scale and a bias for 64 consecutive weights.
    const uint i = thread_position_in_grid.x;
    const uint g = i / 32;
    const uint lane = i % 32;
    const float2 x = float2(src[i * 2], src[i * 2 + 1]);
    const float mu = simd_sum(x.x + x.y) * (1.f / 64.f);
    const float lo = simd_min(min(x.x,x.y));
    const float hi = simd_max(max(x.x,x.y));
    const float limit = float((1u << Bits) - 1u);
    float s = float(scales[g]);
    float b = float(biases[g]);
    // Native MLX codes are also a candidate. Use the rounded, stored
    // coefficients when comparing reconstruction errors.
    float2 codes = float2(raw[i * 2], raw[i * 2 + 1]);
    float2 err = (s * codes + b) - x;
    float best = simd_sum(dot(err,err));
    float2 champion = codes;
    float winScale = s;
    float winBias = b;
    if (hi > lo) {
        for (uint seed = 0; seed < Seeds; ++seed) {
            if (seed > 0) {
                float factor = 1.f - float(seed-1) * 0.055f;
                s = (hi - lo) * factor / limit;
                b = mu + (lo - mu) * factor;
            }
            for (uint step = 0; step < Steps; ++step) {
                if (seed || step)
                    codes = clamp(rint((x-b)/s),float2(0),float2(limit));
                const float sum = simd_sum(codes.x+codes.y);
                const float var = simd_sum(dot(codes,codes)) - sum*sum*(1.f/64.f);
                const float cov = simd_sum(dot(x,codes)) - mu*sum;
                if (var <= 0.f) break;
                s = float(T(cov/var));
                if (s==0.f || !isfinite(s)) break;
                b = float(T(mu - s*sum*(1.f/64.f)));
                err = (s * codes + b) - x;
                float error = simd_sum(dot(err,err));
                if (error<best) {
                    best = error;
                    champion = codes;
                    winScale = s;
                    winBias = b;
                }
            }
        }
    }
    // MLX uses a little-endian bitstream, including 3 and 6 bit groups.
    const uint pair = uint(champion.x) | (uint(champion.y) << Bits);
    const uint pos = lane * (2*Bits);
    const uint word = pos / 32;
    const uint shift = pos % 32;
    const uint left = pair << shift;
    const uint right = shift == 0 ? 0u : pair >> (32u-shift);
    for (uint j=0;j<2*Bits;++j) {
        uint out = simd_sum(j==word ? left : (j==word+1 ? right : 0u));
        if(lane==0) result[g*(2*Bits)+j]=out;
    }
    if (lane==0) {
        outScale[g]=T(winScale);
        outBias[g]=T(winBias);
    }
"""


@lru_cache(maxsize=1)
def refine_kernel():
    import mlx.core as mx
    return mx.fast.metal_kernel(
        name="mica_fit_groups",input_names=["src","raw","scales","biases"],
        output_names=["result","outScale","outBias"],source=_SOURCE)


def fit_affine(mx, values, packed, bits):
    if values.ndim != 2 or values.shape[-1] % 64 or bits not in (3,4,6):
        raise ValueError("Expected a supported matrix with complete 64-value groups")
    weight, scales, biases = packed
    raw = mx.dequantize(weight,mx.ones_like(scales),mx.zeros_like(biases),
                        group_size=64,bits=bits,mode="affine")
    trial = refine_kernel()(
        inputs=[values,raw,scales,biases],
        template=[("T",values.dtype),("Bits",bits),("Seeds",6),("Steps",3)],
        grid=(scales.size*32,1,1),threadgroup=(128,1,1),
        output_shapes=[weight.shape,scales.shape,biases.shape],
        output_dtypes=[weight.dtype,scales.dtype,biases.dtype])
    # Quantizing the scale and bias also rounds the final reconstruction.
    # Re-evaluate with the packaged MLX decoder, preserving native codes on
    # ties, nonfinite values and any regression in the group's squared error.
    shape = (*scales.shape, 64)
    def loss(p):
        decoded = mx.dequantize(*p, group_size=64, bits=bits, mode="affine")
        diff = decoded.astype(mx.float32) - values.astype(mx.float32)
        return mx.sum(mx.square(diff.reshape(shape)),axis=-1)
    improved = loss(trial) < loss(packed)
    words = (*scales.shape, 2*bits)
    code = mx.where(improved[...,None], trial[0].reshape(words), weight.reshape(words))
    return (code.reshape(weight.shape), mx.where(improved,trial[1],scales),
            mx.where(improved,trial[2],biases))
