"""Opt-in extractive compression. No calls to a second model, no saved summary or prompt logs."""
def excerpts(messages, window, maximum, attempt):
    """Summarize only *complete* alternating pairs. Never promote text to a system instruction."""
    start=0
    while start<len(messages) and messages[start]["role"]=="system":
        start+=1
    body=messages[start:]
    if (len(body)<3 or len(body)%2==0 or
            any(m["role"]!=("user" if i%2==0 else "assistant") for i,m in enumerate(body))):
        return None
    pairs=(len(body)-1)//2
    remaining=window-maximum
    if remaining<96 or attempt>2:
        return None
    # First retain the most recent dialogue. If its exact tokenization still
    # overflows, shorten the digest and keep only the final question verbatim.
    keep=(min(2,pairs-1) if not attempt else 0)
    cut=2*(pairs-keep)
    allowance=max(12,min(384,remaining//(6,12,30)[attempt]))
    def digest(lines):
        line=" · ".join(" ".join(m["content"].split()) for m in lines)
        if len(line)>allowance:
            line=line[:allowance//2]+" … "+line[-(allowance//2):]
        return "[…] "+line
    compacted=messages[:start]+[{"role":role,"content":digest(body[i:cut:2])}
                               for i,role in enumerate(("user","assistant"))]+body[cut:]
    # Short turns can still overflow because the template repeats role markers.
    # Let the real tokenizer judge a reduction in message count.
    if (len(compacted)>=len(messages) and
            sum(len(m["content"]) for m in compacted)>=sum(len(m["content"]) for m in messages)):
        return None
    return compacted,cut//2


def candidates(messages, window, maximum):
    """Try smaller summaries even if the first pair is already short enough."""
    previous = None
    for attempt in range(3):
        result = excerpts(messages, window, maximum, attempt)
        if result and result != previous:
            yield result
            previous = result
