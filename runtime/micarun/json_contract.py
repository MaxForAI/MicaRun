"""A bounded local JSON Schema subset. Never load definitions or regex from the network."""
import json
import math
import re


class ContractError(ValueError):
    pass


def check(ok, message="不支持这个 JSON Schema，请检查字段类型、必填项和约束。"):
    if not ok:
        raise ContractError(message)


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def parse(text):
    def unique(pairs):
        result = dict(pairs)
        check(len(result)==len(pairs), "JSON 字段不能重复。")
        return result
    try:
        value = json.loads(text, object_pairs_hook=unique)
        compact(value).encode("utf-8")
        return value
    except (RecursionError, ValueError, UnicodeError, OverflowError) as exc:
        raise ContractError("请使用有效的 UTF-8 JSON，不能包含重复字段或非有限数值。") from exc


TYPES = ("object","array","integer","number","string","boolean","null")
BASIC = {"title","description","default","examples","$comment"}
LIMITS = {"integer":{"minimum","maximum","exclusiveMinimum","exclusiveMaximum"},
          "number":{"minimum","maximum","exclusiveMinimum","exclusiveMaximum"},
          "string":{"minLength","maxLength"}, "array":{"minItems","maxItems","items"},
          "object":{"properties","required","additionalProperties"}}


def scalar(value, kind):
    if kind=="null":
        return value is None
    if kind=="boolean":
        return type(value) is bool
    if kind=="string":
        return isinstance(value, str)
    if kind in ("integer", "number"):
        return (type(value) is int or type(value) is float and math.isfinite(value)
                and (kind=="number" or value.is_integer()))
    return False


def normalize(schema):
    """Expand only local, acyclic $defs with independent depth, size and node limits."""
    check(isinstance(schema,dict) and len(compact(schema)) <= 16384)
    defs = schema.get("$defs", {})
    check(isinstance(defs,dict))
    count = 0

    def visit(node, depth=0):
        nonlocal count
        count += 1
        check(isinstance(node,dict) and depth <= 10 and count <= 192)
        check(all(isinstance(node[k],str) and len(node[k])<=2048
                  for k in ("description","title") if k in node))
        raw = {k:v for k,v in node.items() if k not in BASIC and (depth or k!="$defs")}
        desc = {"description":node["description"]} if "description" in node else {}
        if "$ref" in raw:
            ref = raw["$ref"]
            check(len(raw)==1 and isinstance(ref,str) and ref.startswith("#/$defs/") and ref[8:] in defs)
            return {**visit(defs[ref[8:]], depth+1), **desc}
        if "anyOf" in raw:
            values = raw["anyOf"]
            check(len(raw)==1 and isinstance(values,list) and 1 <= len(values) <= 8)
            return dict(anyOf=[visit(x,depth+1) for x in values], **desc)
        kind = raw.get("type")
        if isinstance(kind, list):
            check(1 <= len(kind) <= 3 and all(k in TYPES for k in kind))
            return dict(anyOf=[visit(dict(raw,type=k),depth+1) for k in kind], **desc)
        if not kind and "const" in raw:
            kind = next((k for k in TYPES if scalar(raw["const"],k)),None)
        check(kind in TYPES and raw.keys() <= {"type","const","enum"} | LIMITS.get(kind,set()))
        clean = dict(type=kind, **desc)
        if kind=="object":
            fields = raw.get("properties",{})
            needed = raw.get("required",[])
            extra = raw.get("additionalProperties",True)
            check(isinstance(fields,dict) and len(fields)<=64 and type(extra) is bool
                  and all(0<len(key)<=128 and key.isprintable() for key in fields))
            check(isinstance(needed,list) and all(isinstance(n,str) and n in fields for n in needed)
                  and len(needed)==len(set(needed)))
            clean.update(properties={k:visit(v,depth+1) for k,v in fields.items()},
                         required=needed,additionalProperties=extra)
        elif kind=="array":
            clean["items"] = visit(raw.get("items"),depth+1)
        for k in ("minimum","maximum","exclusiveMinimum","exclusiveMaximum"):
            if k in raw:
                check(scalar(raw[k],"number"))
                clean[k] = raw[k]
        for suffix in ("Length","Items"):
            lo,hi = "min"+suffix,"max"+suffix
            for k in (lo,hi):
                if k in raw:
                    check(type(raw[k]) is int and 0 <= raw[k] <= 65536)
                    clean[k] = raw[k]
            check(raw.get(lo,0) <= raw.get(hi,65536))
        if "const" in raw or "enum" in raw:
            check(not ("const" in raw and "enum" in raw))
            choices = [raw["const"]] if "const" in raw else raw["enum"]
            check(isinstance(choices,list) and 1<=len(choices)<=128 and
                  all(scalar(v,kind) and accepts(clean,v) for v in choices))
            clean["enum"] = choices
        return clean

    out = visit(schema)
    check(out.get("type")=="object" and len(compact(out))<=20000,
          "请将 JSON Schema 根节点设为 object，并缩短定义。")
    return out


