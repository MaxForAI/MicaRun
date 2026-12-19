"""MLX inference for pinned FastMetal 1.3B QAD and FastWan 2.1 packs.

The encoder streams from the local quantized UMT5 file. Three noise estimates
use the same resident DiT. The decoder processes one latent frame at a time.
See docs/video-generation.md for formats, equations, sources and limitations.
"""
import json
import math
import os
import time

import mlx.core as mx
import mlx.nn as nn
import numpy as np
from tokenizers import Tokenizer

from .motion_spec import fastwan_name
from .routing import FASTMETAL, FASTWAN


def buckets(length):
    pos = np.arange(length)
    delta = pos[None, :] - pos[:, None]
    distance = np.abs(delta)
    steps = 8 * np.log(np.maximum(8, distance)/8) / math.log(16)
    codes = np.where(distance < 8, distance, np.minimum(15, 8 + steps.astype(int)))
    return mx.array((codes + 16 * (delta > 0)).astype(np.int32))


class EncoderFile:
    """Read the verified UMT5 tensor layout without a NumPy BF16 dependency.

    Read packed words or 16-bit scale bits exactly, then reinterpret on MLX.
    The caller has already checked the digest and the revision of this file.
    """
    def __init__(self, handle):
        self.fd = handle.fileno()
        length = int.from_bytes(handle.read(8), "little")
        if not 0 < length <= 2*1024**2:
            raise ValueError("invalid header size")
        self.base = length+8
        self.header = json.loads(handle.read(length))
        self.size = os.fstat(self.fd).st_size

    def read(self, key, rows=None):
        item = self.header[key]
        shape = item["shape"]
        start, end = item["data_offsets"]
        dtype = {"BF16":np.dtype("<u2"), "U32":np.dtype("<u4"), "F32":np.dtype("<f4")}[item["dtype"]]
        if (not 0 <= start < end <= self.size-self.base or
                end-start != math.prod(shape)*dtype.itemsize):
            raise ValueError("invalid tensor layout")
        if rows is not None:
            row = math.prod(shape[1:])*dtype.itemsize
            if any(i<0 or i>=shape[0] for i in rows):
                raise ValueError("token out of range")
            data = b"".join(os.pread(self.fd,row,self.base+start+i*row) for i in rows)
            shape = [len(rows), *shape[1:]]
        else:
            data = os.pread(self.fd,end-start,self.base+start)
        packed = mx.array(np.frombuffer(data,dtype=dtype).reshape(shape))
        return packed.view(mx.bfloat16) if item["dtype"] == "BF16" else packed


def encode(folder, prompt, progress):
    # No implicit hub resolution, user-supplied model classes or text enhancer.
    tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
    ids = tokenizer.encode(" ".join(prompt.split()), add_special_tokens=False).ids
    ids = ids[:511] + [1]
    if len(ids) < 2:
        raise ValueError("empty prompt")
    with (folder / "umt5.safetensors").open("rb") as source:
        read = EncoderFile(source).read

        def embeddings(name):
            return read("token_embedding." + name, ids)

        def linear(x, key):
            return mx.quantized_matmul(x, read(key + ".weight"), read(key + ".scales"),
                                       read(key + ".biases"), bits=8, group_size=64)

        # The embedding table alone is over 1 GiB. Read only prompt rows.
        x = mx.dequantize(embeddings("weight"), embeddings("scales"),
                          embeddings("biases"), bits=8, group_size=64)[None, :, :]
        codes = buckets(len(ids))
        for i in range(24):
            block = f"blocks.{i}."
            u = mx.fast.rms_norm(x, read(block+"norm1.weight"), 1e-6)
            bias = read(block+"pos_embedding.embedding.weight")[codes].transpose(2,0,1)
            q, k, v = [linear(u, block+"attn."+key).reshape(1,-1,64,64).transpose(0,2,1,3)
                       for key in "qkv"]
            # T5 scales q at training time. No additional 1/sqrt(d) here.
            h = mx.fast.scaled_dot_product_attention(q, k, v, scale=1., mask=bias[None])
            x = x + linear(h.transpose(0,2,1,3).reshape(1,-1,4096), block+"attn.o")
            u = mx.fast.rms_norm(x, read(block+"norm2.weight"), 1e-6)
            gated = nn.gelu_approx(linear(u, block+"ffn.gate.layers.0"))
            x = x + linear(gated * linear(u, block+"ffn.fc1"), block+"ffn.fc2")
            # No previous layer's weights stay live while fetching the next.
            mx.eval(x)
            progress(i+1, 24)
        x = mx.fast.rms_norm(x, read("norm.weight"), 1e-6).astype(mx.float16)
        mx.eval(x)
    return mx.pad(x, [(0,0), (0,512-len(ids)), (0,0)])


