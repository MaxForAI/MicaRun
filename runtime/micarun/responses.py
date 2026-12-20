"""Stateless local Responses adapter. Tools are descriptions, never callbacks."""
from dataclasses import dataclass
import secrets
import time

from .api_inputs import Problem, chat_request, need, object_from
from .chat_contract import Output, ContractError
from .json_contract import compact

PATH=b"/v1/responses"
FIELDS={"model","input","instructions","max_output_tokens","stream","temperature","text",
        "parallel_tool_calls","tool_choice","tools","store","background","previous_response_id",
        "metadata","precision","truncation","include"}
ITEM_KEYS={"type","role","id","content","status"}


def message_parts(parts,assistant=False):
    if isinstance(parts,str):
        return parts
    need(isinstance(parts,list) and 1<=len(parts)<=128,"请提供文字内容。")
    values=[]
    for part in parts:
        need(isinstance(part,dict) and isinstance(part.get("text"),str))
        if part.get("type")=="output_text" and assistant:
            need(part.keys()<={"type","text","annotations","logprobs","parsed"}
                 and not part.get("annotations") and not part.get("logprobs"))
        else:
            need(part.keys()=={"type","text"} and part["type"]=="input_text",
                 "当前 Responses 接口只支持输入文本和函数结果。")
        values.append({"type":"text","text":part["text"]})
    return values


def to_turns(items):
    if isinstance(items,str):
        return [dict(role="user",content=items)]
    need(isinstance(items,list) and 1<=len(items)<=80,"请传入文本，或 1 至 80 条输入项。")
    turns=[]
    for item in items:
        need(isinstance(item,dict) and item.get("status") in (None,"completed","incomplete"))
        kind=item.get("type","message")
        if kind=="message":
            role=item.get("role")
            need(item.keys()<=ITEM_KEYS and role in ("system","developer","user","assistant"))
            turns.append(dict(role=role,content=message_parts(item.get("content"),role=="assistant")))
        elif kind=="function_call":
            # SDK stream helpers may echo their local parse cache. Only the
            # original arguments string participates in the next model turn.
            need(item.keys()<={"id","type","status","call_id","name","arguments","namespace","parsed_arguments"}
                 and item.get("namespace") is None)
            call=dict(id=item.get("call_id"),type="function",
                      function=dict(name=item.get("name"),arguments=item.get("arguments")))
            turns.append(dict(role="assistant",content=None,tool_calls=[call]))
        elif kind=="function_call_output":
            need(item.keys()<={"id","type","status","call_id","output"})
            turns.append(dict(role="tool",tool_call_id=item.get("call_id"),content=message_parts(item.get("output"))))
        else:
            raise Problem(400,"请传入文本消息、函数调用或对应的函数结果。")
    return turns


def parse_request(body,default):
    data=object_from(body,FIELDS)
    need(data.get("store",False) is False and data.get("background",False) is False
         and data.get("previous_response_id") is None,
         "此接口不保存会话，请回传历史项。需跨重启取回作业时请使用 /v1/jobs。")
    need(data.get("truncation","disabled")=="disabled" and data.get("include",[])==[])
    meta=data.get("metadata",{})
    need(isinstance(meta,dict) and len(meta)<=16 and all(len(k)<=64 and isinstance(v,str) and len(v)<=512
                                                         for k,v in meta.items()))
    turns=to_turns(data.get("input"))
    if data.get("instructions") is not None:
        need(isinstance(data["instructions"],str) and data["instructions"].strip())
        turns.insert(0,dict(role="system",content=data["instructions"]))
    props={k:data[k] for k in ("model","stream","temperature","parallel_tool_calls","precision") if k in data}
    props.update(messages=turns,max_tokens=data.get("max_output_tokens",512))
    if "text" in data:
        text=data["text"]
        need(isinstance(text,dict) and text.keys()<= {"format"})
        fmt=text.get("format",{"type":"text"})
        need(isinstance(fmt,dict))
        props["response_format"]=(dict(type="json_schema",json_schema={k:v for k,v in fmt.items() if k!="type"})
                                  if fmt.get("type")=="json_schema" else fmt)
    tools=data.get("tools",[])
    need(isinstance(tools,list) and len(tools)<=16)
    props["tools"]=[]
    for tool in tools:
        need(isinstance(tool,dict) and tool.get("type")=="function","仅支持由客户端运行的函数工具。")
        function={k:v for k,v in tool.items() if k!="type" and v is not None}
        props["tools"].append(dict(type="function",function=function))
    option=data.get("tool_choice","auto" if tools else "none")
    if isinstance(option,dict):
        need(option.keys()=={"type","name"} and option["type"]=="function")
        props["tool_choice"]=dict(type="function",function=dict(name=option["name"]))
    else:
        props["tool_choice"]=option
    args,stream,_=chat_request(compact(props).encode(),default)
    return args,stream,data


