"""SQLite DB: 스키마, 시드 적재, 연결.

- 파일: data/game.db (게임 기록 + 접수된 신고). 지워도 `python db.py`로 다시 만든다.
- 게임 기록의 원본은 data/seed.json이다. 기록을 고치면 seed.json을 고치고 다시 만든다.
- 접수된 신고(reports)는 시드에 없고, 다시 만들어도 지우지 않는다 (--reset이면 지움).
- 환경변수 GAME_DB_PATH로 DB 파일 위치를 바꿀 수 있다 (테스트·배포용).

실행 (backend 폴더에서):
    ..\\..\\venv\\Scripts\\python.exe db.py          # 게임 기록 다시 적재 (신고는 유지)
    ..\\..\\venv\\Scripts\\python.exe db.py --reset  # 신고까지 전부 지우고 새로 만듦
"""

import json
import os
import sqlite3
import sys
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
DB_PATH = Path(os.environ["GAME_DB_PATH"]) if os.environ.get("GAME_DB_PATH") else DATA_DIR / "game.db"
SEED_PATH = DATA_DIR / "seed.json"

GAME_SCHEMA = """
CREATE TABLE players (
    nickname TEXT PRIMARY KEY, account_id TEXT NOT NULL, class TEXT, item_level INTEGER, guild TEXT, joined TEXT);
CREATE TABLE raids (
    raid_id TEXT PRIMARY KEY, raid TEXT NOT NULL, date TEXT NOT NULL, leader TEXT, result TEXT);
CREATE INDEX raid_date ON raids(date);
CREATE TABLE raid_members (
    raid_id TEXT NOT NULL REFERENCES raids(raid_id), nickname TEXT NOT NULL, role TEXT,
    deaths INTEGER, mechanic_fails INTEGER, damage_share REAL, clear_count INTEGER, left_at TEXT, disconnected_at TEXT,
    PRIMARY KEY (raid_id, nickname));
CREATE INDEX member_nick ON raid_members(nickname);
CREATE TABLE chat_logs (
    chat_id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, channel TEXT NOT NULL,
    context TEXT, speaker TEXT NOT NULL, recipient TEXT, text TEXT NOT NULL);
CREATE INDEX chat_speaker ON chat_logs(speaker);
CREATE INDEX chat_context ON chat_logs(context);
CREATE TABLE auctions (
    auction_id TEXT PRIMARY KEY, date TEXT NOT NULL, market TEXT, seller TEXT, buyer TEXT, item TEXT,
    price INTEGER, market_price INTEGER);
CREATE TABLE trades (
    trade_id TEXT PRIMARY KEY, date TEXT NOT NULL, a TEXT, b TEXT, a_gave TEXT, b_gave TEXT);
CREATE TABLE mails (
    mail_id TEXT PRIMARY KEY, date TEXT NOT NULL, sender TEXT, recipient TEXT, gold INTEGER,
    items TEXT);
CREATE INDEX mail_sender ON mails(sender);
CREATE INDEX mail_recipient ON mails(recipient);
CREATE TABLE sessions (
    nickname TEXT PRIMARY KEY, period TEXT, avg_daily_hours REAL, max_continuous_hours REAL, ip TEXT,
    same_spot_ratio REAL, loot_per_hour REAL, party_minutes INTEGER, chat_count INTEGER);
CREATE TABLE anomalies (
    anomaly_id TEXT PRIMARY KEY, time TEXT NOT NULL, nickname TEXT, context TEXT, type TEXT, detail TEXT, bug_id TEXT);
CREATE TABLE class_skills (
    class TEXT NOT NULL, skill TEXT NOT NULL, effect TEXT);
CREATE TABLE known_bugs (
    bug_id TEXT PRIMARY KEY, location TEXT, description TEXT, reported_at TEXT, patched_at TEXT);
CREATE TABLE report_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, reporter TEXT, target TEXT, type TEXT, result TEXT);
CREATE TABLE sanctions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, target TEXT, type TEXT, action TEXT);
"""
GAME_TABLES = ["raid_members", "raids", "players", "chat_logs", "auctions", "trades", "mails",
               "sessions", "anomalies", "class_skills", "known_bugs", "report_history", "sanctions"]

