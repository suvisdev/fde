"""입구 어댑터 → FastAPI.

- GET  /            → static/chat.html
- POST /api/chat    {session_id?, message} → {session_id, answer, found, used, evidence, search_question, steps, times}
  (MVP 때와 같은 모양이라 화면·평가 코드(mvp/eval_mvp.py)를 고치지 않아도 된다)
- POST /api/chat/stream  같은 입력 → 한 줄에 JSON 하나씩 (NDJSON): {"t":"status","text"} · {"t":"delta","text"} (답 글자) · {"t":"done","result":{...}}
"""
import json
import queue
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel

from app.core.chat import ChatService
from app.core.domain import TurnResult


class Msg(BaseModel):
    session_id: str | None = None
    message: str


def to_json(r: TurnResult) -> dict:
    return {"session_id": r.session_id, "answer": r.answer, "found": r.found, "used": r.used,
            "search_question": r.search_question, "steps": r.steps, "times": {k: round(v, 2) for k, v in r.times.items()},
            "evidence": [{"n": n, "section": c.section, "title": c.title, "page": c.page, "text": c.text}
                         for n, c in enumerate(r.evidence, 1)]}


def create_app(service: ChatService, page: Path) -> FastAPI:
    app = FastAPI(title="약관 챗봇")
    lock = threading.Lock()     # GPU 모델은 한 번에 한 질문만

    @app.get("/")
    def home():
        return FileResponse(page)

    @app.post("/api/chat")
    def chat(body: Msg):
        q = body.message.strip()[:1000]
        if not q:
            raise HTTPException(400, "질문이 비었습니다.")
        with lock:
            return to_json(service.turn(body.session_id, q))

    @app.post("/api/chat/stream")
    def chat_stream(body: Msg):
        q = body.message.strip()[:1000]
        if not q:
            raise HTTPException(400, "질문이 비었습니다.")
        box = queue.Queue()

        def work():
            with lock:
                try:
                    r = service.turn(body.session_id, q, on_event=lambda kind, text: box.put({"t": kind, "text": text}))
                    box.put({"t": "done", "result": to_json(r)})
                except Exception as e:  # 화면에 오류를 알리고 끝냄
                    box.put({"t": "error", "text": str(e)[:300]})

        threading.Thread(target=work, daemon=True).start()

        def lines():
            while True:
                m = box.get()
                yield json.dumps(m, ensure_ascii=False) + "\n"
                if m["t"] in ("done", "error"):
                    return

        return StreamingResponse(lines(), media_type="application/x-ndjson")

    return app
