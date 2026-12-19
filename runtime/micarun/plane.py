"""Progressive affine expert projections on MLX Metal, group size 64."""
from functools import lru_cache
from struct import pack, unpack

import mlx.core as mx


_HEADER = r"""
namespace plane35 {
using namespace metal;

// Expand 16 one-bit corrections to the even bits of a 32-bit word. Each
// two-bit field now lines up with its corresponding field in the base word.
inline uint spread(uint a) {
    a = (a | (a << 8)) & 0x00ff00ffu;
    a = (a | (a << 4)) & 0x0f0f0f0fu;
    a = (a | (a << 2)) & 0x33333333u;
    return (a | (a << 1)) & 0x55555555u;
}

// Each specialization reads exactly the required planes. A SIMD group
// accumulates four adjacent rows. Its 32 lanes cover 512 inputs per pass.
template <int K, int Extra, typename S, typename T>
inline void project(
    const device uint* base, const device ushort* lo, const device ushort* hi,
    const device S* sc, const device S* bias, const device T* x, device T* y,
    uint row, uint lane, uint capacity) {
    const float step = float(1u << (capacity - Extra));
    const float midpoint = (step - 1.0f) * 0.5f;
    const uint4 mask = uint4(3u, 12u, 48u, 192u);
    float acc[4] = {0};
    for (uint k = 0; k < K; k += 512) {
        // Scale the inputs once, so the dot needs no shifts to bring an
        // individual two-bit field down to bit zero.
        const auto px = x + k + 16 * lane;
        float4 v[4];
        float sum = 0;
        #pragma unroll
        for (uint i = 0; i < 4; ++i) {
            const auto p = px + i * 4;
            const float4 a = float4(float(p[0]), float(p[1]), float(p[2]), float(p[3]));
            sum += a.x + a.y + a.z + a.w;
            v[i] = a * float4(1.f, 0.25f, 0.0625f, 0.015625f);
        }
        #pragma unroll
        for (uint r = 0; r < 4; ++r) {
            const uint j = (row + r) * (K / 16) + k / 16 + lane;
            const uint top = base[j];
            uint tail = 0;
            if constexpr (Extra >= 1) tail = spread(lo[j]);
            if constexpr (Extra == 2) tail = (tail << 1) | spread(hi[j]);
            float d = 0;
            #pragma unroll
            for (uint i = 0; i < 4; ++i) {
                uint4 fields = uint4(top >> (i * 8)) & mask;
                if constexpr (Extra > 0)
                    fields = (fields << Extra) | (uint4(tail >> (i * 8)) & mask);
                d += dot(float4(fields), v[i]);
            }
            // Restore the midpoint of the unobserved suffix in code units.
            if constexpr (Extra < 2) d = d * step + sum * midpoint;
            acc[r] += float(sc[j / 4]) * d + float(bias[j / 4]) * sum;
        }
    }
    #pragma unroll
    for (uint r = 0; r < 4; ++r) {
        const float value = simd_sum(acc[r]);
        if (lane == 0) y[r] = T(value);
    }
}
}
"""

_KERNEL = mx.fast.metal_kernel(
    name="progressive35_gather_qmv",
    input_names=["values", "ids", "scores", "lookup", "base", "lo", "hi", "sc", "bias"],
    output_names=["out"],
    header=_HEADER,
    source=r"""
    const uint slot = thread_position_in_grid.y;
    const uint lane = thread_position_in_grid.x & 31u;
    const uint first = (thread_position_in_grid.x >> 5) * 4;
    const uint e = lookup[ids[slot]];
    const uint capacity = uint(e < N3) + uint(e < N4);
    const uint row = e * N + first;
    const auto x = values + (slot / REPEAT) * K;
    auto y = out + slot * N + first;
    const auto lower = reinterpret_cast<const device ushort*>(lo);
    const auto upper = reinterpret_cast<const device ushort*>(hi);
    const float score = (CUT3 == 0 && CUT4 == 0) ? 0.f : float(scores[slot]);
    if (e < N4 && (CUT4 == 0 || score >= as_type<float>(uint(CUT4)))) {
        plane35::project<K, 2>(base, lower, upper, sc, bias, x, y, row, lane, capacity);
    } else if (e < N3 && (CUT3 == 0 || score >= as_type<float>(uint(CUT3)))) {
        plane35::project<K, 1>(base, lower, upper, sc, bias, x, y, row, lane, capacity);
    } else {
        plane35::project<K, 0>(base, lower, upper, sc, bias, x, y, row, lane, capacity);
    }
    """,
)


@lru_cache(maxsize=64)
def _template(k, n, n3, n4, down, threshold3, threshold4):
    if not 0 <= threshold3 <= threshold4 or not 0 < n4 <= n3 <= 256:
        raise ValueError("Expected ordered nonnegative thresholds and 0 < n4 <= n3 <= 256")
    # MLX template arguments accept integers. Preserve the exact float32 cuts
    # without creating per-layer buffers or reading scores back to Python.
    def cut(t):
        return unpack("<i", pack("<f", t))[0] if t else 0

    return [
        ("K", k), ("N", n), ("N3", n3), ("N4", n4),
        ("REPEAT", 1 if down else 8), ("CUT3", cut(threshold3)), ("CUT4", cut(threshold4)),
    ]


def apply(x, idx, scores, rank, base, lo, hi, sc, bias, down, threshold3, threshold4, capacity=None):
    """Project [B,T,K] or [B,T,8,K] to [B,T,8,N], preserving the top-8 order."""
    k, n = x.shape[-1], base.shape[1]
    if k % 512 or n % 8 or idx.shape[-1] != 8:
        raise ValueError("Expected K divisible by 512, N divisible by 8, and top-8 routes")
    n4,n3=capacity or (hi.shape[0],lo.shape[0])
    # In ablations a disabled plane has no allocation. Pass the base address in
    # this unused argument. Both the cutoff and the branch are compile-time.
    if lo is None:
        assert threshold3>1
        lo=base
    if hi is None:
        assert threshold4>1
        hi=base
    return _KERNEL(
        inputs=[x, idx, scores, rank, base, lo, hi, sc, bias],
        template=_template(k, n, n3, n4, down, threshold3, threshold4),
        grid=(n * 8, idx.size, 1),
        threadgroup=(64, 1, 1),
        output_shapes=[(*idx.shape, n)],
        output_dtypes=[x.dtype],
    )[0]
