"""챗봇 1단계: 질문을 넣으면 약관에서 근거 조항 5개를 찾아 보여 준다 (LLM 없음, 검색만).

검색 엔진 = 직접 만든 r68 파이프라인 (rag/mine/pipeline.py, 프리셋 "pick") 그대로.
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\steps\\step1_search.py "질문"
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "mine"))
import pipeline as P  # noqa: E402

q = sys.argv[1] if len(sys.argv) > 1 else "보철 특약이 보험료를 못 내서 해지됐는데 다시 살릴 수 있나요?"
r = P.Retriever("pick")
print(f"\n질문: {q}\n")
for n, c in enumerate(r.search(q), 1):
    body = c["text"].replace("\n", " ")
    print(f"{n}위  [{c['section']}] {c['title']}  (p.{c['page']})")
    print(f"     {body[:160]}…\n")
