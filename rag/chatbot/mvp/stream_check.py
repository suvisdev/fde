"""스트리밍 체감 속도: 켜져 있는 서버(:8021)의 /api/chat/stream에 대화를 보내 '첫 글자까지'와 '끝까지' 시간을 잰다.
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\mvp\\stream_check.py [태그]   → mvp/runs/stream_<태그>.json
"""
import json
import statistics
import sys
import time
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:8021/api/chat/stream"
TALKS = [
    ["보철 특약이 보험료를 못 내서 해지됐는데 다시 살릴 수 있나요?", "그럼 그건 언제까지 신청해야 돼요?"],
    ["가입한 지 반년 됐는데 크라운 씌우면 얼마 나와요?", "충전치료면요?"],
    ["스케일링은 일 년에 몇 번까지 보험금 받을 수 있어요?", "임플란트는 몇 개까지 돼요?"],
    ["보험금 청구할 때 어떤 서류가 필요해요?", "대리인이 청구해도 되나요?"],
]


def ask(sid, q):
    body = json.dumps({"session_id": sid, "message": q}).encode()
    req = urllib.request.Request(URL, data=body, headers={"Content-Type": "application/json"})
    t0, first, res = time.time(), None, None
    with urllib.request.urlopen(req, timeout=300) as r:
        for line in r:
            m = json.loads(line)
            if m["t"] == "delta" and first is None:
                first = time.time() - t0
            elif m["t"] == "done":
                res = m["result"]
            elif m["t"] == "error":
                raise RuntimeError(m["text"])
    return first, time.time() - t0, res


rows = []
for talk in TALKS:
    sid = None
    for k, q in enumerate(talk, 1):
        first, total, res = ask(sid, q)
        sid = res["session_id"]
        rows.append({"turn": k, "question": q, "first_char": round(first or total, 2), "total": round(total, 2), "answer": res["answer"]})
        print(f"{k}턴  첫 글자 {first or total:4.1f}초 · 끝 {total:4.1f}초  {q}", flush=True)
f = [r["first_char"] for r in rows]
t = [r["total"] for r in rows]
summ = {"first_char_median": statistics.median(f), "total_median": statistics.median(t), "n": len(rows)}
print(f"가운데값  첫 글자 {summ['first_char_median']:.1f}초 · 끝 {summ['total_median']:.1f}초  ({len(rows)}턴)")
tag = sys.argv[1] if len(sys.argv) > 1 else "s1"
(Path(__file__).resolve().parent / "runs" / f"stream_{tag}.json").write_text(json.dumps({"summary": summ, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
