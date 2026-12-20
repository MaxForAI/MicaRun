from pathlib import Path
import json
import re
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"runtime"))
from micarun.api_inputs import Problem, chat_request
from micarun.chat_contract import ContractError, Output, guidance
from micarun.json_contract import normalize, accepts, grammar, parse


CITY = dict(type="object",properties=dict(city=dict(type="string")),
            required=["city"],additionalProperties=False)
WEATHER = dict(type="function",function=dict(name="weather",strict=True,parameters=CITY))
Q = {"role":"user","content":[{"type":"text","text":"上海"},{"type":"text","text":"天气？"}]}


def request(**opts):
    return chat_request(json.dumps({"messages":[Q],**opts}).encode())[0]


class Contracts(unittest.TestCase):
    def test_flatten_and_no_model_control(self):
        self.assertEqual(request()["messages"],[dict(role="user",content="上海天气？")])
        self.assertEqual(request(messages=[dict(role="developer",content="system"),Q])["messages"][0]["role"],"system")
        self.assertNotIn("contract",request(tools=[WEATHER],tool_choice="none"))
        for opt in [dict(tools=[WEATHER],parallel_tool_calls=True),dict(tool_choice="required"),
                    dict(tools=[WEATHER,WEATHER]),dict(tools=[dict(type="shell")]),
                    dict(tools=[WEATHER],tool_choice=dict(type="function",function=dict(name="missing"))),
                    dict(messages=[dict(role="tool",tool_call_id="x",content="hi")]),
                    dict(messages=[dict(role="user",content=[dict(type="text",text="x",path="xxx")])]),
                    dict(messages=[dict(role="assistant",content=None,tool_calls=[])]),
                    dict(messages=[dict(role="user",content=None)]),
                    dict(response_format=dict(type="json_schema",json_schema={"schema":{},"name":"a"}))]:
            with self.subTest(opt=opt), self.assertRaises(Problem):
                request(**opt)

    def test_tool_deltas_and_round_trip(self):
        contract=request(tools=[WEATHER],tool_choice="required")["contract"]
        for city in ('上海','New York','He said "}{" today','Oslo\\'):
            raw = json.dumps(dict(name="weather",arguments=dict(city=city)),ensure_ascii=False,separators=(",",":"))
            self.assertTrue(re.fullmatch(guidance(contract),raw))
            parser = Output(contract)
            parts = [d for c in raw for d in parser.feed(c)]
            self.assertGreater(len(parts),3)
            msg,reason,more = parser.finish(raw)
            self.assertEqual(reason,"tool_calls")
            tool = msg["tool_calls"][0]
            self.assertEqual(parts[0]["tool_calls"][0]["id"],tool["id"])
            self.assertEqual("".join(d["tool_calls"][0]["function"]["arguments"] for d in parts+more),
                             tool["function"]["arguments"])
            self.assertEqual(json.loads(tool["function"]["arguments"]),dict(city=city))
            reply=dict(role="tool",tool_call_id=tool["id"],content=[dict(type="text",text="22°C")])
            follow=request(messages=[Q,msg,reply])
            self.assertIn("22°C",follow["messages"][-1]["content"])
            for history in [[Q,msg],[Q,msg,Q],[Q,msg,dict(reply,tool_call_id="wrong")],
                            [Q,msg,reply,reply],[Q,msg,reply,msg,reply]]:
                with self.assertRaises(Problem):
                    request(messages=history)

    def test_auto_and_malformed_answers(self):
        contract=request(tools=[WEATHER])["contract"]
        ordinary='{"answer":"Hello"}'
        self.assertEqual(Output(contract).finish(ordinary)[0]["content"],"Hello")
        forced=request(tools=[WEATHER],tool_choice="required")["contract"]
        for raw in (ordinary,'{"name":"wrong","arguments":{}}',
                    '{"name":"weather","arguments":{"city":5}}','{"name":"weather","arguments":{}}',
                    '{"name":"weather","arguments":{"city":"Paris","cmd":"x"}}'):
            with self.assertRaises(ContractError):
                Output(forced).finish(raw)
        for raw in ('{"x":1,"x":2}','{"x":1e9999}','{"x":NaN}','{"x":"\\udfff"}'):
            with self.assertRaises(ContractError):
                parse(raw)

    def test_bounded_acyclic_schema(self):
        item={"$ref":"#/$defs/Item"}
        schema={"type":"object","properties":{"rows":dict(type="array",minItems=1,items=item)},
                "required":["rows"],"$defs":{"Item":CITY},"additionalProperties":False}
        normalized=normalize(schema)
        self.assertTrue(accepts(normalized,{"rows":[{"city":"서울"}]}))
        self.assertFalse(accepts(normalized,{"rows":[]}))
        self.assertTrue(re.fullmatch(grammar(normalized),'{"rows":[{"city":"東京"}]}'))
        for definition in (item,{"$ref":"file:///tmp"},dict(type="string",pattern="x*"),
                           {"anyOf":[]},dict(type="object",properties={},required=["not_here"])):
            with self.assertRaises(ContractError):
                normalize({**schema,"$defs":{"Item":definition}})

    def test_post_validation_no_partial_success(self):
        spec = dict(type="object",properties={"n":{"type":"integer","minimum":1,"maximum":8},
                    "unit":{"type":"string","enum":["s","m"]}},required=["n","unit"],additionalProperties=False)
        f = dict(type="json_schema",json_schema=dict(name="info",strict=True,schema=spec))
        out = Output(request(response_format=f)["contract"])
        for obj in [{"n":False,"unit":"s"},{"n":9,"unit":"s"},{"n":1},{"n":1,"unit":"d"}]:
            with self.assertRaises(ContractError):
                out.finish(json.dumps(obj))
        self.assertEqual(out.finish('{"n":3,"unit":"s"}')[1],"stop")
        with self.assertRaises(ContractError):
            Output(request(response_format={"type":"json_object"})["contract"]).finish("null")

    def test_nested_array_guidance_is_bounded_and_validation_stays_on(self):
        node=dict(type="string",enum=["a"*2600])
        val="a"*2600
        for _ in range(8):
            node=dict(type="array",items=node)
            val=[val]
        spec=normalize(dict(type="object",properties={"a":node},required=["a"]))
        self.assertFalse(grammar(spec))
        self.assertTrue(accepts(spec,{"a":val}))
        self.assertFalse(accepts(spec,{"a":["wrong"]}))
        for lower,upper,valid,invalid in ((0,0,"[]","[1]"),(1,1,"[1]","[1,2]"),(1,8,"[1,2]","[]")):
            node=dict(type="array",items={"type":"integer"},minItems=lower,maxItems=upper)
            pattern=grammar(normalize(dict(type="object",properties={"a":node},required=["a"])))
            self.assertTrue(re.fullmatch(pattern,'{"a":'+valid+'}'))
            self.assertFalse(re.fullmatch(pattern,'{"a":'+invalid+'}'))

    def test_expanded_turn_limit(self):
        self.assertEqual(len(request(messages=[Q]*80)["messages"]),80)
        self.assertEqual(len(request(messages=[Q]*79,tools=[WEATHER])["messages"]),80)
        with self.assertRaises(Problem):
            request(messages=[Q]*80,tools=[WEATHER])
        msg=dict(role="system",content="Answer concisely.")
        self.assertEqual(len(request(messages=[msg]+[Q]*79,tools=[WEATHER])["messages"]),80)
