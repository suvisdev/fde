"""r68에서 Top-5 밖인 문항마다 정답 청크가 어느 단계에서 빠졌는지 따라간다.
단계: 하이브리드 순위 → 특약 필터 뒤 순위(20 안이어야 리랭커가 봄) → 리랭커 순위 → 중복 제거 뒤 순위.
실행: venv\\Scripts\\python.exe -X utf8 rag\\mine\\trace_miss.py [run 이름, 기본 r68]"""
import json, sys
from pathlib import Path
import run as R

name = sys.argv[1] if len(sys.argv) > 1 else "r68"
cfg = R.CONFIGS[name]
chunks, eng, base = R.build(cfg)
chain = {}
e = eng
while e is not None:
    chain[type(e).__name__] = e
    e = getattr(e, "eng", None)
out = []
for split, src in (("dev", R.EVAL), ("holdout", R.EVAL), ("stress", R.HERE / "evalset_stress.json")):
    items = {it["id"]: it for it in json.loads(Path(src).read_text(encoding="utf-8")) if it["split"] == split}
    rows = json.loads((R.RUNS / f"{name}{'' if split == 'dev' else '_' + split}.json").read_text(encoding="utf-8"))["rows"]
    for r in rows:
        if r["rank"] or not r["exists"]:
            continue
        it = items[r["id"]]
        q = it["question"]
        gold = {i for i, c in enumerate(chunks) if not c.get("window") and R.is_hit(it, c)}
        pos = lambda lst: next((n + 1 for n, (i, _) in enumerate(lst) if i in gold), None)
        hy = chain["Hybrid"].search(q, 1000)
        rf = chain["RiderFilter"].search(q, 1000)
        rr = chain["Pick"].search(q, 20)
        dd = chain["Dedup"].search(q, 20)
        final = eng.search(q)
        g = sorted(gold)[0]
        # 정답 청크가 중복으로 지워졌다면 무엇과 겹쳤나
        dup_with = None
        if pos(rr) and not pos(dd):
            D = chain["Dedup"]
            for j, _ in dd:
                A, B = D._g(g), D._g(j)
                ov = len(A & B) / max(1, min(len(A), len(B)))
                if ov >= D.a and float(D.v[g] @ D.v[j]) >= D.b:
                    dup_with = {"title": chunks[j]["title"], "page": chunks[j]["page"], "overlap": round(ov, 2),
                                "cov": round(R.coverage(it["evidence"], chunks[j]["text"][:500]), 2)}
                    break
        row = {"id": r["id"], "q": q, "rider_q": sorted(R.riders_in(q, cfg.get("alias", False)) or []), "n_gold": len(gold),
               "gold": f"p{chunks[g]['page']} [{chunks[g]['section']} > {chunks[g]['title']}]",
               "hybrid": pos(hy), "filter": pos(rf), "rerank": pos(rr), "dedup": pos(dd), "dup_with": dup_with,
               "top1": f"p{chunks[final[0][0]]['page']} [{chunks[final[0][0]]['section']} > {chunks[final[0][0]]['title']}]"}
        out.append(row)
        print(json.dumps(row, ensure_ascii=False))
(R.RUNS / f"{name}_trace_miss.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
