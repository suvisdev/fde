"""게임 신고 검토 서비스 (FastAPI 백엔드). 로스트아크판.

구조: Web(HTML) ↔ FastAPI ↔ LLM 파이프라인(tasks.py, Claude Code 헤드리스) / SQLite(data/game.db, 더미 데이터).
- 모델 호출과 도구 실행은 전부 서버에서만 한다.
- 신고 접수 → 백그라운드로 분류 → 추출 → 조회+채점 → 검토 큐에 우선순위 순으로 표시.
- 정보가 부족한 신고는 운영자가 레이드 번호 등을 보충해 다시 분석할 수 있다.
- 검토 화면과 운영자 API는 로그인(HTTP Basic)이 필요하다. 신고자는 접수와 자기 신고의 진행 상태만 본다.
- 서버가 재시작되면 '처리 중'으로 남은 신고를 다시 분석한다.
- 분석 작업과 저장 잠금이 이 프로세스 안에 있으므로 서버는 프로세스 1개로 띄운다 (uvicorn --workers 금지).

설정 (환경변수, 모두 선택):
    HOST, PORT                    기본 127.0.0.1, 8100
    ANALYZE_WORKERS               동시에 분석할 신고 수, 기본 4
    REVIEW_USER, REVIEW_PASSWORD  운영자 로그인. 비밀번호가 없으면 시작할 때 임시 비밀번호를 만들어 로그에 한 번 찍는다
    SUBMIT_LIMIT_PER_MIN          IP 하나가 1분에 접수할 수 있는 건수, 기본 10
    GAME_TODAY, GAME_DB_PATH      store.py / db.py 참고

실행 (프로젝트 루트에서):
    cd game_ops\\backend
    ..\\..\\venv\\Scripts\\python.exe main.py
    신고 화면 http://127.0.0.1:8100 , 검토 화면 http://127.0.0.1:8100/review
"""

import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

import store
import tasks

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("game_ops")

FRONTEND = Path(__file__).resolve().parent.parent / "frontend"
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8100"))
SUBMIT_LIMIT_PER_MIN = int(os.environ.get("SUBMIT_LIMIT_PER_MIN", "10"))
REVIEW_USER = os.environ.get("REVIEW_USER", "operator")
REVIEW_PASSWORD = os.environ.get("REVIEW_PASSWORD") or ""
PRIORITY_ORDER = {"높음": 0, "보통": 1, "낮음": 2}

pool = ThreadPoolExecutor(max_workers=int(os.environ.get("ANALYZE_WORKERS", "4")))
_save_lock = threading.Lock()  # 읽고-고치고-저장하는 구간을 한 번에 하나만 (분석 저장 ↔ 보충 메모)


# ---------------------------------------------------------------- 운영자 로그인
basic = HTTPBasic(realm="game_ops review")


def operator(cred: HTTPBasicCredentials = Depends(basic)) -> str:
    ok_user = secrets.compare_digest(cred.username.encode(), REVIEW_USER.encode())
    ok_pw = secrets.compare_digest(cred.password.encode(), REVIEW_PASSWORD.encode())
    if not (ok_user and ok_pw):
        raise HTTPException(401, "로그인이 필요합니다.", headers={"WWW-Authenticate": 'Basic realm="game_ops review"'})
    return cred.username


# ---------------------------------------------------------------- 접수 횟수 제한 (IP별, 최근 60초)
_submits: dict[str, deque] = defaultdict(deque)
_submit_lock = threading.Lock()


def rate_limit(request: Request) -> None:
    ip = request.client.host if request.client else "?"
    now = time.monotonic()
    with _submit_lock:
        q = _submits[ip]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= SUBMIT_LIMIT_PER_MIN:
            raise HTTPException(429, "잠시 후 다시 접수해 주세요.")
        q.append(now)


# ---------------------------------------------------------------- 분석
def analyze(report_id: str) -> None:
    rec = store.load_report(report_id)
    if rec is None:
        return
    used = len(rec["supplements"])
    form = {**rec["form"], "detail": rec["form"]["detail"] + "".join(f"\n(운영자 보충: {n})" for n in rec["supplements"])}
    t0 = time.time()
    try:
        analysis = tasks.run_pipeline(form, report_date=rec["created_at"][:10])
        result = {"analysis": analysis, "status": "done", "error": None}
        meta = analysis["meta"]
        cost = sum(m.get("cost_usd_est", 0) for k, m in meta.items() if isinstance(m, dict) and k in ("classify", "extract", "score"))
        log.info("analysis done report=%s priority=%s latency=%.1fs cost_est=$%.4f", report_id,
                 analysis["scoring"].get("priority"), time.time() - t0, cost)
    except Exception as e:  # 실패도 기록해 화면에 보여준다
        result = {"status": "error", "error": f"{type(e).__name__}: {e}"}
        log.exception("analysis failed report=%s latency=%.1fs", report_id, time.time() - t0)
    with _save_lock:
        latest = store.load_report(report_id)
        if latest is None or len(latest["supplements"]) != used:
            return  # 분석 중 보충 메모가 추가됨 → 메모를 반영한 새 분석의 결과를 기다린다
        latest.update(result, analyzed_at=store.now())
        store.save_report(latest)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global REVIEW_PASSWORD
    if not REVIEW_PASSWORD:
        REVIEW_PASSWORD = secrets.token_urlsafe(12)
        log.warning("REVIEW_PASSWORD가 없어 임시 비밀번호를 만들었습니다 (재시작하면 바뀜): %s / %s", REVIEW_USER, REVIEW_PASSWORD)
    stuck = store.report_ids_with_status("processing")
    for rid in stuck:  # 재시작 전에 끝나지 못한 분석을 다시 돌린다
        pool.submit(analyze, rid)
    if stuck:
        log.info("재시작 복구: 처리 중이던 신고 %d건 다시 분석", len(stuck))
    yield
    pool.shutdown(wait=False, cancel_futures=True)


