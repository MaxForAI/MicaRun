"""Causal, channel-last Wan 2.1 decoder for MicaRun's pinned video pack."""
import json

import mlx.core as mx
import mlx.nn as nn
import numpy as np


class Decoder:
    def __init__(self, folder):
        cfg = json.loads((folder / "vae.json").read_text())
        self.mean = mx.array(cfg["latents_mean"])
        self.std = mx.array(cfg["latents_std"])
        self.cache = {}
        self.weights = {}
        for name, value in mx.load(str(folder / "vae.safetensors")).items():
            if name.startswith(("decoder.", "post_quant_conv.")):
                w = value.astype(mx.float16)
                if name.endswith(".weight"):
                    # Conv kernels in the pack have their input channels second.
                    w = mx.contiguous(mx.moveaxis(w, 1, -1))
                self.weights[name] = w
        mx.eval(*self.weights.values())
        mx.clear_cache()

    def normalize(self, x, key):
        gamma = self.weights[key+".gamma"].reshape(-1)
        return mx.fast.rms_norm(x, gamma, 1e-12)

    def conv(self, x, key):
        kernel = self.weights[key+".weight"]
        bias = self.weights[key+".bias"]
        if kernel.shape[1:-1] in ((1,1), (1,1,1)):
            return x @ kernel.reshape(kernel.shape[0],-1).T + bias
        if kernel.ndim == 4:
            return mx.conv2d(x, kernel, padding=1) + bias
        # Preserve exactly the two preceding inputs of this causal layer.
        saved = self.cache.get(key)
        if saved is None:
            saved = mx.zeros((1,2,*x.shape[2:]), dtype=x.dtype)
        history = mx.concatenate([saved,x], axis=1)
        # Copy the last two slices so a view never retains the entire chunk.
        self.cache[key] = mx.stack([history[:, -2], history[:, -1]], axis=1)
        pad = kernel.shape[2] // 2
        # A direct 3D convolution materializes a very large workspace on Metal.
        # Sum the three temporal taps as batched spatial convolutions instead.
        frames = x.shape[1]
        taps = [mx.conv2d(history[0,i:i+frames], kernel[:,i], padding=pad)
                for i in range(3)]
        return (sum(taps) + bias)[None]

    def residual(self, x, key):
        h = self.conv(nn.silu(self.normalize(x,key+".norm1")), key+".conv1")
        h = self.conv(nn.silu(self.normalize(h,key+".norm2")), key+".conv2")
        if key+".conv_shortcut.weight" in self.weights:
            x = self.conv(x, key+".conv_shortcut")
        return x + h

    def spatial_attention(self, x):
        key = "decoder.mid_block.attentions.0."
        features = self.conv(self.normalize(x,key+"norm"), key+"to_qkv")
        q, k, v = mx.split(features.reshape(-1,1,x.shape[2]*x.shape[3],features.shape[-1]), 3, -1)
        h = mx.fast.scaled_dot_product_attention(q,k,v,scale=x.shape[-1]**-.5)
        return x + self.conv(h.reshape(x.shape),key+"proj")

    def upsample(self, x, key, expand):
        _, count, height, width, channels = x.shape
        if expand:
            y = self.conv(x,key+"time_conv")
            x = y.reshape(1,count,height,width,2,channels).transpose(0,1,4,2,3,5)
            count *= 2
        y = x.reshape(count,height,1,width,1,channels)
        y = mx.broadcast_to(y, (count,height,2,width,2,channels))
        y = self.conv(y.reshape(count,height*2,width*2,channels),key+"resample.1")
        return y[None]

    def chunk(self, latent, first):
        x = self.conv(latent,"post_quant_conv")
        x = self.conv(x, "decoder.conv_in")
        x = self.residual(x, "decoder.mid_block.resnets.0")
        x = self.spatial_attention(x)
        x = self.residual(x, "decoder.mid_block.resnets.1")
        for i in range(2):
            block = f"decoder.up_blocks.{i}."
            for j in range(3):
                x = self.residual(x, block+f"resnets.{j}")
                mx.eval(x, *self.cache.values())
            # The first latent maps to one frame. The two temporal upsamplers
            # start fresh with left zero padding on the second latent.
            x = self.upsample(x, block+"upsamplers.0.", not first)
        # After both temporal upsamplers all further layers are strictly
        # causal and preserve time. Process only one full-sized frame at once.
        mx.eval(x)
        for j in range(x.shape[1]):
            yield self.frame(x[:,j:j+1])

    def frame(self, x):
        for i in (2,3):
            block = f"decoder.up_blocks.{i}."
            for j in range(3):
                x = self.residual(x, block+f"resnets.{j}")
                mx.eval(x, *self.cache.values())
            if i == 2:
                x = self.upsample(x, block+"upsamplers.0.", False)
        x = self.conv(nn.silu(self.normalize(x,"decoder.norm_out")), "decoder.conv_out")
        mx.eval(x, *self.cache.values())
        if not mx.all(mx.isfinite(x)).item():
            raise ValueError("invalid decoder output")
        return np.asarray(mx.round((mx.clip(x[0].astype(mx.float32),-1,1) + 1)*127.5).astype(mx.uint8))

    def decode(self, latents, stream, progress):
        z = latents.transpose(0,2,3,4,1) * self.std + self.mean
        z = z.astype(mx.float16)
        count = 0
        for i in range(z.shape[1]):
            for pixels in self.chunk(z[:,i:i+1], i == 0):
                stream.write(pixels.tobytes())
                count += 1
                progress(count, (z.shape[1]-1)*4+1)
