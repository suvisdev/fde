"""요약서 좁은 규칙(summ_gap) 훑어보기 — b3 위에서 차이 허용폭을 바꿔 가며 세 시험지를 잰다. 기록(log.jsonl)에는 안 남긴다.
실행: venv\\Scripts\\python.exe -X utf8 rag\\best\\sweep_summ.py
"""
import json
import best as B

r = B.Best(dict(B.CONFIGS["b3"]))
items = {sp: B.load_items(sp) for sp in ["dev", "holdout", "stress"]}
base = {}
out = []
for gap in [None, 0.01, 0.03, 0.05, 0.1, 0.2, 0.4, 1.0]:
    r.cfg["summ_gap"] = gap
    line, moved = f"gap {gap}", []
    for sp, its in items.items():
        ranks = {}
        for it in its:
            top = r.search(it["question"])
            ranks[it["id"]] = next((n + 1 for n, c in enumerate(top) if B.is_hit(it, c)), None)
        n = len(its)
        mrr = sum(1 / x for x in ranks.values() if x) / n
        h1 = sum(x == 1 for x in ranks.values()) / n
        line += f" | {sp} {mrr:.3f} H1 {h1:.3f}"
        if gap is None:
            base[sp] = ranks
        else:
            moved += [f"{k}:{base[sp][k]}→{v}" for k, v in ranks.items() if v != base[sp][k]]
    print(line, "| 바뀐 문항", " ".join(moved), flush=True)
