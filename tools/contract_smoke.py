"""Exercise both official clients against an isolated app. No hosted API requests.

Run in a separate Python environment with openai installed. Point --node-modules
at a directory containing the JS openai package. Keys are passed by pipe only.
"""
import argparse
import base64
import math
import struct
from contextlib import closing
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import openai
import httpx
from smoke import Bridge


def verify_default(client,url,token,bridge):
    initial=next(e for e in bridge.events if e["event"]=="ready")
    starter=next(m["id"] for m in initial["models"] if m.get("starter"))
    def document():
        response=httpx.get(url+"/openapi.json",headers={"Authorization":"Bearer "+token},trust_env=False)
        response.raise_for_status()
        root=response.json()["paths"]["/v1/embeddings"]["post"]
        return root["requestBody"]["content"]["application/json"]["schema"]
    spec=document()
    assert "auto" in spec["properties"]["model"]["enum"]
    features=client.embeddings.create(model="auto",input=["配套文档","会議","회의","Notes"])
    assert features.model==starter and len(features.data)==4 and all(v.embedding for v in features.data)
    bridge.send("autoCandidate",model=starter,enabled=False)
    bridge.wait(lambda e:e["event"]=="quality" and not e["items"][starter]["enabled"])
    spec=document()
    assert "model" in spec["required"] and "auto" not in spec["properties"]["model"]["enum"]
    try:
        client.embeddings.create(model="auto",input="Hello")
    except openai.APIStatusError as exc:
        assert exc.status_code==400
    else:
        raise AssertionError("An excluded model should not be called implicitly")
    bridge.send("autoCandidate",model=starter,enabled=True)
    bridge.wait(lambda e:e["event"]=="quality" and e["items"][starter]["enabled"])
    assert "auto" in document()["properties"]["model"]["enum"]
    return dict(starter=starter,dimensions=len(features.data[0].embedding),excluded=True)

SCHEMA = dict(type="object",properties={"city":{"type":"string"}},required=["city"],additionalProperties=False)
TOOL = dict(type="function",function=dict(name="weather",strict=True,
            description="Look up current weather for a city.",parameters=SCHEMA))
FORMAT = dict(type="json_schema",json_schema=dict(name="Place",strict=True,schema=SCHEMA))
QUESTION = [dict(role="user",content=[dict(type="text",text="Get the current weather in "),
                                      dict(type="text",text="Paris. Use Paris as the city.")])]
LONG = [dict(role="user",content="List all integers from 1 to 2000 in order. One integer per line.")]


def verify_idle(b):
    deadline = time.monotonic()+12
    seen = False
    while time.monotonic()<deadline:
        b.send("refreshProfile")
        b.wait(lambda e:e["event"]=="profile")
        state=b.state()
        if state["tasks"]:
            seen = True
        else:
            time.sleep(.12)
            # Read through any enqueued status messages after the client closed.
            if not b.state()["tasks"]:
                return seen
        time.sleep(.07)
    raise AssertionError("Client disconnected but inference did not stop")


def exercise(c, model, bridge):
    opts = dict(model=model,temperature=0,max_tokens=100)
    create = c.chat.completions.create
    msg = create(**opts,messages=QUESTION,response_format=FORMAT).choices[0].message
    data = json.loads(msg.content)
    assert set(data)=={"city"} and "paris" in data["city"].lower(),data
    print("Python structured",data,flush=True)
    key=name=finish=""
    chunks=[]
    usage=None
    with create(**opts,messages=QUESTION,tools=[TOOL],tool_choice="required",parallel_tool_calls=False,
                stream=True,stream_options=dict(include_usage=True)) as events:
        for ev in events:
            if ev.usage:
                usage=ev.usage
            if not ev.choices:
                continue
            choice=ev.choices[0]
            finish=choice.finish_reason or finish
            for delta in choice.delta.tool_calls or []:
                assert delta.index==0
                key=delta.id or key
                name=delta.function.name or name
                if delta.function.arguments:
                    chunks.append(delta.function.arguments)
    args="".join(chunks)
    print("Python tools",name,args,len(chunks),finish,flush=True)
    assert usage and usage.completion_tokens>0 and finish=="tool_calls" and key and name=="weather"
    assert len(chunks)>=2 and "paris" in json.loads(args)["city"].lower()
    call=dict(type="function",id=key,function=dict(name=name,arguments=args))
    history=QUESTION+[dict(role="assistant",content=None,tool_calls=[call]),
                      dict(role="tool",tool_call_id=key,content="Temperature: 23 degrees Celsius. Report 23.")]
    answer=create(**opts,messages=history,tools=[TOOL],tool_choice="none").choices[0].message
    assert "23" in (answer.content or ""),answer
    for expected,patch in ((400,dict(messages=[dict(role="tool",tool_call_id="unknown",content="bad")])),
                           (404,dict(model="absent")), (422,dict(response_format=FORMAT,max_tokens=1))):
        try:
            create(**{**opts,"messages":QUESTION,**patch})
        except openai.APIStatusError as e:
            assert e.status_code==expected and e.message
        else:
            raise AssertionError("Should return error")
    with create(model=model,messages=LONG,temperature=0,max_tokens=2048,stream=True) as events:
        assert next(ev for ev in events if ev.choices and ev.choices[0].delta.content)
    verify_idle(bridge)
    return dict(version=openai.__version__,city=data["city"],toolParts=len(chunks),roundTrip=True,
                errors=[400,404,422],disconnected=True)


