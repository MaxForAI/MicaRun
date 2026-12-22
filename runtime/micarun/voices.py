"""Local voice presets. Only a four-field projection can cross the HTTP boundary."""
import json
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import threading

from .engines import RunError
from .planner import validate
from .routing import KOKORO_VOICES, QWEN_VOICES, SYSTEM

PRESET = re.compile(r"preset_[a-f0-9]{16}")


def safe_name(name):
    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 48 or any(ord(c)<32 for c in name):
        raise RunError("音色名称需为 1 至 48 个字符。")
    try:
        name.encode("utf-8")
    except UnicodeEncodeError as error:
        raise RunError("音色名称包含无效字符。") from error
    return name.strip()


def clean(raw):
    if not isinstance(raw, dict):
        raise RunError("音色参数错误。")
    args = validate("tts", {**raw, "text":"test", "stream":False})
    try:
        args["instructions"].encode("utf-8")
    except UnicodeEncodeError as error:
        raise RunError("声音描述包含无效字符。") from error
    return {k:args[k] for k in ("model","voice","instructions","rate","lightweight")}


class Voices:
    def __init__(self, data, worker=None):
        self.path = data/"voices.json"
        self.lock = threading.RLock()
        self.worker = worker
        self.system = {}
        self.saved = {}
        self.selected = ""
        self.damaged = self.path.is_symlink()
        if self.path.is_file() and not self.path.is_symlink():
            try:
                if self.path.stat().st_size > 512*1024:
                    raise ValueError()
                entries = json.loads(self.path.read_text())
                if not isinstance(entries["voices"], list) or len(entries["voices"])>128:
                    raise ValueError()
                for raw in entries["voices"]:
                    if not PRESET.fullmatch(raw["id"]) or raw["id"] in self.saved:
                        raise ValueError()
                    self.saved[raw["id"]] = dict(clean(raw), id=raw["id"], name=safe_name(raw["name"]),
                                                   shared=raw.get("shared") is True)
                if entries.get("selected") in self.saved:
                    self.selected = entries["selected"]
            except (ValueError, KeyError, TypeError, RunError, OSError, AttributeError):
                self.saved.clear()
                self.selected = ""
                self.damaged = True

    def refresh(self):
        if not self.worker:
            return
        try:
            rows = json.loads(subprocess.check_output([self.worker,"--list"],timeout=6,
                                                      stderr=subprocess.DEVNULL))
            local = {r["voice"]:r for r in rows if re.fullmatch(r"apple:[\w.-]{3,180}",r["voice"],re.ASCII)}
        except (subprocess.SubprocessError, OSError, KeyError, ValueError, TypeError):
            return
        with self.lock:
            self.system = local

    def automatic_system_voice(self, text):
        """Prefer an installed voice when kana or Hangul disambiguates CJK.
        Keep the existing Mandarin/English path for other input. A saved
        explicit voice always wins. Personal voices are excluded by the worker.
        """
        kana = len(re.findall(r"[\u3041-\u3096\u30a1-\u30fa\uff66-\uff9d]", text))
        hangul = len(re.findall(r"[\u1100-\u11ff\u3131-\u318e\uac00-\ud7a3]", text))
        if not (kana or hangul):
            return "auto"
        language, preferred = ("ja", "Kyoko") if kana > hangul else ("ko", "Yuna")
        with self.lock:
            choices = [v for v in self.system.values() if v["language"].split("-")[0] == language]
        if not choices:
            raise RunError("未安装对应语言的系统音色，请在 macOS 中添加或手动选择声音。")
        return max(choices, key=lambda v:(v.get("quality", 1), v.get("name") == preferred))["voice"]

    def available(self, row, installed):
        if row["model"] == SYSTEM:
            return not row["voice"].startswith("apple:") or row["voice"] in self.system
        return row["model"] in installed

    def snapshot(self, notice=""):
        with self.lock:
            if self.damaged:
                notice="无法读取音色库，已保留原文件。"
            return dict(event="voices", presets=list(self.saved.values()), selected=self.selected,
                        apple=list(self.system.values()), kokoro=KOKORO_VOICES, qwen=QWEN_VOICES, message=notice)

    def public(self, installed, model=""):
        with self.lock:
            return [dict(id=r["id"],name=r["name"],model=r["model"],available=self.available(r,installed))
                    for r in self.saved.values() if r["shared"] and (not model or model==r["model"])]

    def resolve(self, key, installed):
        with self.lock:
            row = self.saved.get(key)
            if not row or not row["shared"]:
                return None
            if not self.available(row,installed):
                return False
            return clean(row)

    def private_options(self, installed, grants):
        """A host uses None. An invited session gets an immutable set of IDs."""
        with self.lock:
            return [dict(id=row["id"], model=row["model"], name=row["name"])
                    for key, row in self.saved.items() if (grants is None or key in grants)
                    and self.available(row, installed)]

    def private_voice(self, key, installed, grants):
        # HTTP sharing and an SDK session grant are independent. Always look
        # up the live record so removing a preset also invalidates saved jobs.
        with self.lock:
            row = self.saved.get(key)
            if (not row or grants is not None and key not in grants
                    or not self.available(row, installed)):
                return None
            return clean(row)

    def update(self, msg):
        action = msg.get("action")
        if action == "refresh":
            self.refresh()
            return self.snapshot()
        with self.lock:
            if self.damaged or self.path.is_symlink():
                raise RunError("音色库异常，原文件已保留。")
            rows = self.saved.copy()
            selected = self.selected
            key = msg.get("preset", "")
            if not isinstance(key,str):
                raise RunError("无效的音色 ID。")
            if action=="create":
                if len(rows)>=128:
                    raise RunError("最多保留 128 个音色。")
                record=clean(msg.get("params"))
                if record["voice"].startswith("apple:") and record["voice"] not in self.system:
                    raise RunError("本机找不到这个系统音色，请重新选择。")
                selected = key = "preset_"+secrets.token_hex(8)
                rows[key] = dict(record,id=key,name=safe_name(msg.get("name")),shared=msg.get("shared") is True)
                notice = "音色已保存。"
            elif action=="select" and (key in rows or key==""):
                selected = key
                notice = ""
            elif key not in rows:
                raise RunError("找不到此音色。")
            elif action=="remove":
                del rows[key]
                if selected==key:
                    selected=""
                notice = "已删除音色。"
            elif action=="rename":
                rows[key]=dict(rows[key],name=safe_name(msg.get("name")))
                notice = "名称已更新，调用 ID 不变。"
            elif action=="share" and type(msg.get("shared")) is bool:
                rows[key]=dict(rows[key],shared=msg["shared"])
                notice = "已允许本机 API 调用。" if msg["shared"] else "已撤销本机 API 调用。"
            else:
                raise RunError("无效的音色操作。")
            with tempfile.NamedTemporaryFile(mode="w",dir=self.path.parent,delete=False) as f:
                temp = Path(f.name)
                try:
                    json.dump(dict(voices=list(rows.values()),selected=selected),f,ensure_ascii=False)
                    f.close()
                    temp.replace(self.path)
                finally:
                    temp.unlink(missing_ok=True)
            self.saved,self.selected=rows,selected
            return self.snapshot(notice)
