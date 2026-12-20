"""Live model selectors and wire types for the two stateless text APIs."""
from copy import deepcopy

from . import embeddings, responses
from .api_inputs import CHAT


def text_routes(paths, embedding_auto):
    source = paths[CHAT.decode()]["post"]
    mime = "application/json"
    chat = source["requestBody"]["content"][mime]["schema"]
    props = chat["properties"]
    name = props["tools"]["items"]["properties"]["function"]["properties"]["name"]
    identifier = {"type":"string","pattern":"^[A-Za-z0-9_-]{1,160}$"}
    string = {"type":"string"}
    number = {"type":"integer","minimum":0}

    def fields(required, **items):
        return dict(type="object",required=required.split(),additionalProperties=False,properties=items)

    def array(item, limit=None):
        row = dict(type="array",items=item)
        if limit:
            row.update(minItems=1,maxItems=limit)
        return row

    def add(path, operation, summary, request, result, streaming):
        entry = deepcopy(source)
        entry.update(operationId=operation,summary=summary)
        entry["requestBody"]["content"][mime]["schema"] = request
        ok = entry["responses"]["200"]
        ok["content"][mime]["schema"] = result
        ok["description"] = summary
        entry["responses"]["422"]["description"] = ("推理或输出校验失败。流式请求以 response.failed 结束。"
                                                      if streaming else "文本超出 token 限制或模型不兼容。")
        if not streaming:
            ok["content"].pop("text/event-stream")
        paths[path.decode()] = {"post":entry}

    selector = deepcopy(props["model"])
    if not embedding_auto and "auto" in selector.get("enum",[]):
        selector["enum"].remove("auto")
        if selector.get("default")=="auto":
            del selector["default"]
    selector["description"] = "固定使用原始精度。auto 使用仍在候选中的内置模型。建立索引时请固定同一模型及版本。"
    text = dict(type="string",minLength=1,maxLength=8192)
    batch = fields("input" if "default" in selector else "input model",model=selector,
                   input={"oneOf":[text,array(text,embeddings.MAX_INPUTS)]},
                   encoding_format={"enum":["float","base64"],"default":"float"})
    vector = fields("object index embedding",object={"const":"embedding"},index=number,
                    embedding={"oneOf":[array({"type":"number"}),dict(type="string",contentEncoding="base64")]})
    output = fields("object model data usage",object={"const":"list"},model=string,data=array(vector),
                    usage=fields("prompt_tokens total_tokens",prompt_tokens=number,total_tokens=number))
    add(embeddings.PATH,"createEmbedding","提取本机文本模型的归一化特征。每段最多 512 token，总计 4096。",batch,output,False)

    part = fields("type text",type={"const":"input_text"},text=string)
    assistant = fields("type text",type={"const":"output_text"},text=string,
                       annotations={"const":[]},logprobs={"const":[]},parsed={})
    content = {"oneOf":[string,array(part,128)]}
    state = {"enum":["completed","incomplete",None]}
    message = fields("role content",type={"const":"message"},id=string,status=state,
                     role={"enum":["developer","system","user","assistant"]},content=content)
    message["if"] = {"properties":{"role":{"const":"assistant"}}}
    message["then"] = {"properties":{"content":{"oneOf":[string,array({"oneOf":[part,assistant]},128)]}}}
    # Permit prior assistant output only on assistant messages.
    message["else"] = {"properties":{"content":content}}
    message["properties"]["content"] = {}
    call = fields("type name call_id arguments",type={"const":"function_call"},call_id=identifier,
                  id=string,name=name,arguments=string,status=state,parsed_arguments={},namespace={"type":"null"})
    returned = fields("type call_id output",type={"const":"function_call_output"},call_id=identifier,
                      id=string,output=content,status=state)
    tool = fields("type name",type={"const":"function"},name=name,strict={"type":"boolean"},
                  parameters={"type":"object"},description=dict(type="string",maxLength=2048))
    choice = fields("type name",type={"const":"function"},name=name)
    format_spec = fields("type name schema",type={"const":"json_schema"},name=name,schema={"type":"object"},
                         strict={"type":"boolean"},description=string)
    fmt = {"oneOf":[fields("type",type={"enum":["text","json_object"]}),format_spec]}
    data = fields("input" if "default" in props["model"] else "input model",
                  input={"oneOf":[string,array({"oneOf":[message,call,returned]},80)]},
                  instructions={"type":["string","null"]},max_output_tokens=props["max_tokens"],
                  store={"const":False},background={"const":False},previous_response_id={"type":"null"},
                  truncation={"const":"disabled"},include={"const":[]},
                  tools=dict(type="array",items=tool,maxItems=16),
                  tool_choice={"oneOf":[{"enum":["none","auto","required"]},choice]},
                  text=fields("",format=fmt),
                  metadata=dict(type="object",maxProperties=16,propertyNames={"maxLength":64},
                                additionalProperties=dict(type="string",maxLength=512)),
                  **{k:props[k] for k in ("model","parallel_tool_calls","precision","temperature","stream")})
    result = {"type":"object","required":["id","object","model","status","output","usage","store"],
              "properties":{"id":string,"object":{"const":"response"},"model":string,"store":{"const":False},
                            "status":{"enum":["completed","incomplete"]},"output":array({"oneOf":[message,call]}),
                            "usage":{"type":"object"}}}
    add(responses.PATH,"createResponse","无状态文本和函数调用。请由客户端回传历史与函数结果。",data,result,True)