REPORT_SCHEMA = """
CREATE TABLE IF NOT EXISTS reports (
    report_id TEXT PRIMARY KEY, created_at TEXT NOT NULL, status TEXT, priority TEXT, record TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS report_queue ON reports(status, priority, created_at);
"""


def connect(readonly: bool = False) -> sqlite3.Connection:
    """호출마다 새 연결을 연다 (스레드마다 따로 쓰기 위함). 행은 dict처럼 꺼낼 수 있다.
    readonly=True: SQLite 수준 읽기 전용(mode=ro). 조회 도구·신고 읽기는 이 연결만 쓴다."""
    con = (sqlite3.connect(f"{DB_PATH.resolve().as_uri()}?mode=ro", uri=True, timeout=10) if readonly
           else sqlite3.connect(DB_PATH, timeout=10))
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    return con


def _insert(con, table: str, row: dict) -> None:
    cols = list(row)
    con.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", [row[c] for c in cols])


def build(reset_reports: bool = False) -> dict:
    seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = connect()
    with con:
        con.execute("PRAGMA journal_mode = WAL")
        for t in GAME_TABLES:
            con.execute(f"DROP TABLE IF EXISTS {t}")
        if reset_reports:
            con.execute("DROP TABLE IF EXISTS reports")
        con.executescript(GAME_SCHEMA)
        _ensure_reports(con)

        for nick, p in seed["players"].items():
            _insert(con, "players", {"nickname": nick, **p})
        for rid, r in seed["raids"].items():
            _insert(con, "raids", {"raid_id": rid, "raid": r["raid"], "date": r["date"], "leader": r.get("leader"), "result": r["result"]})
            for m in r["party"]:
                _insert(con, "raid_members", {"raid_id": rid, **m})
        for c in seed["chat_logs"]:
            _insert(con, "chat_logs", {"time": c["time"], "channel": c["channel"], "context": c.get("context"),
                                       "speaker": c["speaker"], "recipient": c.get("to"), "text": c["text"]})
        for aid, a in seed["auctions"].items():
            _insert(con, "auctions", {"auction_id": aid, **a})
        for tid, t in seed["trades"].items():
            _insert(con, "trades", {"trade_id": tid, **t})
        for mid, m in seed["mails"].items():
            _insert(con, "mails", {"mail_id": mid, "date": m["date"], "sender": m["from"], "recipient": m["to"],
                                   "gold": m["gold"], "items": json.dumps(m["items"], ensure_ascii=False)})
        for nick, s in seed["sessions"].items():
            _insert(con, "sessions", {"nickname": nick, **s})
        for aid, a in seed["anomalies"].items():
            _insert(con, "anomalies", {"anomaly_id": aid, **a})
        for c in seed.get("class_skills", []):
            _insert(con, "class_skills", c)
        for bid, b in seed["known_bugs"].items():
            _insert(con, "known_bugs", {"bug_id": bid, **b})
        for r in seed["report_history"]:
            _insert(con, "report_history", r)
        for s in seed["sanctions"]:
            _insert(con, "sanctions", s)
    counts = {t: con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in GAME_TABLES + ["reports"]}
    con.close()
    return counts


def _ensure_reports(con) -> None:
    """reports 테이블을 만들고, priority 칸이 없던 옛 DB는 칸을 추가해 기존 기록에서 채운다."""
    cols = [r[1] for r in con.execute("PRAGMA table_info(reports)")]
    if cols and "priority" not in cols:
        con.execute("ALTER TABLE reports ADD COLUMN priority TEXT")
        con.execute("UPDATE reports SET priority = json_extract(record, '$.analysis.scoring.priority')")
    con.executescript(REPORT_SCHEMA)


def ensure() -> None:
    """서버 시작 때 호출: DB 파일이 없으면 시드로 만들고, 있으면 reports 테이블만 최신 형태로 맞춘다."""
    if not DB_PATH.exists():
        build()
        return
    con = connect()
    with con:
        _ensure_reports(con)
    con.close()


if __name__ == "__main__":
    print(build(reset_reports="--reset" in sys.argv))
