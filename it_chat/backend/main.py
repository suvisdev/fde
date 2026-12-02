"""IT 요청 웹 서비스 (FastAPI 백엔드).

구조: Web(HTML) ↔ FastAPI ↔ Anthropic Messages API, State/DB는 로컬 JSON.
- API 키, 모델 호출, 도구 실행은 전부 서버에서만 처리한다.
- 로그인은 사용자 id만 입력받는다. 서버가 세션 쿠키로 id를 기억하고, 모든 DB 조회는 그 id로 제한된다.

실행:
    cd it_chat
    ..\\venv\\Scripts\\python.exe main.py
    브라우저에서 http://127.0.0.1:8000
"""

import secrets
from pathlib import Path

import uvicorn
from fastapi import Cookie, Depends, FastAPI, HTTPException, Response
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import agent
import store

STATIC = Path(__file__).resolve().parent.parent / "frontend"
app = FastAPI(title="IT 요청 챗봇")
app.mount("/static", StaticFiles(directory=STATIC), name="static")

SESSIONS: dict[str, str] = {}  # 세션 토큰 → 사용자 id (메모리)
COOKIE = "sid"


def current_user(sid: str | None = Cookie(default=None, alias=COOKIE)) -> str:
    uid = SESSIONS.get(sid or "")
    if uid is None:
        raise HTTPException(status_code=401, detail="로그인이 필요합니다.")
    return uid


class LoginBody(BaseModel):
    user_id: str = Field(min_length=1, max_length=20)


class ChatBody(BaseModel):
    message: str = Field(min_length=1, max_length=1000)


# ---------------------------------------------------------------- 페이지
@app.get("/")
def login_page(sid: str | None = Cookie(default=None, alias=COOKIE)):
    if SESSIONS.get(sid or ""):
        return RedirectResponse("/chat")
    return FileResponse(STATIC / "login.html")


@app.get("/chat")
def chat_page(sid: str | None = Cookie(default=None, alias=COOKIE)):
    if not SESSIONS.get(sid or ""):
        return RedirectResponse("/")
    return FileResponse(STATIC / "chat.html")


# ---------------------------------------------------------------- 인증
@app.post("/api/login")
def login(body: LoginBody, response: Response):
    uid = body.user_id.strip()
    user = store.get_user(uid)
    if user is None:
        raise HTTPException(status_code=404, detail="등록되지 않은 사용자 id입니다.")
    sid = secrets.token_urlsafe(24)
    SESSIONS[sid] = uid
    response.set_cookie(COOKIE, sid, httponly=True, samesite="lax", max_age=60 * 60 * 8)
    return {"user_id": uid, "name": user["name"]}


@app.post("/api/logout")
def logout(response: Response, sid: str | None = Cookie(default=None, alias=COOKIE)):
    SESSIONS.pop(sid or "", None)
    response.delete_cookie(COOKIE)
    return {"ok": True}


# ---------------------------------------------------------------- 챗봇 API
@app.get("/api/me")
def me(uid: str = Depends(current_user)):
    user = store.get_user(uid)
    state = store.load_state(uid)
    assets = [{"asset_id": aid, **{k: v for k, v in a.items() if k != "owner_id"}} for aid, a in store.user_assets(uid).items()]
    return {
        "user": {"id": uid, "name": user["name"], "team": user["team"]},
        "suggestions": user.get("suggestions", []),
        "assets": assets,
        "conversation_id": state["conversation_id"],
        "confirmed": state["confirmed"],
        "turns": state["turns"],
    }


@app.post("/api/chat")
def chat(body: ChatBody, uid: str = Depends(current_user)):
    result = agent.chat(uid, body.message.strip())
    if result["error"]:
        raise HTTPException(status_code=502, detail={"message": "답변을 만드는 중 오류가 났습니다.", "request_id": result["request_id"], "error": result["error"]})
    return result


@app.post("/api/reset")
def reset(uid: str = Depends(current_user)):
    with store.user_lock(uid):
        state = store.archive_and_reset(uid)
    return {"conversation_id": state["conversation_id"], "confirmed": state["confirmed"]}


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=False)
