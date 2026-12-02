"""eval2 결과를 아티팩트용 data.json으로 모은다 (페이지는 ../../frontend/eval2/index.html).
실행: venv\\Scripts\\python.exe rag\\backend\\eval2\\report.py
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE.parent.parent / "frontend" / "eval2"


def main():
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted((HERE / "runs").glob("*.json"), key=lambda p: p.stat().st_mtime)]
    es_full = {e["id"]: e for e in json.loads((HERE / "eval_set.json").read_text(encoding="utf-8"))}
    ns = lambda t: re.sub(r"\s+", "", t)
    for r in runs:
        for x in r["results"]:  # 근거 문장 단위 적중: 근거 문장 앞 20자가 Top-5 청크 본문에 있나 (쪽 단위 적중보다 엄격)
            ev = ns(es_full[x["id"]]["evidence"])[:20]
            x["ev_rank"] = next((i + 1 for i, c in enumerate(x["ranked"]) if ev in ns(c["text"])), None)
            x["ev_kept"] = any(ev in ns(c["text"]) for c in x["ranked"] if c["chunk_id"] in x["kept"])
            x["hold_kind"] = None if not x["held"] else ("threshold" if "LLM 호출 안 함" in (x["hold_reason"] or "") else "model")
    for r in runs:  # 페이지 크기를 줄이려고 청크 본문은 앞 260자만
        for x in r["results"]:
            for c in x["ranked"]:
                c["text"] = c["text"][:260]
    es = json.loads((HERE / "eval_set.json").read_text(encoding="utf-8"))
    for q in es:
        q["source_text"] = q["source_text"][:1500]
    data = {"pages": json.loads((HERE / "pages.json").read_text(encoding="utf-8")),
            "stats": json.loads((HERE / "corpus_stats.json").read_text(encoding="utf-8")),
            "eval_set": es, "runs": runs}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print("저장:", OUT / "data.json", round((OUT / "data.json").stat().st_size / 1024), "KB")


if __name__ == "__main__":
    main()
