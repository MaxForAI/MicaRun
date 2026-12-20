"""Source-preserving notes and local passage ranking. No embeddings or network needed."""
from collections import Counter
import math
import re
import sys
import unicodedata

from .language import simplify

TOKEN=re.compile(r"[a-zà-ž0-9]+|[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff\uac00-\ud7af]+",re.I)
COMMON=set("a an the this it that is were to our from we for of or and about where please what are can in on does do "
           "who when which how was will me with there be have all is "
           "这个 一下 什么 怎么 我们 今天 现在 需要 一个 进行 可以 就是 具体 哪些 如何 について です する ます これ "
           "오늘 우리 하는 무엇 있는 에서".split())
ACTION=re.compile(
    r"待办|行动项|行动点|负责|截止|请(?:大家|你|您|在|于|把|将|记得|各位|务必|跟进|确认|完成|发|提交|整理)|"
    r"需要.{0,26}(?:提交|发给|交付|跟进|整理|确认|更新|完成)|(?:我|我们|由.{1,12})会.{0,10}(?:发送|发给|发出|整理|提交|跟进|修改|修复|确认|安排|公布|分享)|"
    r"(?:之前|[号点日一二三四五六七天]前|务必|记得|明天|下周|本周|这周)[^。?！]{0,18}(?:提交|交付|交给|发送|发给|发出|完成|跟进|更新|整理|共享|分享)|"
    r"担当|までに|お願いします|してください|共有します|宿題|期限|依頼|やること|"
    r"담당|까지.{0,24}(?:공유|전달|작성|제출|완료)|해 주세요|해주세요|하겠습니다|해야 합|하기로|기한|"
    r"\b(?:action items?|follow[- ]up|assigned to|to[- ]do|responsible for|due by|deadline|i['’]ll|we['’]ll|"
    r"(?:need|needs|has|have) to|(?:will|please|must|should) (?:\w+ ){0,2}(?:send|prepare|finish|review|contact|update|share|"
    r"deliver|confirm|write|draft|check|follow|schedule|submit|complete|call|arrange|meet|publish))\b",re.I)
NEGATED=re.compile(r"无需|不用|不需要|不要再|取消(?:了|这)|已经?完成|不必|没必要|取り消|不要です|할 필요 없|취소했|"
                   r"\b(?:no need|do not|already done|cancelled|canceled|won['’]t|not needed|no action)\b",re.I)
DECISION=re.compile(r"敲定|决定|决议|确认|一致同意|通过了|结论|改为|定在|计划|决定|确定|风险|上线|发布|预算|"
                    r"決定|合意|結論|確定|予算|リスク|결정|합의|예산|결론|확정|위험|"
                    r"\b(?:agree[ds]?|decide[ds]?|decision|approved|settled|confirm(?:ed)?|milestone|budget|"
                    r"risk|launch|deadline|priority|conclusion)\b",re.I)
FILLER=re.compile(r"^(?:嗯+|啊+|好的?|大家好|谢谢大家?|你好|はい|ええ|ありがとう|감사합니다|네|"
                  r"thanks?|thank you|hello|hi|ok(?:ay)?|uh+|um+|yes|no)[\s。！!.,，]*$",re.I)


def fold(text):
    """Normalize for matching only. Keep the original words and timecodes."""
    value=unicodedata.normalize("NFKC",text).casefold()
    if sys.platform=="darwin" and not re.search(r"[\u3040-\u30ff\uac00-\ud7af]",value):
        value=simplify(value)
    return CLOCK_NUMBER.sub(_clock_digits,value)


CLOCK_NUMBER=re.compile(r"(?<![\d零〇一二两三四五六七八九十])(\d{1,2}|[零〇一二两三四五六七八九]?十[一二三四五六七八九]?|[零〇一二两三四五六七八九])\s*(?=点|时|分|秒|月|号|万元|元)")
DIGITS={k:i for i,k in enumerate("零一二三四五六七八九")}
DIGITS.update({"〇":0,"两":2})


