"""상담사용 약관 챗봇 웹 서버 (FastAPI, 포트 8020).

- GET  /                → frontend/chat.html
- POST /api/session     {customer_id?} → {session_id}
- POST /api/chat        {session_id, message} → 한 턴 결과 (답변·인용·근거 원문·상태·되묻기·비용·지연)
- GET  /api/customers   가상 고객 목록
실행: venv\\Scripts\\python.exe rag\\chatbot\\backend\\server.py   → http://localhost:8020
"""
import json
import sys
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import chat  # noqa: E402

app = FastAPI(title="약관 상담 챗봇")
SESSIONS = {}
FRONT = HERE.parent / "frontend"


class NewSession(BaseModel):
    customer_id: str | None = None


class Msg(BaseModel):
    session_id: str
    message: str


@app.get("/")
def home():
    return FileResponse(FRONT / "chat.html")


@app.get("/api/customers")
def customers():
    db = json.loads((HERE / "data" / "contracts.json").read_text(encoding="utf-8"))
    return [{"id": k, **v} for k, v in db.items() if not k.startswith("_")]


@app.post("/api/session")
def session(body: NewSession):
    sid = uuid.uuid4().hex[:12]
    SESSIONS[sid] = chat.new_session(body.customer_id)
    return {"session_id": sid}


@app.post("/api/chat")
def chat_turn(body: Msg):
    s = SESSIONS.get(body.session_id)
    if s is None:
        raise HTTPException(404, "세션이 없습니다. 새 상담을 시작하세요.")
    if not body.message.strip():
        raise HTTPException(400, "질문이 비었습니다.")
    out = chat.turn(s, body.message.strip()[:1000])
    return out | {"state": {"topic": s["topic"], "facts": s["facts"], "turns": len(s["turns"])}}


if __name__ == "__main__":
    import uvicorn
    chat.T.index()   # 첫 질문이 느리지 않게 색인·모델을 미리 올린다
    uvicorn.run(app, host="127.0.0.1", port=8020)
