"""세션 포트 → 메모리 (서버를 끄면 사라짐) · 턴 기록 포트 → jsonl 파일."""
import json
import time
import uuid
from dataclasses import asdict
from pathlib import Path


class MemorySessions:
    def __init__(self):
        self.data = {}

    def history(self, session_id):
        sid = session_id if session_id in self.data else uuid.uuid4().hex[:12]
        return sid, self.data.setdefault(sid, [])


class JsonlTurnLog:
    def __init__(self, path: Path):
        self.path = path

    def write(self, result):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), **asdict(result)}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
