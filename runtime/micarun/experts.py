"""MicaRun's verified local Qwen3.6-35B-A3B P14 layout. MLX worker only."""
import json
import numpy as np
import mlx.core as mx
import mlx.nn as nn
from mlx.utils import tree_flatten
from mlx_lm.models.activations import swiglu
from mlx_lm.utils import load_model, load_tokenizer
from .elastic import protected_order
from .plane import apply


class Planes(nn.Module):
    def __init__(self, folder, index, rank, depth):
        super().__init__()
        self.rank = mx.array(rank.astype("uint32"))
        self.depth = depth
        self.index = index
        cuts = (0, 8, 16, 32, 96, 144, 208, 256)
        self.paths = tuple(folder/f"L{index:02d}_{a:03d}-{b:03d}_p{4 if a<16 else 3 if a<144 else 2}.safetensors"
                           for a,b in zip(cuts,cuts[1:]))
        self.signature = self.version()
        pieces = [mx.load(str(path)) for path in self.paths]
        def build(key):
            return [self.join(pieces,key,j) if j <= depth+2 else None for j in (0,3,4,1,2)]
        self.gu, self.down = build("gu"), build("down")
        mx.eval(self.rank,*[a for a in self.gu+self.down if a is not None])

    def version(self):
        return tuple((s.st_dev,s.st_ino,s.st_size,s.st_mtime_ns,s.st_ctime_ns)
                     for s in (path.stat(follow_symlinks=False) for path in self.paths))

    @staticmethod
    def join(files, group, bit):
        key = group + str(bit)
        return mx.concatenate([piece[key] for piece in files if key in piece])

    def resize(self, depth):
        if depth == self.depth:
            return 0,0,0
        opened = restored = freed = 0
        if depth > self.depth:
            if self.version() != self.signature:
                raise ValueError("P14 checkpoint changed")
            # Only the first 16 experts have a fourth bit. The next 128
            # have three. A two-level promotion shares its two common files.
            opened = 2 if self.depth == 1 else 5
            parts = [mx.load(str(path)) for path in self.paths[:opened]]
            for i in range(self.depth+1,depth+1):
                upper = self.join(parts,"gu",i+2)
                lower = self.join(parts,"down",i+2)
                mx.eval(upper,lower)
                restored += upper.nbytes + lower.nbytes
                self.gu[i], self.down[i] = upper,lower
        else:
            for i in range(depth+1,self.depth+1):
                freed += self.gu[i].nbytes + self.down[i].nbytes
                self.gu[i] = self.down[i] = None
        self.depth = depth
        return opened,restored,freed

    def __call__(self,x,indices,scores):
        indices, scores = mx.contiguous(indices), mx.contiguous(scores)
        params = (0 if self.depth>=1 else 2, 0 if self.depth==2 else 2, (16,144))
        v = apply(x,indices,scores,self.rank,*self.gu,False,*params)
        h = swiglu(v[...,:512],v[...,512:])
        return apply(h,indices,scores,self.rank,*self.down,True,*params)


class Routed(nn.Module):
    def __init__(self, original, planes):
        super().__init__()
        if original.sharding_group is not None or not original.norm_topk_prob or original.top_k!=8:
            raise ValueError("Unsupported expert routing")
        self.gate = original.gate
        self.shared_expert = original.shared_expert
        self.shared_expert_gate = original.shared_expert_gate
        self.switch_mlp = planes

    def __call__(self,x):
        gates = mx.softmax(self.gate(x),axis=-1,precise=True)
        indices = mx.stop_gradient(mx.argpartition(gates,kth=-8,axis=-1)[...,-8:])
        scores = mx.take_along_axis(gates,indices,axis=-1)
        scores = scores / scores.sum(axis=-1,keepdims=True)
        mixed = (self.switch_mlp(x,indices,scores)*scores[...,None]).sum(axis=-2)
        return mixed + mx.sigmoid(self.shared_expert_gate(x))*self.shared_expert(x)


class ElasticExperts:
    def __init__(self, layers, level):
        self.banks = [layer.mlp.switch_mlp for layer in layers]
        self.level = level

    def apply(self, level):
        # Lose the top refinement first. Only selected middle blocks give up
        # their third bit. A global 2-bit floor is excluded from auto mode.
        floor = set(protected_order(40)[:(0,8,20)[level]])
        opened = restored = freed = 0
        for i,bank in enumerate(self.banks):
            count,added,dropped = bank.resize(0 if i in floor else 1 if level else 2)
            opened += count
            restored += added
            freed += dropped
        self.level = level
        return {"layers": list(range(40)) if level else [], "floorLayers": sorted(floor),
                "openedShards":opened, "restoredPlaneBytes":restored, "freedPlaneBytes":freed,
                "bits": 3 if level else 4, "layerCount": 40, "baseBits": 4, "scope": "experts"}


def trunk_and_ranks(folder):
    order = np.array(json.loads((folder/"order.json").read_text()))
    if order.shape != (40,256) or not np.all(np.sort(order,axis=1)==np.arange(256)):
        raise ValueError("Invalid P14 rank table")
    ranks = order.argsort(axis=1)
    model,config = load_model(folder,lazy=True,strict=False)
    trunk = {k:w for k,w in tree_flatten(model.parameters()) if ".switch_mlp." not in k}
    if sum(x.nbytes for x in trunk.values())!=1389394176 or set(trunk)!=set(
            mx.load(str(folder/"model.safetensors"))):
        raise ValueError("Unexpected shared trunk")
    mx.eval(trunk)
    layers = model.model.layers
    if len(layers)!=40:
        raise ValueError("Unexpected P14 layer count")
    tokenizer = load_tokenizer(folder,tokenizer_config_extra={"trust_remote_code":False,
                                "local_files_only":True},eos_token_ids=config.get("eos_token_id"))
    return model,tokenizer,ranks


def load_p14(folder, level=0):
    model,tokenizer,ranks = trunk_and_ranks(folder)
    layers = model.model.layers
    floor = set(protected_order(40)[:(0,8,20)[level]])
    for i,layer in enumerate(layers):
        depth = 0 if i in floor else 1 if level else 2
        layer.mlp = Routed(layer.mlp, Planes(folder,i,ranks[i],depth))
        mx.clear_cache()
    model.eval()
    mx.eval(model.parameters())
    return model,tokenizer,ElasticExperts(layers,level)
