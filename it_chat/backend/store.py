"""로컬 JSON 저장소: 사용자 DB(자산, 알려진 장애)와 사용자별 상태(State), 요청 로그."""

import json
import threading
import uuid
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).parent
DATA_DIR = BASE / "data"
STATE_DIR = DATA_DIR / "state"
LOG_DIR = BASE / "logs"
STATE_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)

_DB = json.loads((DATA_DIR / "db.json").read_text(encoding="utf-8"))
_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()
_log_lock = threading.Lock()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def user_lock(user_id: str) -> threading.RLock:
    """같은 사용자의 요청은 한 번에 하나씩 처리한다."""
    with _locks_guard:
        return _locks.setdefault(user_id, threading.RLock())


# ---------------------------------------------------------------- DB (읽기 전용)
def get_user(user_id: str) -> dict | None:
    return _DB["users"].get(user_id)


def user_assets(user_id: str) -> dict[str, dict]:
    """해당 사용자 소유의 자산만 돌려준다. 모든 도구는 이 함수를 통해서만 자산에 접근한다."""
    return {aid: a for aid, a in _DB["assets"].items() if a["owner_id"] == user_id}


def issues_for(asset_id: str, asset: dict) -> list[dict]:
    return [
        {k: v for k, v in i.items() if k != "affects"}
        for i in _DB["known_issues"]
        if asset_id in i["affects"]["asset_ids"] or asset["model"] in i["affects"]["models"]
    ]


# ---------------------------------------------------------------- State (사용자별 파일)
def new_confirmed() -> dict:
    return {
        "category": None, "asset_id": None, "os": None, "symptom": None,
        "scores": {f"m{i}": None for i in range(1, 8)},
        "total": None, "ratio": None, "scored_metrics": 0, "missing_info": [],
    }


def new_state(user_id: str) -> dict:
    return {
        "user_id": user_id, "conversation_id": "conv_" + uuid.uuid4().hex[:10], "created": now(),
        "confirmed": new_confirmed(), "facts": {}, "turns": [],
    }


def _state_path(user_id: str) -> Path:
    return STATE_DIR / f"user_{user_id}.json"


def load_state(user_id: str) -> dict:
    p = _state_path(user_id)
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return new_state(user_id)


def save_state(user_id: str, state: dict) -> None:
    _state_path(user_id).write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def archive_and_reset(user_id: str) -> dict:
    p = _state_path(user_id)
    if p.exists():
        p.rename(STATE_DIR / f"archive_user_{user_id}_{datetime.now():%Y%m%d_%H%M%S}.json")
    state = new_state(user_id)
    save_state(user_id, state)
    return state


# ---------------------------------------------------------------- 요청 로그
def append_log(record: dict) -> None:
    line = json.dumps(record, ensure_ascii=False)
    with _log_lock, (LOG_DIR / "requests.jsonl").open("a", encoding="utf-8") as f:
        f.write(line + "\n")
