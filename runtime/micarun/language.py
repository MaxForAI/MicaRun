"""Text stream boundaries and offline script conversion."""
import ctypes as c
import re
from functools import lru_cache


def final_segment(tail, stopped):
    # At a hard token limit the detokenizer may be holding the first few
    # bytes of a Unicode code point. Never change text already streamed.
    return tail if stopped else tail.rstrip("\ufffd")


def has_han(text):
    return bool(re.search(r"[\u3400-\u9fff]", text))


@lru_cache
def _framework():
    cf = c.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    ptr = c.c_void_p
    for name, result, args in [
        ("CFStringCreateMutable", ptr, [ptr, c.c_long]),
        ("CFStringAppendCString", None, [ptr, c.c_char_p, c.c_uint32]),
        ("CFStringTransform", c.c_bool, [ptr, ptr, ptr, c.c_bool]),
        ("CFStringGetCString", c.c_bool, [ptr, ptr, c.c_long, c.c_uint32]),
        ("CFRelease", None, [ptr]),
    ]:
        fn = getattr(cf, name)
        fn.restype, fn.argtypes = result, args
    return cf


def simplify(text):
    if not has_han(text):
        return text
    cf = _framework()
    src = cf.CFStringCreateMutable(None, 0)
    rule = cf.CFStringCreateMutable(None, 0)
    utf8 = 0x08000100
    try:
        cf.CFStringAppendCString(src, text.encode(), utf8)
        cf.CFStringAppendCString(rule, b"Traditional-Simplified", utf8)
        buf = c.create_string_buffer(len(text.encode()) * 4 + 1)
        if cf.CFStringTransform(src, None, rule, False) and cf.CFStringGetCString(
                src, buf, len(buf), utf8):
            return buf.value.decode()
        return text
    finally:
        cf.CFRelease(src)
        cf.CFRelease(rule)
