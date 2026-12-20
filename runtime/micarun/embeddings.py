"""Stateless last-hidden-layer features from a fixed local text checkpoint.

These general text features are not a tuned retrieval model. Each text is
evaluated without padding, chat template, generation or cross-input KV state.
"""
import base64
import math
import struct

from .api_inputs import need, object_from, safe_data
from .planner import DEFAULT_MODEL
from .selection import member

PATH=b"/v1/embeddings"
MAX_INPUTS=16
MAX_TOKENS=512
TOTAL_TOKENS=4096
MAX_WIDTH=16384


def request(body,default,models):
    data=object_from(body,{"model","input","encoding_format"})
    texts=data.get("input")
    if isinstance(texts,str):
        texts=[texts]
    need(isinstance(texts,list) and 1<=len(texts)<=MAX_INPUTS and
         all(isinstance(t,str) and t.strip() and "\x00" not in t and len(t)<=8192 for t in texts),
         "每次可输入 1 至 16 段非空文本，每段不超过 8192 字符。")
    encoding=data.get("encoding_format","float")
    need(encoding in ("base64","float"),"encoding_format 需为 float 或 base64。")
    model=data.get("model",default)
    if model=="auto":
        # Stable features matter more than dynamically changing the model for
        # each query. A disabled starter is never used behind the user's back.
        need(DEFAULT_MODEL in models and member(models[DEFAULT_MODEL]),
             "已从自动候选移除内置模型，请明确指定向量模型。")
        model=DEFAULT_MODEL
    messages=[dict(role="user",content=t) for t in texts]
    args=safe_data("chat",model=model,messages=messages,temperature=0,maxTokens=1)
    args.update(embedding=True,precision="source")
    return args,encoding


def output(result,encoding):
    rows=[]
    width=None
    for i,data in enumerate(result["vectors"]):
        binary=base64.b64decode(data,validate=True)
        width=width or len(binary)
        need(len(binary)==width and 0<width<=MAX_WIDTH*4 and width%4==0,"向量维度无效。",422)
        values=struct.unpack("<%df"%(width//4),binary)
        need(math.isclose(sum(x*x for x in values),1.,abs_tol=.001),"模型返回了无效的向量。",422)
        rows.append(dict(object="embedding",index=i,embedding=values if encoding=="float" else data))
    count=result["promptTokens"]
    return dict(object="list",model=result["model"],data=rows,
                usage=dict(prompt_tokens=count,total_tokens=count))


def embed(model,tokenizer,task,context,emit):
    """Worker-only entry. The scheduler can cancel by stopping this worker."""
    import mlx.core as mx
    network=getattr(model,"language_model",model)
    decoder=getattr(network,"model",None)
    args=getattr(network,"args",None)
    width=getattr(args,"hidden_size",None)
    if (not callable(decoder) or not getattr(decoder,"layers",None) or not hasattr(decoder,"embed_tokens")
        or type(width) is not int or not 0<width<=MAX_WIDTH):
        emit("error",message="这个模型不提供可核对的文本隐藏层，请选择其他对话模型。")
        return
    try:
        rows=[tokenizer.encode(item["content"],add_special_tokens=False) for item in task["messages"]]
        count=sum(len(x) for x in rows)
        if (not 1<=len(rows)<=MAX_INPUTS or count>TOTAL_TOKENS or
                any(not 1<=len(x)<=min(MAX_TOKENS,context) for x in rows)):
            emit("error",message="每段文本需为 1 至 512 个 token，总量不超过 4096。")
            return
        for i,ids in enumerate(rows):
            hidden=decoder(mx.array([ids]))
            if not isinstance(hidden,mx.array) or hidden.shape!=(1,len(ids),width):
                raise ValueError("No usable hidden state")
            pooled=mx.mean(hidden[0].astype(mx.float32),axis=0)
            values=(pooled/mx.linalg.norm(pooled)).tolist()
            if len(values)!=width or not all(math.isfinite(x) for x in values):
                raise ValueError("Invalid vector")
            raw=struct.pack(f"<{width}f",*values)
            emit("vector",index=i,data=base64.b64encode(raw).decode("ascii"))
            del hidden,pooled
        mx.synchronize()
        emit("embedded",promptTokens=count,activeBytes=mx.get_active_memory())
    except (AttributeError,IndexError,KeyError,TypeError,ValueError,RuntimeError,OverflowError):
        emit("error",message="无法从当前模型提取稳定向量。请缩短输入或换用其他模型。")