@dataclass
class Response:
    """Only one output item is produced. No server-side conversation store."""
    request: dict
    args: dict
    send: object

    def __post_init__(self):
        self.sequence=0
        self.item=None
        self.contract=Output(self.args["contract"]) if "contract" in self.args else None
        self.parts=[]
        self.body=dict(object="response",id="resp_"+secrets.token_hex(12),created_at=int(time.time()),
                       status="in_progress",error=None,incomplete_details=None,
                       instructions=self.request.get("instructions"),output=[],parallel_tool_calls=False,
                       max_output_tokens=self.args["maxTokens"],metadata=self.request.get("metadata",{}),
                       model=self.args["model"],store=False,usage=None,temperature=self.args["temperature"],
                       text=self.request.get("text",{"format":{"type":"text"}}),
                       tools=self.request.get("tools",[]),
                       tool_choice=self.request.get("tool_choice","auto" if self.request.get("tools") else "none"))

    def emit(self,kind,**fields):
        if self.send is not None:
            self.send(dict(type="response."+kind,sequence_number=self.sequence,**fields))
            self.sequence+=1

    def start(self,model):
        self.body["model"]=model
        self.emit("created",response=dict(self.body))
        self.emit("in_progress",response=dict(self.body))

    def add(self,tool=None):
        if tool:
            self.item=dict(type="function_call",id="fc_"+secrets.token_hex(12),call_id=tool["id"],
                           name=tool["function"]["name"],arguments="",status="in_progress")
        else:
            self.item=dict(type="message",id="msg_"+secrets.token_hex(12),role="assistant",
                           content=[],status="in_progress")
        self.emit("output_item.added",output_index=0,item=dict(self.item))
        if not tool:
            self.emit("content_part.added",output_index=0,item_id=self.item["id"],content_index=0,
                      part=dict(type="output_text",annotations=[],text="",logprobs=[]))

    def delta(self,delta):
        tool=(delta.get("tool_calls") or [None])[0]
        if not self.item:
            self.add(tool)
        if tool:
            piece=tool["function"]["arguments"]
            if piece:
                self.emit("function_call_arguments.delta",output_index=0,item_id=self.item["id"],delta=piece)
        else:
            piece=delta["content"]
            if piece:
                self.emit("output_text.delta",output_index=0,item_id=self.item["id"],
                          content_index=0,delta=piece,logprobs=[])
        self.parts.append(piece)

    def feed(self,text):
        for delta in (self.contract.feed(text) if self.contract else [dict(content=text)]):
            self.delta(delta)

    def done(self,event):
        msg={"content":event["text"]}
        if self.contract:
            try:
                msg,_,remaining=self.contract.finish(event["text"])
            except ContractError:
                raise Problem(422,"模型输出未通过结构校验。") from None
            for delta in remaining:
                self.delta(delta)
        tool=(msg.get("tool_calls") or [None])[0]
        text=tool["function"]["arguments"] if tool else msg["content"]
        if not self.item:
            self.add(tool)
        if self.send is not None:
            need("".join(self.parts)==text,"输出流与最终结果不一致。",422)
        status="incomplete" if event["finish"]=="length" and not self.contract else "completed"
        self.item["status"]=status
        key=self.item["id"]
        if tool:
            self.item["arguments"]=text
            self.emit("function_call_arguments.done",output_index=0,item_id=key,name=tool["function"]["name"],
                      arguments=text)
        else:
            self.emit("output_text.done",output_index=0,item_id=key,content_index=0,text=text,logprobs=[])
            part=dict(type="output_text",text=text,annotations=[],logprobs=[])
            self.item["content"]=[part]
            self.emit("content_part.done",output_index=0,item_id=key,content_index=0,part=part)
        self.emit("output_item.done",output_index=0,item=dict(self.item))
        usage=dict(input_tokens=event["promptTokens"],input_tokens_details=dict(cached_tokens=0),
                   output_tokens=event["tokens"],output_tokens_details=dict(reasoning_tokens=0),
                   total_tokens=event["promptTokens"]+event["tokens"])
        self.body.update(output=[self.item],usage=usage,status=status,completed_at=int(time.time()),
                         incomplete_details=dict(reason="max_output_tokens") if status=="incomplete" else None)
        self.emit(status,response=dict(self.body))
        return self.body

    def failed(self,exc):
        self.body.update(status="failed",error=dict(code="server_error",message=str(exc)))
        self.emit("failed",response=dict(self.body))
