"""새 평가셋(eval_set.json, 40문항)으로 베이스라인 RAG를 평가한다.

- RAG: 이 폴더의 chunks.jsonl + chroma_db(policy_eval100)로 검색 대상을 바꾼 뒤, 기존 answer 모듈을 그대로 쓴다
  (retrieve: BM25 + Vector Top-20 → RRF → 리랭커 Top-5 → threshold, 답변: claude-haiku-5-5 구조화 출력)
- 검색: Recall@5 · MRR (청크가 걸친 쪽 page~page_end가 정답 쪽에 들어가면 맞음)
- 답변: 근거 충실도 0·1·2, 정답 일치 0·1·2 (judge.py), 보류 여부 (40문항 모두 답이 있는 질문 → 보류 = 놓침)
→ runs/<tag>.json
실행: venv\\Scripts\\python.exe rag\\backend\\eval2\\eval_run.py <tag> [answer 모듈, 기본 answer]
"""
import importlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import search  # noqa: E402

search.set_corpus(HERE / "chunks.jsonl", HERE / "chroma_db", "policy_eval100")
A = importlib.import_module(sys.argv[2] if len(sys.argv) > 2 else "answer")
import judge  # noqa: E402

K = 5


def main(tag):
    es = json.loads((HERE / "eval_set.json").read_text(encoding="utf-8"))
    spans = {json.loads(l)["chunk_id"]: json.loads(l)["page_end"] for l in (HERE / "chunks.jsonl").open(encoding="utf-8")}
    pages = lambda c: list(range(c["page"], spans.get(c["chunk_id"], c["page"]) + 1))
    results = []
    for q in es:
        r = A.answer(q["question"], k=K, debug=True)
        gold = set(q["gold_pages"])
        ranked = r["meta"]["ranked"]
        hits = [bool(set(pages(c)) & gold) for c in ranked]
        first = next((i + 1 for i, h in enumerate(hits) if h), None)
        held = r["answer"] == A.HOLD and not r["citations"]
        item = {"id": q["id"], "question": q["question"], "qtype": q["qtype"], "gold_pages": q["gold_pages"], "gold_answer": q["gold_answer"],
                "answer": r["answer"], "citations": r["citations"], "held": held, "hold_reason": r["meta"]["hold_reason"],
                "ranked": [{k: c[k] for k in ("chunk_id", "page", "clause", "score")} | {"pages": pages(c), "text": c["text"]} for c in ranked],
                "kept": [c["chunk_id"] for c in r["retrieved"]], "latency": r["meta"]["latency"], "cost_usd": r["meta"]["cost_usd"],
                "recall": len({p for c in ranked for p in pages(c)} & gold) / len(gold) if gold else 0.0,
                "hit": any(hits), "rr": 1 / first if first else 0.0, "first_hit": first,
                "gold_in_kept": any(set(pages(c)) & gold for c in r["retrieved"])}
        if not held:
            item["faith"] = judge.faithfulness(q["question"], r["retrieved"], r["answer"])
            item["cost_usd"] += item["faith"]["cost_usd"]
        item["correct"] = judge.correctness(q["question"], q["gold_answer"], r["answer"]) if not held else {"score": 0, "reason": "보류함 (답이 있는 질문)", "cost_usd": 0}
        item["cost_usd"] += item["correct"]["cost_usd"]
        results.append(item)
        print(q["id"], "held" if held else f"faith={item['faith']['score']}", "correct", item["correct"]["score"], "hit", item["hit"], flush=True)
    n = len(results)
    judged = [x for x in results if "faith" in x]
    summary = {
        "n": n, "hit5": sum(x["hit"] for x in results) / n, "recall5": sum(x["recall"] for x in results) / n,
        "mrr": sum(x["rr"] for x in results) / n, "gold_in_kept": sum(x["gold_in_kept"] for x in results),
        "answered": len(judged), "held": n - len(judged),
        "faith_avg": sum(x["faith"]["score"] for x in judged) / len(judged) if judged else None,
        "faith_dist": {s: sum(x["faith"]["score"] == s for x in judged) for s in (0, 1, 2)},
        "correct_avg": sum(x["correct"]["score"] for x in results) / n,
        "correct_dist": {s: sum(x["correct"]["score"] == s for x in results) for s in (0, 1, 2)},
        "cite_ok": sum(x["faith"]["citation_ok"] for x in judged),
        "quote_ok": sum(c["quote_check"] in ("exact", "space") for x in results for c in x["citations"]),
        "quote_n": sum(len(x["citations"]) for x in results),
        "cost_usd": round(sum(x["cost_usd"] for x in results), 5), "latency": round(sum(x["latency"] for x in results) / n, 2),
    }
    cfg = {"module": A.__name__, "threshold": A.THRESHOLD, "rel_margin": getattr(A, "REL_MARGIN", None), "k": K}
    out = HERE / "runs"
    out.mkdir(exist_ok=True)
    (out / f"{tag}.json").write_text(json.dumps({"tag": tag, "time": time.strftime("%Y-%m-%d %H:%M"), "config": cfg, "summary": summary,
                                                 "results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False))


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "base")