def positions(shape):
    axes = np.indices(shape).reshape(3,-1)
    parts = [a[:,None] * 10000.**(-np.arange(n)/n) for a,n in zip(axes,(22,21,21))]
    phase = mx.array(np.concatenate(parts, axis=1).astype(np.float32))[None,:,None,:]
    return mx.cos(phase), mx.sin(phase)


def rotate(x, cos, sin):
    pairs = x.astype(mx.float32).reshape(*x.shape[:-1],64,2)
    a, b = pairs[...,0], pairs[...,1]
    y = mx.stack([a*cos-b*sin, b*cos+a*sin], axis=-1)
    return y.reshape(x.shape).astype(x.dtype)


STEPS = (1000, 757, 522)


def sigma(timestep):
    grid = np.arange(1000, 0, -1) / 1000
    shifted = 8*grid / (1 + 7*grid)
    return float(shifted[np.argmin(np.abs(shifted*1000 - timestep))])


def noise(seed, step, shape):
    # Independent keys let a restarted process skip all earlier draws.
    return mx.random.normal(shape, key=mx.random.key((seed + step) & 0xffffffff))


def norm(x, scale, shift):
    y = mx.fast.layer_norm(x.astype(mx.float32), None, None, 1e-6)
    return (y * (1 + scale) + shift).astype(mx.float16)


def fastwan_weights(path):
    """Convert one dense Diffusers tensor at a time. Never hold a full FP32 DiT."""
    weights = {}
    with path.open("rb") as source:
        tensors = EncoderFile(source)
        for key, meta in tensors.header.items():
            name = fastwan_name(key)
            if name is None:
                continue
            if meta["dtype"] != "F32" or name in weights:
                raise ValueError("unexpected FastWan tensor")
            value = tensors.read(key).astype(mx.float16)
            if key == "patch_embedding.weight":
                value = value.reshape(1536, 64)
            mx.eval(value)
            weights[name] = value
    return weights


