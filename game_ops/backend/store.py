"""게임 기록 조회(도구 구현)와 신고 저장소. 둘 다 SQLite(data/game.db)를 쓴다.

- 게임 기록 테이블은 읽기 전용이다. 모든 도구는 이 모듈의 함수로만 DB에 접근한다.
- 접수된 신고와 분석 결과는 reports 테이블에 한 건씩 저장한다(원본 이력은 서버에 보관).
- 도구 10개 (로스트아크판). 도구 설명·입력 스키마는 prompts.SCORE_TOOLS에 있다.
- 기준일(TODAY): 환경변수 GAME_TODAY(YYYY-MM-DD)가 있으면 그 날짜, 없으면 오늘.
  평가 스크립트는 결과가 매번 같도록 더미 DB 기준일 2026-11-23으로 고정한다.
"""

import json
import os
import uuid
from datetime import date, datetime

import db

db.ensure()

EVAL_TODAY = "2026-11-23"   # 더미 DB(seed.json)를 만든 기준일. 평가 스크립트가 GAME_TODAY로 넘긴다.
TODAY = date.fromisoformat(os.environ["GAME_TODAY"]) if os.environ.get("GAME_TODAY") else date.today()
RECENT_DAYS = 90            # "관련 정보 선별" 모드에서 볼 이력 기간


def _norm_id(s: str | None) -> str:
    return (s or "").strip().upper().replace(" ", "")


def _days_ago(d: str) -> int:
    return (TODAY - date.fromisoformat(d[:10])).days


def _one(sql: str, args=()) -> dict | None:
    with db.connect(readonly=True) as con:
        r = con.execute(sql, args).fetchone()
    return dict(r) if r else None


def _all(sql: str, args=()) -> list[dict]:
    with db.connect(readonly=True) as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def _not_found(kind: str, key_name: str, key: str) -> dict:
    return {"found": False, key_name: key, "message": f"해당 {kind} 기록이 없습니다."}


# ---------------------------------------------------------------- 레이드 기록 (고의 트롤, 버스 사기)
MEMBER_COLS = "m.nickname, p.class, m.role, m.deaths, m.mechanic_fails, m.damage_share, m.clear_count, m.left_at, m.disconnected_at"


def get_raid_record(raid_id: str) -> dict:
    """레이드 번호로 한 건 (파티원별 기록 포함). clear_count = 그 레이드 누적 클리어 횟수."""
    key = _norm_id(raid_id)
    r = _one("SELECT * FROM raids WHERE raid_id = ?", (key,))
    if r is None:
        return _not_found("레이드", "raid_id", key)
    r["party"] = _all(f"SELECT {MEMBER_COLS} FROM raid_members m LEFT JOIN players p ON p.nickname = m.nickname WHERE m.raid_id = ?", (key,))
    return {"found": True, **r}


def search_raids(nickname: str, date: str = "") -> dict:
    """닉네임이 참여했거나 모집(leader)한 레이드 목록. date(YYYY-MM-DD)를 주면 그날만. 번호를 모를 때 쓴다."""
    name = (nickname or "").strip()
    sql = ("SELECT DISTINCT r.raid_id, r.raid, r.date, r.leader, r.result FROM raids r LEFT JOIN raid_members m ON m.raid_id = r.raid_id "
           "WHERE (m.nickname = ? OR r.leader = ?)")
    args = [name, name]
    if date:
        sql += " AND substr(r.date, 1, 10) = ?"; args.append(date.strip()[:10])
    rows = _all(sql + " ORDER BY r.date", args)
    return {"found": bool(rows), "nickname": name, "date": date or None, "count": len(rows), "raids": rows}


def get_class_skills(class_name: str) -> dict:
    """직업의 특수 효과 스킬 (무적·은신 등). 버그 신고가 정상 스킬인지 확인할 때 쓴다."""
    name = (class_name or "").strip()
    rows = _all("SELECT skill, effect FROM class_skills WHERE class = ?", (name,))
    return {"found": bool(rows), "class": name, "skills": rows}


