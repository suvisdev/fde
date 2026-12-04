"""MVP 챗봇 42턴 평가. 채점 지시문은 이전 챗봇과 같은 j2.

시험지: 기본은 고친 시험지 scenarios_v2.json (12-03, make_scenarios_v2.py — 11턴 고침). 원본으로 재려면 --v1.
  v1 점수(이전 챗봇 v4, MVP m1)와 v2 점수는 직접 비교하지 않는다. 요약의 scenarios·judge 칸으로 구분한다.
채점기에 주는 근거: v2부터 근거마다 [구간 > 조항 제목]을 앞에 붙인다 (m1에서 '제4조는 근거에 없는 표기'로 깎이던 것). --v1이면 본문만.

켜져 있는 MVP 서버(:8021)에 대화를 그대로 보낸다 (실제로 쓰는 것과 같은 길, GPU 모델을 또 올리지 않음).
이전 평가와 다른 점 — MVP에는 고객 계약 조회·되묻기 상태가 없다:
- status_ok: expect=answer → found / out_of_scope·clarify → found가 아님 (찾지 못했다고 답함)
- 근거 적중 세 가지: hit_used(답에 쓴 근거, 이전 retrieval_hit와 가장 가까움) · hit_top5(찾은 5장) · hit_top1(1위)
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\mvp\\eval_mvp.py <태그> [--v1]   → mvp/runs/<태그>.json, mvp/runs/log.jsonl
"""
import json
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "rag" / "mine"))
from claude_headless import call  # noqa: E402
from pipeline import coverage  # noqa: E402

DATA = HERE.parent / "backend" / "data"
RUNS = HERE / "runs"
URL = "http://127.0.0.1:8021/api/chat"
V1 = "--v1" in sys.argv
SCENARIOS = "scenarios.json" if V1 else "scenarios_v2.json"

# 이전 평가(backend/eval_chat.py, j2)와 같은 채점 지시문
JUDGE_SYSTEM = """보험 약관 챗봇의 한 턴을 채점한다. 기준대로 정수만 매긴다.
correct (모범답안 대비 결론): 2 = 핵심 결론·숫자가 맞음 / 1 = 일부만 맞거나 중요한 조건 누락 / 0 = 틀림 또는 답하지 않음(보류)
faithful (근거 충실도): 2 = 답변의 사실이 모두 근거 원문 또는 고객 계약 정보에 있음 / 1 = 둘 다에 없는 내용이 일부 섞임(예: 계약 정보가 없는데 가입 특약을 단정) / 0 = 근거와 어긋나거나 근거 없이 단정. 답하지 않은 턴은 2.
rewrite_ok (2턴 이후만): 1 = 독립 질문이 앞선 대화에서 생략된 대상·조건을 맞게 채움 / 0 = 빠뜨리거나 잘못 채움. 1턴이면 1."""
JUDGE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["correct", "faithful", "rewrite_ok", "note"],
                "properties": {"correct": {"type": "integer", "enum": [0, 1, 2]}, "faithful": {"type": "integer", "enum": [0, 1, 2]},
                               "rewrite_ok": {"type": "integer", "enum": [0, 1]}, "note": {"type": "string"}}}
CONTRACTS = json.loads((DATA / "contracts.json").read_text(encoding="utf-8"))


def post(body):
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=300))


def talk(sc):
    """시나리오 하나를 서버에 턴 순서대로 보낸다."""
    sid, outs = None, []
    for t in sc["turns"]:
        o = post({"session_id": sid, "message": t["question"]})
        sid = o["session_id"]
        outs.append(o)
    return outs


def judge(sc, k, t, o, history):
    cid = sc.get("customer_id")
    ev = "\n---\n".join(e["text"] if V1 else f"[{e['section']} > {e['title']}]\n{e['text']}" for e in o["evidence"]) or "(없음)"
    user = (f"# 고객 계약 정보\n{json.dumps(CONTRACTS[cid], ensure_ascii=False) if cid else '(고객 정보 없음)'}\n\n# 앞선 대화\n{history or '(없음)'}\n\n"
            f"# 이번 질문\n{t['question']}\n# 독립 질문(재작성)\n{o['search_question']}\n\n"
            f"# 모범답안\n{t.get('answer', '(약관 밖 질문 또는 되묻기가 기대됨)')}\n\n"
            f"# 챗봇 답변 (상태 {'answered' if o['found'] else 'insufficient'})\n{o['answer']}\n되묻기: -\n\n# 근거 원문\n{ev}")
    r = call(JUDGE_SYSTEM, user, schema=JUDGE_SCHEMA, effort="low")
    return r.structured or {"correct": 0, "faithful": 0, "rewrite_ok": 0, "note": f"채점 실패 {r.error}"}


