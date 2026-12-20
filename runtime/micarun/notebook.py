"""Session notes with opt-in local archives. Accessible only through the desktop bridge."""
from collections import OrderedDict
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time

from .engines import RunError
from .machine import MIB
from .passages import digest,fold,rank,split
from .precision import write_json
from .recovery import digest as sha256, fingerprint

MAX_TEXT=MIB
MAX_ROWS=12000
LIMIT=96
IDENTIFIER=re.compile(r"[0-9a-f]{32}")
EXT=re.compile(r"[a-z0-9]{1,10}")
BAD="资料无效或过大，请检查源文件。"
MISSING="资料已移除或无法读取。"
ERRORS=(TypeError,KeyError,AttributeError,ValueError,RecursionError,OverflowError,OSError,IndexError,RunError)


def require(ok,message=BAD):
    if not ok:
        raise RunError(message)


def valid_text(text,maximum=MAX_TEXT):
    require(isinstance(text,str) and 0<len(text)<=maximum and "\0" not in text)
    require(len(text.encode())<=MAX_TEXT)
    return text.strip()


def clean_title(text):
    title=" ".join(valid_text(text,1024).split())
    require(title)
    return title[:120]


def validate_rows(rows,kind):
    require(isinstance(rows,list) and 0<len(rows)<=MAX_ROWS and kind in ("document","meeting","chat"))
    if kind=="chat":
        require(2<=len(rows)<=500 and len(rows)%2==0)
    end=total=0
    for i,row in enumerate(rows):
        require(isinstance(row,dict) and valid_text(row["text"]))
        total+=len(row["text"].encode())
        require(total<=MAX_TEXT)
        if kind=="meeting":
            require(row.keys()=={"from","to","text"})
            a,b=row["from"],row["to"]
            require(type(a) is type(b) is int and end<=a<b<=7200000)
            end=b
        if kind=="document":
            require(row.keys()=={"text","page"})
            require(type(row["page"]) is int and 0<=row["page"]<=512)
        if kind=="chat":
            require(row.keys()=={"role","text"} and row["role"]==("assistant" if i%2 else "user"))
    return rows


def clone_media(src,dst):
    require(not src.is_symlink() and src.is_file() and 0<src.stat().st_size<=250*MIB)
    before=fingerprint(src)
    require(not os.path.lexists(dst))
    if subprocess.run(["/bin/cp","-c",str(src),str(dst)],stderr=subprocess.DEVNULL).returncode!=0:
        require(shutil.disk_usage(dst.parent).free>before[2]+128*MIB,"磁盘空间不足，无法保存录音。")
        shutil.copyfile(src,dst)
    require(fingerprint(src)==before and not dst.is_symlink() and dst.stat().st_size==before[2])
    dst.chmod(0o600)


def excerpt(text,query):
    hit=fold(text).find(fold(query))
    pos=max(0,hit-48)
    return ("…" if pos else "")+text[pos:pos+142]+("…" if len(text)>pos+142 else "")


