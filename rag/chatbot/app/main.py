"""약관 챗봇 서버 (헥사고날: 포트와 어댑터, 포트 8021). 여기서 어댑터를 골라 핵심(ChatService)에 끼운다.

  app/core/       핵심 — 한 턴의 순서와 판단 (뒷질문 바꾸기 · 1위 판정 · 답변). 바깥 라이브러리를 import하지 않는다.
  app/adapters/   바깥 — Claude API, r68 검색(GPU 모델), 세션·기록, FastAPI
  app/main.py     조립 — 어떤 어댑터를 쓸지 정하는 유일한 곳

실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\app\\main.py [--port 8000] [--no-judge]   → http://localhost:8021 (기본)  (준비 약 1분)
"""
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(HERE.parent), str(ROOT), str(ROOT / "rag" / "mine")]   # app 패키지, claude_headless, pipeline

from app.adapters.claude_llm import ClaudeLLM  # noqa: E402
from app.adapters.http_api import create_app  # noqa: E402
from app.adapters.r68_search import R68Search  # noqa: E402
from app.adapters.storage import JsonlTurnLog, MemorySessions  # noqa: E402
from app.core.chat import ChatService  # noqa: E402


def build(port):
    t = time.time()
    search = R68Search()
    search.dedup(search.rank("스케일링은 일 년에 몇 번 받을 수 있나요?").ranked, 5)   # 예열: 첫 질문이 느리지 않게
    service = ChatService(llm=ClaudeLLM(), search=search, sessions=MemorySessions(), log=JsonlTurnLog(HERE / "logs" / "turns.jsonl"),
                          tie_break="--no-judge" not in sys.argv)
    print(f"준비 {time.time() - t:.0f}초 → http://localhost:{port} (1위 판정 {'켬' if service.tie_break else '끔'})", flush=True)
    return create_app(service, HERE / "static" / "chat.html")


if __name__ == "__main__":
    import uvicorn
    port = int(sys.argv[sys.argv.index("--port") + 1]) if "--port" in sys.argv else 8021
    uvicorn.run(build(port), host="127.0.0.1", port=port)