# ---------------------------------------------------------------- 채팅 로그 (욕설·비매너, 트롤, 사기, 현금 거래)
def get_chat_logs(nickname: str = "", raid_id: str = "") -> dict:
    """닉네임이 보낸·받은 채팅, 또는 레이드 번호의 공격대 채팅. 둘 다 주면 둘 다 만족하는 것만."""
    name, ctx = (nickname or "").strip(), _norm_id(raid_id)
    if not name and not ctx:
        return {"found": False, "message": "nickname 또는 raid_id 중 하나는 필요합니다."}
    cond, args = [], []
    if name:
        cond.append("(speaker = ? OR recipient = ?)"); args += [name, name]
    if ctx:
        cond.append("context = ?"); args.append(ctx)
    rows = _all(f"SELECT time, channel, context, speaker, recipient, text FROM chat_logs WHERE {' AND '.join(cond)} ORDER BY time", args)
    return {"found": bool(rows), "nickname": name or None, "raid_id": ctx or None, "count": len(rows), "messages": rows}


# ---------------------------------------------------------------- 거래소·경매장 (거래 사기)
def get_auction_record(auction_id: str) -> dict:
    key = _norm_id(auction_id)
    r = _one("SELECT * FROM auctions WHERE auction_id = ?", (key,))
    return {"found": True, **r} if r else _not_found("거래소·경매장", "auction_id", key)


# ---------------------------------------------------------------- 1:1 거래 (현금 거래)
def get_trade_record(trade_id: str) -> dict:
    key = _norm_id(trade_id)
    r = _one("SELECT * FROM trades WHERE trade_id = ?", (key,))
    return {"found": True, **r} if r else _not_found("1:1 거래", "trade_id", key)


# ---------------------------------------------------------------- 우편 (버스 선입금, 현금 거래)
def get_mail_record(mail_id: str = "", nickname: str = "") -> dict:
    """우편 번호로 한 건, 또는 닉네임이 보낸·받은 우편 전체."""
    if mail_id:
        key = _norm_id(mail_id)
        rows = _all("SELECT * FROM mails WHERE mail_id = ?", (key,))
    elif nickname:
        name = nickname.strip()
        rows = _all("SELECT * FROM mails WHERE sender = ? OR recipient = ? ORDER BY date", (name, name))
    else:
        return {"found": False, "message": "mail_id 또는 nickname 중 하나는 필요합니다."}
    for r in rows:
        r["items"] = json.loads(r["items"] or "[]")
    return {"found": bool(rows), "count": len(rows), "mails": rows}


# ---------------------------------------------------------------- 접속·사냥 기록 (작업장·매크로)
def get_session_record(nickname: str) -> dict:
    name = (nickname or "").strip()
    r = _one("SELECT * FROM sessions WHERE nickname = ?", (name,))
    if r is None:
        return _not_found("접속", "nickname", name)
    r["same_ip_accounts"] = [x["nickname"] for x in _all("SELECT nickname FROM sessions WHERE ip = ? AND nickname != ?", (r["ip"], name))]
    return {"found": True, **r}


# ---------------------------------------------------------------- 이상 기록 + 알려진 버그 (버그 악용)
def get_anomaly_records(nickname: str) -> dict:
    name = (nickname or "").strip()
    rows = _all("SELECT * FROM anomalies WHERE nickname = ? ORDER BY time", (name,))
    bug_ids = sorted({r["bug_id"] for r in rows if r["bug_id"]})
    bugs = _all(f"SELECT * FROM known_bugs WHERE bug_id IN ({','.join('?' * len(bug_ids))})", bug_ids) if bug_ids else []
    return {"found": bool(rows), "nickname": name, "count": len(rows), "anomalies": rows, "related_bugs": bugs}


