"""보충: 표가 있는 쪽(마크다운 '|' 줄 3개 이상)에서만 창을 뽑아 '분류표' 유형 30문항을 더 만든다.
make_evalset.py의 출제 지시문·검사를 그대로 쓴다. 앞 20개는 dev, 뒤 10개는 holdout으로 evalset.json에 덧붙인다.
실행: venv\\Scripts\\python.exe -X utf8 rag\\contest\\make_evalset_tables.py
"""
import json, random
from concurrent.futures import ThreadPoolExecutor
import corpus as C
import make_evalset as M

rng = random.Random(M.SEED + 1)
pages = C.load_pages()
cand = []
for p, t in pages.items():
    ct = C.clean_page(t)
    if p not in C.TOC_PAGES and sum(l.startswith("|") for l in ct.split("\n")) >= 3:
        cand.append((p, ct))
jobs = []
for i in range(45):
    p, ct = rng.choice(cand)
    lines = [k for k, l in enumerate(ct.split("\n")) if l.startswith("|")]
    s = sum(len(l) + 1 for l in ct.split("\n")[:max(0, rng.choice(lines) - 3)])
    jobs.append((i, p, ct[s:s + M.WIN], "분류표"))
with ThreadPoolExecutor(8) as ex:
    res = list(ex.map(M.gen, jobs))
rows = [r for r, _ in res if r][:30]
ev = json.loads((M.HERE / "evalset.json").read_text(encoding="utf-8"))
ev = [x for x in ev if not x["id"].startswith("t")]
for k, r in enumerate(rows, start=1):
    r["id"], r["split"] = f"t{k:03d}", ("dev" if k <= 20 else "holdout")
(M.HERE / "evalset.json").write_text(json.dumps(ev + rows, ensure_ascii=False, indent=1), encoding="utf-8")
print(len(rows), "문항 추가, 비용 $%.4f" % sum(c for _, c in res), sorted({r["page"] for r in rows}))