class Notebook:
    def __init__(self,data,temp,emit):
        self.root=Path(data)/"notes"
        self.temp=Path(temp)/"notes"
        self.emit=emit
        self.lock=threading.RLock()
        self.items=OrderedDict()
        self.playable={}
        self.damaged=0
        if self.root.is_dir() and not self.root.is_symlink():
            for folder in self.root.iterdir():
                if not IDENTIFIER.fullmatch(folder.name) or not self.owned(folder):
                    continue
                try:
                    meta=folder/"note.json"
                    require(meta.is_file() and not meta.is_symlink() and meta.stat().st_nlink==1
                            and meta.stat().st_size<=8*MIB)
                    item=json.loads(meta.read_bytes())
                    require(item["key"]==folder.name and item["version"]==1)
                    require(item["title"]==clean_title(item["title"]))
                    require(all(type(item[k]) is int and 0<=item[k]<2**40 for k in ("created","expires")))
                    require(item["audio"]=="" or item["kind"]=="meeting" and EXT.fullmatch(item["audio"])
                            and re.fullmatch("[0-9a-f]{64}",item["audioHash"]))
                    if item["audio"] and not os.path.lexists(folder/("audio."+item["audio"])):
                        # A shutdown between removing a copy and committing its
                        # smaller manifest must not make the transcript unreadable.
                        item["audio"]=""
                        item.pop("audioHash",None)
                    require(len(self.items)<LIMIT)
                    validate_rows(item["rows"],item["kind"])
                    # Rebuild extracts from source, retaining checked references
                    # even if an updated classifier no longer selects the row.
                    old=item.get("digest",{}).get("actions",[])
                    size=len(item["rows"]) if item["kind"]!="chat" else 0
                    require(isinstance(old,list) and len(old)<=size and
                            all(type(i) is int and 0<=i<size for i in old))
                    item["digest"]=digest(item["rows"],item["kind"])
                    actions=set(item["digest"]["actions"])
                    allowed=actions.union(old)
                    checked=item["checked"]
                    require(isinstance(checked,list) and len(checked)<=len(allowed) and
                            all(type(i) is int and i in allowed for i in checked) and
                            len(checked)==len(set(checked)))
                    item["digest"]["actions"]=sorted(actions.union(checked))
                    item["saved"]=True
                    self.items[item["key"]]=item
                except ERRORS:
                    self.damaged+=1
        self.expire()

    def owned(self,folder):
        marker=folder/".micarun-note"
        try:
            return (folder.parent==self.root and not self.root.is_symlink() and not folder.is_symlink()
                    and not marker.is_symlink() and marker.is_file() and marker.stat().st_size==32
                    and marker.read_text()==folder.name)
        except (OSError,UnicodeError):
            return False

    def expire(self):
        for key,n in list(self.items.items()):
            if n["expires"] and n["expires"]<=time.time():
                try:
                    self.drop(key)
                except ERRORS:
                    self.damaged+=1
                    self.items.pop(key,None)

    def listing(self):
        with self.lock:
            self.expire()
            return [dict(key=n["key"],title=n["title"],kind=n["kind"],created=n["created"],
                         saved=n["saved"],audio=bool(n["audio"]),expires=n["expires"],count=len(n["rows"]))
                    for n in sorted(self.items.values(),key=lambda n:-n["created"])]

    def publish(self):
        self.emit(dict(event="notes",items=self.listing(),damaged=self.damaged))

    def open(self,key,focus=None,*,changed=False):
        n=self.items[key]
        safe={k:n[k] for k in ("key","title","kind","created","rows","digest","checked","saved","expires")}
        self.emit(dict(event="noteOpened",item=dict(safe,audio=bool(n["audio"])),focus=focus,changed=changed))

    def create(self,kind,title,rows,audio=None):
        validate_rows(rows,kind)
        item=dict(version=1,key=secrets.token_hex(16),kind=kind,title=clean_title(title),
                  rows=rows,digest=digest(rows,kind),checked=[],saved=False,
                  created=int(time.time()),expires=0,audio="")
        key=item["key"]
        with self.lock:
            self.expire()
            require(len(self.items)<LIMIT,"资料库已满，请先清除不再需要的资料。")
            if audio:
                ext=audio.suffix[1:].lower()
                if EXT.fullmatch(ext):
                    require(not self.temp.is_symlink())
                    self.temp.mkdir(mode=0o700,exist_ok=True)
                    dst=self.temp/(key+"."+ext)
                    try:
                        clone_media(audio,dst)
                        self.playable[key]=dst
                        item["audio"]=ext
                    except ERRORS:
                        dst.unlink(missing_ok=True)
                        self.emit(dict(event="notice",message="无法保留回听音频，转写和要点仍可使用。"))
            self.items[key]=item
            self.publish()
        return key

    def capture(self,task,result):
        if task.cancel.is_set():
            return
        try:
            rows=[{"from":s["from"],"to":s["to"],"text":s["text"].strip()}
                  for s in result["segments"] if s["text"].strip()]
            key=self.create("meeting",task.args["noteTitle"],rows,Path(task.args["path"]))
            result["noteKey"]=key
        except ERRORS:
            self.emit(dict(event="notice",message="未能整理这段录音。转写结果仍可使用。"))

    def add_document(self,title,pages):
        require(isinstance(pages,list) and 1<=len(pages)<=512)
        rows=[]
        for p in pages:
            require(isinstance(p,dict))
            for text in split(valid_text(p["text"])):
                require(len(rows)<MAX_ROWS)
                rows.append(dict(page=p["page"],text=text))
        require(rows,"没有可读取的文字。扫描件请先做文字识别。")
        return self.create("document",title,rows)

    def add_chat(self,title,messages):
        require(isinstance(messages,list) and 2<=len(messages)<=500 and len(messages)%2==0)
        rows=[]
        for i,m in enumerate(messages):
            role="assistant" if i%2 else "user"
            require(isinstance(m,dict) and m["role"]==role)
            rows.append(dict(role=role,text=valid_text(m["text"],64000)))
        return self.create("chat",title,rows)

    def drop(self,key):
        if self.items[key]["saved"]:
            folder=self.root/key
            require(self.owned(folder),MISSING)
            children=list(folder.iterdir())
            allowed={"note.json",".micarun-note","audio."+self.items[key]["audio"],".DS_Store"}
            require(all(p.name in allowed and p.is_file() and not p.is_symlink() for p in children),MISSING)
            with tempfile.TemporaryDirectory(dir=self.root,prefix=".discard-") as work:
                folder.rename(Path(work)/"owned")
        else:
            path=self.playable.pop(key,None)
            if path and path.parent==self.temp:
                require(not self.temp.is_symlink(),MISSING)
                path.unlink(missing_ok=True)
        self.items.pop(key,None)
        self.playable.pop(key,None)

    def save(self,key,days,include_audio,title):
        item=self.items[key]
        require(not item["saved"] and type(days) is int and days in (0,7,30) and type(include_audio) is bool)
        require(not self.root.is_symlink())
        self.root.mkdir(mode=0o700,exist_ok=True)
        updated=dict(item,title=clean_title(title),saved=True,expires=int(time.time())+days*86400 if days else 0)
        src=self.playable.get(key)
        if src:
            require(src.parent==self.temp and not self.temp.is_symlink(),MISSING)
        require(not include_audio or src,MISSING)
        with tempfile.TemporaryDirectory(dir=self.root,prefix=".save-") as stage:
            folder=Path(stage)/key
            folder.mkdir(mode=0o700)
            (folder/".micarun-note").write_text(key)
            if include_audio and src:
                target=folder/("audio."+item["audio"])
                clone_media(src,target)
                updated["audioHash"]=sha256(target)
            else:
                updated["audio"]=""
            write_json(folder/"note.json",updated)
            from .migration import _publish
            _publish(folder,self.root/key)
        self.items[key]=updated
        self.playable.pop(key,None)
        if src:
            src.unlink(missing_ok=True)

    def saved_audio(self,key):
        item=self.items[key]
        require(item["saved"] and item["kind"]=="meeting" and item["audio"],MISSING)
        folder=self.root/key
        dst=folder/("audio."+item["audio"])
        require(self.owned(folder) and not dst.is_symlink() and dst.is_file()
                and dst.stat().st_nlink==1 and dst.stat().st_size<=250*MIB and
                sha256(dst)==item["audioHash"],"找不到原来的录音或文件已改变。")
        return dst

    def revise(self,key,title,days,forget_audio=False):
        """Edit an existing local record. Renaming never extends its lifetime."""
        item=self.items[key]
        folder=self.root/key
        require(item["saved"] and self.owned(folder),MISSING)
        require(type(forget_audio) is bool and
                (days is None or type(days) is int and days in (0,7,30)))
        updated=dict(item,title=clean_title(title))
        if days is not None:
            updated["expires"]=int(time.time())+days*86400 if days else 0
        file=folder/"note.json"
        require(file.is_file() and not file.is_symlink() and file.stat().st_nlink==1,MISSING)
        if forget_audio:
            audio=self.saved_audio(key)
            updated["audio"]=""
            updated.pop("audioHash",None)
            # Write and close the replacement before removing anything. Operate
            # only on the verified, private archive copy, never the import URL.
            with tempfile.TemporaryDirectory(dir=self.root,prefix=".revise-") as staging:
                staged=Path(staging)/"note.json"
                write_json(staged,updated)
                require(self.owned(folder),MISSING)
                audio.unlink()
                item["audio"]=""
                item.pop("audioHash",None)
                staged.replace(file)
        else:
            write_json(file,updated)
        self.items[key]=updated

    def audio(self,key,index):
        item=self.items[key]
        require(item["kind"]=="meeting" and item["audio"] and type(index) is int
                and 0<=index<len(item["rows"]))
        if item["saved"]:
            dst=self.saved_audio(key)
        else:
            dst=self.playable[key]
            require(dst.parent==self.temp and not self.temp.is_symlink() and not dst.is_symlink() and dst.is_file())
        row=item["rows"][index]
        self.emit(dict(event="noteAudio",path=str(dst),key=key,index=index,
                       start=row["from"],end=row["to"]))

    def search(self,query,key=None):
        term=valid_text(query,240)
        require(term)
        results=[]
        for k,n in reversed(self.items.items()):
            if key and key!=k:
                continue
            hits=rank(n["rows"],term,limit=64,exact=True)
            if not hits and fold(term) in fold(n["title"]):
                hits=[0]
            for i in hits:
                row=n["rows"][i]
                results.append(dict(key=k,index=i,kind=n["kind"],title=n["title"],
                                    text=excerpt(row["text"],term),ms=row.get("from"),page=row.get("page")))
                if len(results)>=80:
                    return results
        return results

    def handle(self,msg):
        try:
            self._handle(msg)
        except ERRORS as exc:
            self.emit(dict(event="error",scope="notes",message=str(exc) if isinstance(exc,RunError) else BAD))

    def _handle(self,msg):
        with self.lock:
            before=len(self.items)
            self.expire()
            if len(self.items)!=before:
                self.publish()
            action=msg.get("action")
            key=msg.get("key")
            if action=="list":
                return self.publish()
            if action=="document":
                return self.open(self.add_document(msg["title"],msg["pages"]))
            if action=="chat":
                return self.open(self.add_chat(msg["title"],msg["messages"]))
            if action=="find":
                require(key is None or key in self.items,MISSING)
                return self.emit(dict(event="noteHits",query=msg["query"],key=key,
                                      items=self.search(msg["query"],key)))
            require(isinstance(key,str) and key in self.items,MISSING)
            n=self.items[key]
            if action=="delete":
                self.drop(key)
                self.publish()
                return
            if action=="open":
                index=msg.get("index")
                require(index is None or type(index) is int and 0<=index<len(n["rows"]))
                return self.open(key,index)
            if action=="listen":
                return self.audio(key,msg["index"])
            if action=="select":
                question=valid_text(msg["question"],600)
                require(question)
                ids=rank(n["rows"],question,limit=6)
                return self.emit(dict(event="noteSelection",key=key,question=question,indices=ids))
            if action=="toggle":
                index=msg["index"]
                require(type(index) is int and index in n["digest"]["actions"])
                checked=set(n["checked"])
                checked.symmetric_difference_update({index})
                updated=dict(n,checked=sorted(checked))
                if n["saved"]:
                    require(self.owned(self.root/key),MISSING)
                    write_json(self.root/key/"note.json",updated)
                self.items[key]=updated
            elif action=="save":
                self.save(key,msg["days"],msg.get("audio",False),msg["title"])
            elif action=="revise":
                self.revise(key,msg["title"],msg.get("days"),msg.get("forgetAudio",False))
            else:
                raise RunError(BAD)
            self.publish()
            self.open(key,changed=True)