def accepts(s, value):
    if "anyOf" in s:
        return any(accepts(x,value) for x in s["anyOf"])
    kind = s["type"]
    if kind=="object":
        props = s["properties"]
        return (isinstance(value,dict) and all(k in value for k in s["required"])
                and (s["additionalProperties"] or value.keys()<=props.keys())
                and all(accepts(props[k],v) for k,v in value.items() if k in props))
    if kind=="array":
        return (isinstance(value,list) and s.get("minItems",0)<=len(value)<=s.get("maxItems",len(value))
                and all(accepts(s["items"],v) for v in value))
    if not scalar(value,kind) or ("enum" in s and value not in s["enum"]):
        return False
    if kind=="string":
        return s.get("minLength",0)<=len(value)<=s.get("maxLength",len(value))
    if kind in ("number","integer"):
        return (s.get("minimum",value) <= value <= s.get("maximum",value)
                and ("exclusiveMinimum" not in s or value>s["exclusiveMinimum"])
                and ("exclusiveMaximum" not in s or value<s["exclusiveMaximum"]))
    return True


def grammar(schema):
    """Generate a compact, ordered JSON grammar for closed, fully specified objects.

    Open-ended objects and optional fields use final validation only. No user
    regex can reach the decoder. Numeric and length constraints are checked
    against the parsed result before a successful completion is emitted.
    """
    integer = r"-?(?:0|[1-9][0-9]*)"
    literal = lambda s: re.escape(compact(s))
    # Respect common whitespace-bearing BPE tokens such as a space + quote.
    ws = r"[ \t\r\n]{0,8}"
    comma = ws+","+ws

    # Nested arrays duplicate their item's fragment. Bound expansion at
    # every node before the parent constructs another copy. Falling back
    # only disables token guidance, never final schema validation.
    def build(s):
        fragment=expand(s)
        if len(fragment)>24000:
            raise ValueError()
        return fragment

    def expand(s):
        if "anyOf" in s:
            return "(?:"+"|".join(build(x) for x in s["anyOf"])+")"
        if "enum" in s:
            return "(?:"+"|".join(map(literal,s["enum"]))+")"
        k = s["type"]
        if k=="object":
            props = s["properties"]
            if s.get("additionalProperties") and not props or set(props)!=set(s["required"]):
                raise ValueError()
            pairs = comma.join(literal(name)+ws+":"+ws+build(part) for name,part in props.items())
            return r"\{"+ws+pairs+(ws if pairs else "")+r"\}"
        if k=="array":
            if s.get("maxItems")==0:
                return r"\["+ws+r"\]"
            item = build(s["items"])
            if len(item)>12000:
                raise ValueError()
            tail = "(?:"+comma+item+")*" if s.get("maxItems")!=1 else ""
            optional = "?" if not s.get("minItems",0) else ""
            return r"\["+ws+"(?:"+item+tail+ws+")"+optional+r"\]"
        return {"integer":integer,"number":integer+r"(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?",
                "boolean":r"(?:true|false)", "null":"null",
                "string":r'"(?:[^\x00-\x1f"\\]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"'}[k]
    try:
        pattern = ws+build(schema)
        return pattern if len(pattern)<=24000 else ""
    except ValueError:
        return ""