app = FastAPI(title="로스트아크 신고 검토", lifespan=lifespan)


class ReportBody(BaseModel):
    reporter: str = Field(default="", max_length=40)
    type: str = Field(default="", max_length=20)
    related_id: str = Field(default="", max_length=20)
    target: str = Field(default="", max_length=40)
    target_unknown: bool = False
    occurred_at: str = Field(default="", max_length=20)
    evidence: list[str] = Field(default_factory=list, max_length=10)
    detail: str = Field(min_length=2, max_length=3000)


class SupplementBody(BaseModel):
    note: str = Field(min_length=1, max_length=500)


# ---------------------------------------------------------------- 신고자 API (로그인 없음)
@app.post("/api/reports", dependencies=[Depends(rate_limit)])
def create_report(body: ReportBody) -> dict:
    rec = {
        "report_id": store.new_report_id(), "created_at": store.now(), "reporter": body.reporter.strip() or None,
        "form": {k: (v.strip() if isinstance(v, str) else v) for k, v in body.model_dump().items()}, "supplements": [], "status": "processing", "analysis": None, "error": None,
    }
    store.save_report(rec)
    pool.submit(analyze, rec["report_id"])
    log.info("report received report=%s", rec["report_id"])
    return {"report_id": rec["report_id"], "status": rec["status"]}


@app.get("/api/reports/{report_id}/status")
def report_status(report_id: str) -> dict:
    """신고자 화면용: 진행 상태와 분류 결과만. 조회한 게임 기록·다른 플레이어 정보는 주지 않는다."""
    rec = store.load_report(report_id)
    if rec is None:
        raise HTTPException(404, "신고가 없습니다.")
    a = rec.get("analysis") or {}
    c, s = a.get("classification") or {}, a.get("scoring") or {}
    return {"report_id": report_id, "status": rec["status"], "primary": c.get("primary"),
            "type_mismatch": c.get("type_mismatch"), "priority": s.get("priority"),
            "error": "분석 중 오류가 났습니다. 운영자가 확인합니다." if rec["status"] == "error" else None}


# ---------------------------------------------------------------- 운영자 API (로그인 필요)
def _summary(rec: dict) -> dict:
    a = rec.get("analysis") or {}
    c, e, s = a.get("classification") or {}, a.get("extraction") or {}, a.get("scoring") or {}
    return {
        "report_id": rec["report_id"], "created_at": rec["created_at"], "status": rec["status"],
        "text": rec["form"]["detail"][:80], "form_type": rec["form"].get("type"), "primary": c.get("primary"),
        "type_mismatch": c.get("type_mismatch"), "target": e.get("target"), "related_id": e.get("related_id"),
        "priority": s.get("priority"), "fact_check": s.get("fact_check"),
    }


@app.post("/api/reports/{report_id}/supplement")
def supplement(report_id: str, body: SupplementBody, user: str = Depends(operator)) -> dict:
    with _save_lock:
        rec = store.load_report(report_id)
        if rec is None:
            raise HTTPException(404, "신고가 없습니다.")
        rec["supplements"].append(body.note.strip())
        rec["status"] = "processing"
        store.save_report(rec)
    pool.submit(analyze, report_id)
    log.info("supplement added report=%s by=%s", report_id, user)
    return {"report_id": report_id, "status": "processing"}


@app.get("/api/reports", dependencies=[Depends(operator)])
def list_reports(limit: int = 200, offset: int = 0) -> list[dict]:
    """처리 중/오류가 위, 그다음 우선순위 → 최신순. 정렬과 페이지 나누기는 DB가 한다."""
    limit = max(1, min(limit, 500))
    return [_summary(r) for r in store.list_reports(limit=limit, offset=max(0, offset))]


@app.get("/api/reports/{report_id}", dependencies=[Depends(operator)])
def get_report(report_id: str) -> dict:
    rec = store.load_report(report_id)
    if rec is None:
        raise HTTPException(404, "신고가 없습니다.")
    return rec


# ---------------------------------------------------------------- 화면, 상태 확인
@app.get("/")
def page_submit():
    return FileResponse(FRONTEND / "index.html")


@app.get("/review", dependencies=[Depends(operator)])
def page_review():
    return FileResponse(FRONTEND / "review.html")


@app.get("/health")
def health() -> dict:
    return {"ok": True, "processing": len(store.report_ids_with_status("processing"))}


if __name__ == "__main__":
    uvicorn.run(app, host=HOST, port=PORT)