class Denoiser:
    def __init__(self, folder, text, shape, model=FASTMETAL):
        self.reduced = set()
        self.dense = model == FASTWAN
        path = folder / "dit.safetensors"
        self.w = fastwan_weights(path) if self.dense else mx.load(str(path))
        self.shape = shape
        self.grid = (shape[2], shape[3]//2, shape[4]//2)
        self.rotation = positions(self.grid)
        h = self.linear(text, "condition_embedder.text_embedder.linear_1")
        self.text = self.linear(nn.gelu_approx(h), "condition_embedder.text_embedder.linear_2")
        mx.eval(self.text)

    def reduce_tail(self):
        """One-way change for the last step. This worker exits after the step."""
        if self.dense or self.reduced:
            raise ValueError("Repeated low-bit conversion")
        mx.eval(*self.w.values())
        mx.synchronize()
        mx.clear_cache()
        before = mx.get_active_memory()
        start = time.monotonic()
        for i in range(7,23):
            for projection in ("in","out"):
                key = f"blocks.{i}.ffn.fc_{projection}"
                names = [key+".weight"+ext for ext in ("",".scales",".biases")]
                values = mx.quantize(mx.dequantize(*(self.w[k] for k in names),
                                     bits=8,group_size=64), bits=6,group_size=64)
                mx.eval(*values)
                self.w.update(zip(names,values))
                self.reduced.add(key)
        mx.synchronize()
        mx.clear_cache()
        return dict(level=1, bits=6, baseBits=8, scope="video", layers=list(range(7,23)),
                    layerCount=30, at=3, before=before, after=mx.get_active_memory(),
                    elapsedMs=round((time.monotonic()-start)*1000))

    def linear(self, x, key):
        prefix = key + ".weight"
        if self.dense:
            return mx.addmm(self.w[key+".bias"], x.astype(mx.float16), self.w[prefix].T)
        y = mx.quantized_matmul(x, self.w[prefix], self.w[prefix+".scales"],
                               self.w[prefix+".biases"], group_size=64, bits=6 if key in self.reduced else 8)
        return y + self.w[key+".bias"]

    def condition(self, t):
        phase = t * mx.exp(mx.arange(128, dtype=mx.float32)*(-math.log(10000)/128))
        vec = mx.concatenate([mx.cos(phase), mx.sin(phase)])[None].astype(mx.float16)
        prefix = "condition_embedder."
        x = self.linear(vec, prefix+"time_embedder.linear_1")
        y = self.linear(nn.silu(x), prefix+"time_embedder.linear_2")
        shifts = self.linear(nn.silu(y), prefix+"time_proj").reshape(1,6,1536)
        return y[:,None,:], shifts.astype(mx.float32)

    def attention(self, x, prefix, cross=False):
        source = self.text if cross else x
        def project(value, which):
            v = self.linear(value, prefix+"to_"+which)
            if which != "v":
                v = mx.fast.rms_norm(v, self.w[prefix+"norm_"+which+".weight"], 1e-6)
            v = v.reshape(1,-1,12,128)
            if not cross and which != "v":
                v = rotate(v, *self.rotation)
            return v.transpose(0,2,1,3)
        h = mx.fast.scaled_dot_product_attention(project(x,"q"), project(source,"k"),
                                                project(source,"v"), scale=128**-.5)
        return self.linear(h.transpose(0,2,1,3).reshape(1,-1,1536), prefix+"to_out")

    def block(self, x, mods, prefix):
        a, b, c, d, e, f = mx.split(self.w[prefix+"scale_shift_table"] + mods, 6, 1)
        x = x + c * self.attention(norm(x,b,a), prefix)
        affine = prefix + "self_attn_residual_norm.norm."
        h = mx.fast.layer_norm(x, self.w[affine+"weight"].astype(mx.float32),
                               self.w[affine+"bias"].astype(mx.float32), 1e-6)
        x = x.astype(mx.float16) + self.attention(h.astype(mx.float16), prefix+"attn2.", True)
        h = nn.gelu_approx(self.linear(norm(x,e,d), prefix+"ffn.fc_in"))
        return (x + f * self.linear(h, prefix+"ffn.fc_out")).astype(mx.float16)

    def step(self, z, seed, index, progress):
        t, h, w = self.grid
        timecode, mods = self.condition(STEPS[index])
        patches = z.astype(mx.float16).reshape(1,16,t,h,2,w,2).transpose(0,2,3,5,1,4,6)
        x = self.linear(patches.reshape(1,-1,64), "patch_embedding")
        for i in range(30):
            x = self.block(x, mods, f"blocks.{i}.")
            if i % 2:
                mx.eval(x)
                progress(i+1, 30)
        shift, scale = mx.split(timecode+self.w["scale_shift_table"], 2, axis=1)
        pred = self.linear(norm(x,scale,shift), "proj_out").reshape(1,t,h,w,2,2,16)
        velocity = pred.transpose(0,6,1,2,4,3,5).reshape(self.shape)
        clean = z - sigma(STEPS[index]) * velocity.astype(mx.float32)
        if index + 1 == len(STEPS):
            return clean
        amount = sigma(STEPS[index+1])
        return (1-amount)*clean + amount*noise(seed, index+1, self.shape)