def text_endpoints(c,model,bridge):
    question=[dict(role="user",content=[dict(type="input_text",text=item["text"])
                                       for item in QUESTION[0]["content"]])]
    opts=dict(model=model,store=False,temperature=0,max_output_tokens=100)
    fmt=dict(type="json_schema",**FORMAT["json_schema"])
    tool=dict(type="function",**TOOL["function"])
    text=[]
    with c.responses.stream(**opts,input=question,text=dict(format=fmt)) as stream:
        for e in stream:
            if e.type=="response.output_text.delta":
                text.append(e.delta)
        answer=stream.get_final_response()
    assert answer.output_text=="".join(text) and "paris" in json.loads(answer.output_text)["city"].lower()
    assert answer.status=="completed" and not answer.store and answer.usage.total_tokens
    print("Python response stream",len(text),flush=True)
    parts=[]
    with c.responses.stream(**opts,input=question,tools=[tool],tool_choice="required") as stream:
        for e in stream:
            if e.type=="response.function_call_arguments.delta":
                parts.append(e.delta)
        call=stream.get_final_response().output[0]
    assert call.type=="function_call" and call.name=="weather" and call.call_id
    assert len(parts)>=2 and call.arguments=="".join(parts)
    assert "paris" in json.loads(call.arguments)["city"].lower()
    history=question+[call,dict(type="function_call_output",call_id=call.call_id,
                               output="Temperature: 23 degrees Celsius. Report 23.")]
    again=c.responses.create(**opts,input=history,tools=[tool],tool_choice="none")
    assert "23" in again.output_text and again.status=="completed"
    print("Python response tools",len(parts),flush=True)
    for override,expected in (({"store":True},400),({"model":"absent"},404),
                              ({"text":dict(format=fmt),"max_output_tokens":1},422)):
        try:
            c.responses.create(input=question,**{**opts,**override})
        except openai.APIStatusError as exc:
            assert exc.status_code==expected
        else:
            raise AssertionError("Responses returned an unexpected success")
    with c.responses.stream(input=LONG[0]["content"],model=model,max_output_tokens=2048) as stream:
        assert next(e.delta for e in stream if e.type=="response.output_text.delta")
    verify_idle(bridge)
    vectors=c.embeddings.create(model=model,input=["Paris","本机向量","Paris"])
    assert vectors.model==model and vectors.usage.total_tokens>0 and [v.index for v in vectors.data]==[0,1,2]
    a,b,d=[v.embedding for v in vectors.data]
    assert a==d and a!=b and len(a)==len(b)>0
    assert all(abs(math.hypot(*v)-1.)<.0001 for v in (a,b))
    encoded=c.embeddings.create(model=model,input="Paris",encoding_format="base64")
    assert base64.b64decode(encoded.data[0].embedding)==struct.pack(f"<{len(a)}f",*a)
    try:
        c.embeddings.create(model=model,input=" hello"*600)
    except openai.APIStatusError as exc:
        assert exc.status_code==422,exc.status_code
    else:
        raise AssertionError("Long embedding input was silently truncated")
    print("Python vectors",len(a),flush=True)
    return dict(textParts=len(text),toolParts=len(parts),roundTrip=True,errors=[400,404,422],
                disconnected=True,embeddingDimensions=len(a),sameVector=True)


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--engine",type=Path,required=True)
    p.add_argument("--weights",type=Path,required=True)
    p.add_argument("--node-modules",type=Path,required=True)
    p.add_argument("--out",type=Path)
    a=p.parse_args()
    engine=a.engine.resolve()
    model=a.weights.name
    with tempfile.TemporaryDirectory(prefix="MicaRun-Clients-") as tmp:
        home=Path(tmp)
        with closing(Bridge(engine/"python/bin/python3.13",engine,home)) as b:
            b.state()
            b.send("importModel",folder=str(a.weights.resolve()),model=model)
            saved=b.wait(lambda e:e.get("name")==model and "result" in e,timeout=200)
            assert saved["result"]=="installed",saved.get("message")
            b.send("api",enabled=True,port=0)
            event=b.wait(lambda e:e["event"]=="api" and e["enabled"])
            url=event["base"]
            assert url.startswith("http://127.0.0.1:") and url.endswith("/v1")
            with openai.OpenAI(api_key=event["key"],base_url=url,max_retries=0,timeout=120,
                               http_client=httpx.Client(trust_env=False)) as client:
                report = dict(model=model,python=exercise(client,model,b))
                report["python"]["responses"]=text_endpoints(client,model,b)
                report["defaultEmbedding"]=verify_default(client,url,event["key"],b)
            env={"PATH":os.environ["PATH"],"NODE_PATH":str(a.node_modules.resolve()),"HOME":tmp}
            js=subprocess.run(["node",str(Path(__file__).with_suffix(".cjs").resolve())],
                input=json.dumps(dict(baseURL=url,apiKey=event["key"],model=model,format=FORMAT,
                                      question=QUESTION,tool=TOOL,long=LONG)),
                text=True,env=env,stdout=subprocess.PIPE,timeout=220,check=True)
            report["javascript"]=json.loads(js.stdout)
            verify_idle(b)
            b.send("api",enabled=False)
            b.wait(lambda e:e["event"]=="api" and not e["enabled"])
            b.send("pause")
            b.wait(lambda e:e["event"]=="released")
            assert not b.state(paused=True,releasing=False)["workers"]
            print(json.dumps(report),flush=True)
            if a.out:
                a.out.write_text(json.dumps(report,indent=2)+"\n")


if __name__=="__main__":
    main()