def _clock_digits(match):
    raw=match[1]
    if raw.isdecimal():
        return raw
    if "十" in raw:
        hi,lo=raw.split("十")
        return str(DIGITS.get(hi,1)*10+DIGITS.get(lo,0))
    return str(DIGITS[raw])


def terms(text):
    for token in TOKEN.findall(fold(text)):
        if token[0] < "\u3000":
            if token not in COMMON:
                yield token
            if token.endswith("s") and len(token)>=5:
                yield token[:-1]
        elif len(token)==1:
            yield token
        else:
            for i in range(len(token)-1):
                if token[i:i+2] not in COMMON:
                    yield token[i:i+2]


def split(text,limit=510):
    """Split at paragraph and sentence boundaries, retaining page and row order."""
    for para in re.split(r"\n\s*\n",text.strip()):
        line=para.strip()
        while line:
            cut=len(line)
            if cut>limit:
                cut=max(line.rfind(p,0,limit) for p in ("\n","。","！","？","！",". ","? ","! "," "))
                cut=cut+1 if cut>=limit//2 else limit
            piece=line[:cut].strip()
            if piece:
                yield piece
            line=line[cut:].strip()


def keywords(rows):
    return [Counter(terms(row["text"])) for row in rows]


def rank(rows,query,limit=10,*,exact=False):
    phrase=fold(query).strip()
    if not phrase:
        return []
    q=set(terms(phrase))
    tokens=keywords(rows) if not exact else None
    counts=Counter(k for group in tokens for k in group.keys() & q) if tokens else {}
    avg=max(1,sum(sum(t.values()) for t in tokens)/len(rows)) if tokens else 1
    scores=[]
    for i,row in enumerate(rows):
        where=fold(row["text"]).find(phrase)
        score=(8+len(q)) if where>=0 else 0
        if tokens:
            group=tokens[i]
            weight=.25+.75*sum(group.values())/avg
            for k in group.keys() & q:
                score+=math.log(1+(len(rows)-counts[k]+.5)/(counts[k]+.5))*group[k]*2.2/(group[k]+1.2*weight)
        if score:
            scores.append((score,i))
    return [i for _,i in sorted(scores,key=lambda x:(-x[0],x[1]))[:limit]]


def digest(rows,kind):
    """A chronological, extractive digest. Every reference is an original row."""
    tokens=keywords(rows)
    df=Counter(k for line in tokens for k in line)
    size=len(rows)
    actions=[]
    candidates=[]
    unique=set()
    decisions=[]
    for i,row in enumerate(rows):
        text=row["text"].strip()
        match_text=fold(text)
        key=match_text.strip(" .，。！!")
        if not key or key in unique or FILLER.fullmatch(match_text) or (kind=="meeting" and key=="[blank_audio]"):
            continue
        unique.add(key)
        action=any(ACTION.search(part) and not NEGATED.search(part) and not part.endswith("?")
                   for part in re.split(r"(?<=[。!?])|[;；]",match_text) if part)
        decision=bool(DECISION.search(match_text))
        if action and kind!="chat":
            actions.append(i)
        if decision:
            decisions.append(i)
        group=tokens[i]
        relevance=sum(math.log1p(df[k]) for k in group)/math.sqrt(1+len(group))
        score=(min(relevance,6)+4*decision+1.6*bool(action)+min(len(text)/35,1)
               +.8*bool(re.search(r"\d",text)))
        candidates.append((i,score))
    if not candidates:
        return dict(highlights=list(range(min(2,size))),actions=[],decisions=[])
    # Give later parts of a long meeting a guaranteed chance to surface.
    duration=rows[-1].get("to",0)
    windows=min(12,max(1,math.ceil(duration/300000) if duration else math.ceil(size/10)))
    top={}
    for i,score in candidates:
        n=(rows[i]["from"]*windows//duration if duration else i*windows//size)
        if n not in top or score>top[n][1]:
            top[n]=(i,score)
    selected={i for i,_ in top.values()}
    for i,_ in sorted(candidates,key=lambda pair:-pair[1]):
        if len(selected)>=max(4,windows):
            break
        selected.add(i)
    return dict(highlights=sorted(selected),actions=actions,decisions=decisions)
