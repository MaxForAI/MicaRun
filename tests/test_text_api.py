import base64
import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"runtime"))
from micarun import embeddings, responses
from micarun.api_inputs import Problem
from micarun.openapi import schema
from micarun.planner import DEFAULT_MODEL
from micarun.routing import api_defaults, available_models


def request(**args):
    return responses.parse_request(json.dumps({"input":"Hello",**args}).encode(),"auto")


def result(text,finish="stop"):
    return dict(text=text,finish=finish,promptTokens=23,tokens=7)


class Responses(unittest.TestCase):
    def test_stateless_only(self):
        for override in [dict(store=True),dict(store=0),dict(background=True),dict(previous_response_id="x"),
                         dict(include=["bad"]),dict(input=[dict(role="user",content=[dict(type="input_image")])]),
                         dict(input=[dict(type="function_call_output",call_id="x",output="ok")]),
                         dict(input=[dict(type="file_search_call")]),dict(input=[]),dict(input=None),
                         dict(metadata={"bad":4}),dict(metadata={"x":"y"*513}),dict(text={"format":{}}),
                         dict(stream=1),dict(tools=[dict(type="web_search")]),dict(truncation="auto")]:
            with self.subTest(override=override),self.assertRaises(Problem):
                request(**override)

    def test_sdk_text_with_history(self):
        reply=[dict(type="output_text",text="Hello",annotations=[],logprobs=[],parsed=None)]
        question=[dict(type="input_text",text=x) for x in ("请","继续")]
        args,stream,raw=request(input=[dict(role="assistant",content=reply),dict(role="user",content=question)],
                                instructions="Keep it short.",metadata={"n":"1"},stream=True,precision="source")
        self.assertTrue(stream)
        self.assertEqual([m["content"] for m in args["messages"]],["Keep it short.","Hello","请继续"])
        self.assertEqual(args["precision"],"source")
        events=[]
        r=responses.Response(raw,args,events.append)
        r.start("example")
        r.feed("本地")
        r.feed("模型")
        out=r.done(result("本地模型","length"))
        self.assertFalse(out["store"])
        self.assertEqual(out["model"],"example")
        self.assertEqual(out["usage"]["total_tokens"],30)
        self.assertEqual(out["incomplete_details"]["reason"],"max_output_tokens")
        self.assertEqual([e["sequence_number"] for e in events],list(range(len(events))))
        self.assertEqual(events[0]["response"]["output"],[])
        self.assertEqual(events[-1]["type"],"response.incomplete")
        self.assertEqual(out["output"][0]["content"][0]["text"],"本地模型")
        self.assertEqual(events[2]["item"]["content"],[])

    def test_tools_and_client_side_cache(self):
        tool=dict(type="function",name="status",strict=True,parameters=dict(type="object",
                  properties={"id":{"type":"integer"}},required=["id"],additionalProperties=False))
        args,_,raw=request(tools=[tool],tool_choice=dict(type="function",name="status"),stream=True)
        events=[]
        r=responses.Response(raw,args,events.append)
        r.start("local")
        body='{"name":"status","arguments":{"id":123}}'
        for char in body:
            r.feed(char)
        out=r.done(result(body))
        call=out["output"][0]
        self.assertEqual(call["type"],"function_call")
        self.assertEqual([e["type"] for e in events][-3:],
            ["response.function_call_arguments.done","response.output_item.done","response.completed"])
        self.assertEqual("".join(e.get("delta","") for e in events),'{"id":123}')
        self.assertEqual(events[2]["item"]["call_id"],call["call_id"])
        history=[dict(call,parsed_arguments={"id":456}),
                 dict(type="function_call_output",call_id=call["call_id"],output="Done")]
        turns=request(input=history)[0]["messages"]
        self.assertIn("123",turns[0]["content"])
        self.assertNotIn("456",turns[0]["content"])
        history[1]["call_id"]="wrong_id"
        with self.assertRaises(Problem):
            request(input=history)

    def test_json_schema_stream_failure(self):
        schema=dict(type="object",properties={"x":{"type":"integer"}},required=["x"])
        args,_,raw=request(text=dict(format=dict(type="json_schema",name="result",schema=schema)))
        events=[]
        r=responses.Response(raw,args,events.append)
        r.start("example")
        r.feed('{"x":"wrong"}')
        with self.assertRaises(Problem) as exc:
            r.done(result('{"x":"wrong"}'))
        self.assertEqual(exc.exception.code,422)
        r.failed(exc.exception)
        self.assertEqual(events[-1]["type"],"response.failed")
        self.assertFalse(any(e["type"]=="response.completed" for e in events))
        r=responses.Response(raw,args,None)
        r.start("example")
        ok=r.done(result('{"x":42}'))
        self.assertEqual(ok["output"][0]["content"][0]["text"],'{"x":42}')


class Embeddings(unittest.TestCase):
    def test_stable_embedded_default_respects_opt_out(self):
        models={DEFAULT_MODEL:dict(kind="chat"),"other":dict(kind="chat")}
        payload=b'{"input":["one","two"]}'
        args,fmt=embeddings.request(payload,"auto",models)
        self.assertEqual((fmt,args["model"],args["precision"]),("float",DEFAULT_MODEL,"source"))
        self.assertTrue(args["embedding"])
        self.assertEqual([m["content"] for m in args["messages"]],["one","two"])
        models[DEFAULT_MODEL]["autoCandidate"]=False
        with self.assertRaises(Problem):
            embeddings.request(payload,"auto",models)
        self.assertEqual(embeddings.request(payload,"other",models)[0]["model"],"other")
        ids=available_models(models,list(models))
        spec=schema(ids,api_defaults({}),11439,embedding_auto=False)
        for kind in ("embeddings","responses"):
            path=spec["paths"]["/v1/"+kind]["post"]
            body=path["requestBody"]["content"]["application/json"]["schema"]
            self.assertEqual("auto" in body["properties"]["model"]["enum"],kind=="responses")
            self.assertEqual("model" in body["required"],kind=="embeddings")
            self.assertEqual("text/event-stream" in path["responses"]["200"]["content"],kind=="responses")

    def test_invalid_inputs(self):
        for bad in [[],[""],[1],["x"]*17,"x"*8193,"a\0b",["x"*8000]*7,True,None]:
            with self.subTest(bad=str(bad)[:12]), self.assertRaises(Problem):
                embeddings.request(json.dumps(dict(input=bad)).encode(),"chat",{})
        with self.assertRaises(Problem):
            embeddings.request(b'{"input":"test","dimensions":10}',"chat",{})

    def test_binary_consistency(self):
        def emit(*values):
            return base64.b64encode(struct.pack(f"<{len(values)}f",*values)).decode("ascii")
        a=emit(1,0)
        row=dict(promptTokens=4,vectors=[a,emit(0,1)])
        self.assertEqual(embeddings.output(dict(row,model="m"),"float")["data"][0]["embedding"],(1.,0.))
        self.assertEqual(embeddings.output(dict(row,model="m"),"base64")["data"][0]["embedding"],a)
        for bad in (emit(1),emit(0,0),emit(float("nan"),0),emit(1,1),""):
            with self.assertRaises(Problem):
                embeddings.output(dict(row,model="m",vectors=[a,bad]),"float")
