"""챗봇 멀티턴 평가: data/scenarios.json의 대화를 세션째로 돌리고 턴마다 채점한다.

코드 채점
- status_ok: expect=answer → answered/partial · out_of_scope → out_of_scope · clarify → partial/insufficient이면서 되묻기 있음
- cite_ok: 답한 턴에 통과한 인용이 1개 이상 (모든 답변에 조항·쪽 인용)
- retrieval_hit: 근거로 고른 청크 중 하나가 모범 근거 원문의 2-gram 70% 이상을 담음
LLM 채점 (claude-haiku-5-5, Rubric 0·1·2)
- correct: 모범답안과 결론이 맞나 (2 맞음 / 1 일부 / 0 틀림·답 없음)
- faithful: 답변 내용이 인용·근거 원문으로 뒷받침되나 (2 전부 / 1 일부 근거 밖 / 0 근거와 다름)
- rewrite_ok: 독립 질문이 앞선 대화의 생략된 대상을 제대로 채웠나 (1/0, 2·3턴만)
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\backend\\eval_chat.py <태그> [검색설정]   (채점만 다시: <태그> --rejudge)
→ runs/<태그>.json, runs/log.jsonl
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
if len(sys.argv) > 2 and not sys.argv[2].startswith("--"):
    os.environ["CHAT_RETRIEVER"] = sys.argv[2]
sys.path.insert(0, str(HERE))
import chat  # noqa: E402
CH, C = chat.CH, chat.T.C
RUNS = HERE / "runs"
RUNS.mkdir(exist_ok=True)

JUDGE_SYSTEM = """보험 약관 챗봇의 한 턴을 채점한다. 기준대로 정수만 매긴다.
correct (모범답안 대비 결론): 2 = 핵심 결론·숫자가 맞음 / 1 = 일부만 맞거나 중요한 조건 누락 / 0 = 틀림 또는 답하지 않음(보류)
faithful (근거 충실도): 2 = 답변의 사실이 모두 근거 원문 또는 고객 계약 정보에 있음 / 1 = 둘 다에 없는 내용이 일부 섞임(예: 계약 정보가 없는데 가입 특약을 단정) / 0 = 근거와 어긋나거나 근거 없이 단정. 답하지 않은 턴은 2.
rewrite_ok (2턴 이후만): 1 = 독립 질문이 앞선 대화에서 생략된 대상·조건을 맞게 채움 / 0 = 빠뜨리거나 잘못 채움. 1턴이면 1."""
JUDGE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["correct", "faithful", "rewrite_ok", "note"],
                "properties": {"correct": {"type": "integer", "enum": [0, 1, 2]}, "faithful": {"type": "integer", "enum": [0, 1, 2]},
                               "rewrite_ok": {"type": "integer", "enum": [0, 1]}, "note": {"type": "string"}}}


JUDGE_VERSION = "j2"   # j2: 고객 계약 정보를 채점 입력에 넣음


def contract_of(cid):
    db = json.loads((HERE / "data" / "contracts.json").read_text(encoding="utf-8"))
    return json.dumps(db[cid], ensure_ascii=False) if cid else "(고객 정보 없음)"


def judge(history, t, out, cid=None):
    ev = "\n---\n".join(e["text"] for e in out["evidence"]) or "(없음)"
    user = (f"# 고객 계약 정보\n{contract_of(cid)}\n\n# 앞선 대화\n{history or '(없음)'}\n\n# 이번 질문\n{t['question']}\n# 독립 질문(재작성)\n{out['rewrite']['standalone_query']}\n\n"
            f"# 모범답안\n{t.get('answer', '(약관 밖 질문 또는 되묻기가 기대됨)')}\n\n# 챗봇 답변 (상태 {out['answer_status']})\n{out['answer']}\n"
            f"되묻기: {out.get('clarify_question') or '-'}\n\n# 근거 원문\n{ev}")
    r = CH.call(JUDGE_SYSTEM, user, schema=JUDGE_SCHEMA, effort="low")
    return r.structured or {"correct": 0, "faithful": 0, "rewrite_ok": 0, "note": f"채점 실패 {r.error}"}, r.cost_usd


def run_scenario(sc):
    s = chat.new_session(sc.get("customer_id"))
    rows, history = [], ""
    for k, t in enumerate(sc["turns"], start=1):
        out = chat.turn(s, t["question"])
        exp = t["expect"]
        st = out["answer_status"]
        status_ok = (exp == "answer" and st in ("answered", "partial")) or (exp == "out_of_scope" and st == "out_of_scope") \
            or (exp == "clarify" and st in ("partial", "insufficient") and bool(out.get("clarify_question")))
        answered = st in ("answered", "partial")
        cite_ok = (len(out["citations"]) > 0) if answered else None
        hit = max((C.coverage(t["evidence"], e["text"]) for e in out["evidence"]), default=0) >= 0.7 if t.get("evidence") and exp == "answer" else None
        j, jc = judge(history, t, out, sc.get("customer_id")) if exp == "answer" or k > 1 else ({"correct": None, "faithful": None, "rewrite_ok": None, "note": ""}, 0)
        if exp != "answer":
            j["correct"] = None
        rows.append({"scenario": sc["id"], "turn": k, "question": t["question"], "expect": exp, "status": st, "status_ok": status_ok,
                     "cite_ok": cite_ok, "retrieval_hit": hit, **{f"j_{a}": j[a] for a in ("correct", "faithful", "rewrite_ok", "note")},
                     "standalone": out["rewrite"]["standalone_query"], "intent": out["rewrite"]["intent"], "sufficiency": out["sufficiency"],
                     "answer": out["answer"], "clarify": out.get("clarify_question", ""), "citations": out["citations"],
                     "dropped": len(out.get("dropped_citations", [])), "evidence": [{k2: e[k2] for k2 in ("chunk_id", "section", "clause", "page", "text")} for e in out["evidence"]],
                     "reference": t.get("answer"), "gold_evidence": t.get("evidence"), "tool_calls": out["tool_calls"],
                     "latency": out["latency"], "cost_usd": out["cost_usd"], "judge_cost": jc, "steps": out["steps"]})
        history += f"상담사: {t['question']}\n챗봇: {out['answer'][:300]}\n"
    return rows


def avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 3) if xs else None


def rejudge(tag):
    """저장된 대화는 그대로 두고 채점만 다시 (채점기를 고쳤을 때 버전 간 비교를 맞추려고)."""
    d = json.loads((RUNS / f"{tag}.json").read_text(encoding="utf-8"))
    scs = {s["id"]: s for s in json.loads((HERE / "data" / "scenarios.json").read_text(encoding="utf-8"))}
    def one(sid):
        rows = [r for r in d["rows"] if r["scenario"] == sid]
        history = ""
        for r in rows:
            t = scs[sid]["turns"][r["turn"] - 1]
            if r["expect"] == "answer" or r["turn"] > 1:
                out = {"evidence": r["evidence"], "rewrite": {"standalone_query": r["standalone"]}, "answer_status": r["status"],
                       "answer": r["answer"], "clarify_question": r["clarify"]}
                j, jc = judge(history, t, out, scs[sid].get("customer_id"))
                r.update({f"j_{a}": j[a] for a in ("correct", "faithful", "rewrite_ok", "note")}, judge_cost=jc)
                if r["expect"] != "answer":
                    r["j_correct"] = None
            history += f"상담사: {r['question']}\n챗봇: {r['answer'][:300]}\n"
        return rows
    with ThreadPoolExecutor(6) as ex:
        rows = [r for rs in ex.map(one, list(dict.fromkeys(r["scenario"] for r in d["rows"]))) for r in rs]
    summ = summarize(tag, rows, d["summary"].get("wall_sec", 0), d["summary"].get("prompt_version"), d["summary"].get("retriever"))
    save(tag, summ, rows)


def summarize(tag, rows, wall, pv=None, retr=None):
    lat = sorted(r["latency"] for r in rows)
    usage = {k: sum(st["usage"][k] for r in rows for st in r["steps"].values()) for k in ("input", "cache_read", "output")}
    return {"tag": tag, "prompt_version": pv or chat.PROMPT_VERSION, "retriever": retr or chat.T.RETRIEVER, "judge": JUDGE_VERSION, "turns": len(rows),
            "status_ok": avg([int(r["status_ok"]) for r in rows]), "cite_ok": avg([int(r["cite_ok"]) if r["cite_ok"] is not None else None for r in rows]),
            "retrieval_hit": avg([int(r["retrieval_hit"]) if r["retrieval_hit"] is not None else None for r in rows]),
            "correct": avg([r["j_correct"] for r in rows]), "faithful": avg([r["j_faithful"] for r in rows]),
            "rewrite_ok": avg([r["j_rewrite_ok"] for r in rows if r["turn"] > 1]),
            "answered_rate": avg([int(r["status"] in ("answered", "partial")) for r in rows if r["expect"] == "answer"]),
            "p50_latency": lat[len(lat) // 2], "p95_latency": lat[int(len(lat) * 0.95) - 1],
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 4), "judge_cost_usd": round(sum(r["judge_cost"] for r in rows), 4),
            "cache_read_ratio": round(usage["cache_read"] / max(1, usage["input"] + usage["cache_read"]), 3),
            "wall_sec": wall, "time": time.strftime("%Y-%m-%d %H:%M")}


def save(tag, summ, rows):
    (RUNS / f"{tag}.json").write_text(json.dumps({"summary": summ, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
    with (RUNS / "log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(summ, ensure_ascii=False) + "\n")
    print(json.dumps(summ, ensure_ascii=False))


def main():
    tag = sys.argv[1]
    scs = json.loads((HERE / "data" / "scenarios.json").read_text(encoding="utf-8"))
    chat.T.index()
    t0 = time.time()
    with ThreadPoolExecutor(4) as ex:
        rows = [r for rs in ex.map(run_scenario, scs) for r in rs]
    save(tag, summarize(tag, rows, round(time.time() - t0)), rows)


if __name__ == "__main__":
    if "--rejudge" in sys.argv:
        rejudge(sys.argv[1])
    else:
        main()
