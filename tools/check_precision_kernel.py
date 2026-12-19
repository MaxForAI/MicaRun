"""Run with the application MLX interpreter on Apple Silicon."""
from pathlib import Path
import sys

import mlx.core as mx

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"runtime"))
from micarun.affine_fit import fit_affine


def check(dtype, bits, groups):
    x=mx.random.normal((113,groups*64))
    # Odd row counts, constant groups, outliers and repeated source levels.
    x=mx.concatenate([x,mx.zeros((1,groups*64)),mx.ones((1,groups*64)),
                      mx.full((1,groups*64),-0.23),mx.random.normal((1,groups*64))*15]).astype(dtype)
    x=mx.dequantize(*mx.quantize(x,group_size=64,bits=4),group_size=64,bits=4)
    original=mx.quantize(x,group_size=64,bits=bits)
    result=fit_affine(mx,x,original,bits)
    assert all(a.shape==b.shape and a.dtype==b.dtype for a,b in zip(original,result,strict=True))
    def errors(p):
        rebuilt=mx.dequantize(*p,group_size=64,bits=bits)
        delta=rebuilt.astype(mx.float32)-x.astype(mx.float32)
        return mx.sum(mx.square(delta.reshape(-1,64)),axis=-1)
    a,b=errors(original),errors(result)
    assert mx.all(mx.isfinite(b)).item()
    assert mx.all(b<=a).item(), mx.max(b-a).item()
    assert mx.sum(b).item()<mx.sum(a).item()
    if groups>=4:
        # Check the actual packed-matrix path as well as the decoder.
        v=mx.random.normal((1,x.shape[1])).astype(dtype)
        w=mx.dequantize(*result,group_size=64,bits=bits)
        ref=v.astype(mx.float32) @ w.T.astype(mx.float32)
        got=mx.quantized_matmul(v,*result,group_size=64,bits=bits)
        relative=mx.linalg.norm(ref-got.astype(mx.float32))/mx.linalg.norm(ref)
        assert relative.item()<.025, relative.item()
    print(dtype,bits,groups,"ratio",round((mx.sum(b)/mx.sum(a)).item(),5))


if __name__=="__main__":
    mx.random.seed(47)
    for dtype in (mx.bfloat16,mx.float16):
        for bits in (3,4,6):
            for groups in (1,5,64):
                check(dtype,bits,groups)