# ---------------------------------------------------------------- 플레이어 신고·제재 이력 (반복 위반)
def get_player_history(nickname: str, mode: str = "selected") -> dict:
    """mode="full": 전체 이력을 그대로 돌려준다(Context 비교 실험의 '전체 이력' 조건).
    mode="selected": 신고 이력은 최근 RECENT_DAYS일만 유형별 건수로 요약하고, 제재 이력은 기간과 상관없이 전부 준다
    (우선순위 기준: 같은 유형 제재가 있으면 기간 무관하게 높음, 2026-11-24 결정 3B).
    """
    name = (nickname or "").strip()
    p = _one("SELECT * FROM players WHERE nickname = ?", (name,))
    if p is None:
        return {"found": False, "nickname": name, "message": "해당 닉네임의 플레이어가 없습니다."}
    reports = _all("SELECT date, reporter, type, result FROM report_history WHERE target = ? ORDER BY date", (name,))
    sanctions = _all("SELECT date, type, action FROM sanctions WHERE target = ? ORDER BY date", (name,))
    if mode == "full":
        return {"found": True, **p, "reports": reports, "sanctions": sanctions}

    recent_r = [r for r in reports if _days_ago(r["date"]) <= RECENT_DAYS]

    by_type: dict[str, dict] = {}
    for r in recent_r:
        t = by_type.setdefault(r["type"], {"신고": 0})
        t["신고"] += 1
        t[r["result"]] = t.get(r["result"], 0) + 1
    return {
        "found": True, **p,
        "period": f"최근 {RECENT_DAYS}일 (기준일 {TODAY})",
        "recent_reports_by_type": by_type,
        "sanctions_all_time": sanctions,
        "older_reports": f"{RECENT_DAYS}일 이전 신고 {len(reports) - len(recent_r)}건 (생략)",
    }


TOOLS = {
    "get_raid_record": lambda i, m: get_raid_record(i.get("raid_id", "")),
    "search_raids": lambda i, m: search_raids(i.get("nickname", ""), i.get("date", "")),
    "get_class_skills": lambda i, m: get_class_skills(i.get("class_name", "")),
    "get_chat_logs": lambda i, m: get_chat_logs(i.get("nickname", ""), i.get("raid_id", "")),
    "get_auction_record": lambda i, m: get_auction_record(i.get("auction_id", "")),
    "get_trade_record": lambda i, m: get_trade_record(i.get("trade_id", "")),
    "get_mail_record": lambda i, m: get_mail_record(i.get("mail_id", ""), i.get("nickname", "")),
    "get_session_record": lambda i, m: get_session_record(i.get("nickname", "")),
    "get_anomaly_records": lambda i, m: get_anomaly_records(i.get("nickname", "")),
    "get_player_history": lambda i, m: get_player_history(i.get("nickname", ""), mode=m),
}


def run_tool(name: str, inp: dict, history_mode: str = "selected") -> dict:
    fn = TOOLS.get(name)
    return fn(inp, history_mode) if fn else {"error": f"알 수 없는 도구: {name}"}


# ---------------------------------------------------------------- 신고 저장소
def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def new_report_id() -> str:
    return "RQ-" + datetime.now().strftime("%m%d") + "-" + uuid.uuid4().hex[:6]


def save_report(rec: dict) -> None:
    priority = ((rec.get("analysis") or {}).get("scoring") or {}).get("priority")
    with db.connect() as con:
        con.execute(
            "INSERT INTO reports (report_id, created_at, status, priority, record) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(report_id) DO UPDATE SET status = excluded.status, priority = excluded.priority, record = excluded.record",
            (rec["report_id"], rec.get("created_at") or now(), rec.get("status"), priority, json.dumps(rec, ensure_ascii=False)))


def load_report(report_id: str) -> dict | None:
    r = _one("SELECT record FROM reports WHERE report_id = ?", (report_id,))
    return json.loads(r["record"]) if r else None


def list_reports(limit: int = 200, offset: int = 0) -> list[dict]:
    """검토 큐 순서: 처리 중·오류 먼저 → 우선순위(높음·보통·낮음) → 최신순."""
    sql = ("SELECT record FROM reports ORDER BY (status = 'done'), "
           "CASE priority WHEN '높음' THEN 0 WHEN '보통' THEN 1 WHEN '낮음' THEN 2 ELSE 3 END, created_at DESC "
           "LIMIT ? OFFSET ?")
    return [json.loads(r["record"]) for r in _all(sql, (limit, offset))]


def report_ids_with_status(status: str) -> list[str]:
    return [r["report_id"] for r in _all("SELECT report_id FROM reports WHERE status = ?", (status,))]