def score(sc, outs):
    rows, history = [], ""
    for k, (t, o) in enumerate(zip(sc["turns"], outs), start=1):
        exp = t["expect"]
        gold = t.get("evidence") if exp == "answer" else None
        hit = lambda evs: any(coverage(gold, e["text"]) >= 0.7 for e in evs) if gold else None
        j = judge(sc, k, t, o, history) if exp == "answer" or k > 1 else {"correct": None, "faithful": None, "rewrite_ok": None, "note": ""}
        if exp != "answer":
            j["correct"] = None
        rows.append({"scenario": sc["id"], "turn": k, "customer": bool(sc.get("customer_id")), "question": t["question"], "expect": exp, "found": o["found"],
                     "status_ok": o["found"] if exp == "answer" else not o["found"],
                     "hit_used": hit([e for e in o["evidence"] if e["n"] in o["used"]]), "hit_top5": hit(o["evidence"]), "hit_top1": hit(o["evidence"][:1]),
                     **{f"j_{a}": j[a] for a in ("correct", "faithful", "rewrite_ok", "note")},
                     "search_question": o["search_question"], "answer": o["answer"], "used": o["used"], "reference": t.get("answer"), "gold_evidence": gold,
                     "steps": o["steps"], "times": o["times"], "latency": round(sum(o["times"].values()), 2),
                     "evidence": [{"n": e["n"], "section": e["section"], "title": e["title"], "page": e["page"], "text": e["text"]} for e in o["evidence"]]})
        history += f"상담사: {t['question']}\n챗봇: {o['answer'][:300]}\n"
    return rows


def avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 3) if xs else None


def main():
    tag = sys.argv[1]
    scs = json.loads((DATA / SCENARIOS).read_text(encoding="utf-8"))
    t0 = time.time()
    outs = [talk(sc) for sc in scs]                       # 서버는 한 번에 한 질문만 받으므로 순서대로
    wall = round(time.time() - t0)
    with ThreadPoolExecutor(6) as ex:                     # 채점은 나란히
        rows = [r for rs in ex.map(lambda p: score(*p), zip(scs, outs)) for r in rs]
    lat = sorted(r["latency"] for r in rows)
    summ = {"tag": tag, "scenarios": "v1" if V1 else "v2", "judge": "j2" if V1 else "j2+제목", "turns": len(rows), "status_ok": avg([int(r["status_ok"]) for r in rows]),
            **{k: avg([int(r[k]) if r[k] is not None else None for r in rows]) for k in ("hit_used", "hit_top5", "hit_top1")},
            "correct": avg([r["j_correct"] for r in rows]), "faithful": avg([r["j_faithful"] for r in rows]),
            "rewrite_ok": avg([r["j_rewrite_ok"] for r in rows if r["turn"] > 1]),
            "answered_rate": avg([int(r["found"]) for r in rows if r["expect"] == "answer"]),
            "correct_no_customer": avg([r["j_correct"] for r in rows if not r["customer"]]),
            "correct_customer": avg([r["j_correct"] for r in rows if r["customer"]]),
            "p50_latency": lat[len(lat) // 2], "p95_latency": lat[int(len(lat) * 0.95) - 1],
            "latency_turn1": avg([r["latency"] for r in rows if r["turn"] == 1]), "latency_followup": avg([r["latency"] for r in rows if r["turn"] > 1]),
            "wall_sec": wall, "time": time.strftime("%Y-%m-%d %H:%M")}
    RUNS.mkdir(exist_ok=True)
    (RUNS / f"{tag}.json").write_text(json.dumps({"summary": summ, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    with (RUNS / "log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(summ, ensure_ascii=False) + "\n")
    print(json.dumps(summ, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
