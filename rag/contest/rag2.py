"""대회 개선 실험기: 설정(CONFIGS)을 하나 골라 자체 평가셋으로 채점하고, 원하면 대회 제출 파일을 만든다.

파이프라인: 청킹(corpus.py) → 임베딩(numpy 코사인, 정확 검색) [+ BM25 → RRF] [+ 특약 필터] [+ 리랭커] [+ 중복 제거] → Top-5
- 임베딩·리랭커 점수는 cache/에 저장해 다음 실험에서 다시 쓴다.
- 채점: corpus.score_ranked (근거 2-gram 70%, 특약 지정 질문은 그 특약 구간만 정답)

실행:
  venv\\Scripts\\python.exe -X utf8 rag\\contest\\rag2.py <설정이름> [--split dev|holdout|all] [--submit]
  설정 목록: rag2.py --list
결과: runs/<설정>_<split>.json (문항별), runs/log.jsonl (요약 한 줄), --submit이면 submissions/<설정>.json
"""
import hashlib
import json
import re
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
import corpus as C  # noqa: E402

CACHE = HERE / "cache"
RUNS = HERE / "runs"
SUBS = HERE / "submissions"
for d in (CACHE, RUNS, SUBS):
    d.mkdir(exist_ok=True)

EMBED = {
    "e5-small": ("intfloat/multilingual-e5-small", "query: ", "passage: "),
    "bge-m3": ("BAAI/bge-m3", "", ""),
}
RERANKER = {"bge-rr": "BAAI/bge-reranker-v2-m3", "mmarco": "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"}

BASE = dict(chunk="recursive", size=500, overlap=100, clean=False, by_section=False, prefix=False,
            embed="e5-small", mode="vector", cand=20, rider_filter=False, rerank=None, rr_cand=30, dedup=False, rewrite=False)
# 한 번에 하나씩 바꾼다: 각 설정은 바로 앞 설정에서 한 가지만 다르다.
CONFIGS = {
    "r00_baseline": {},
    "r01_clean": dict(clean=True),
    "r02_section": dict(clean=True, by_section=True),
    "r03_clause": dict(chunk="clause"),
    "r04_prefix": dict(chunk="clause", prefix=True),
    "r05_hybrid": dict(chunk="clause", prefix=True, mode="hybrid"),
    "r06_rider": dict(chunk="clause", prefix=True, mode="hybrid", rider_filter=True),
    "r07_bge_m3": dict(chunk="clause", prefix=True, mode="hybrid", rider_filter=True, embed="bge-m3"),
    "r08_rerank": dict(chunk="clause", prefix=True, mode="hybrid", rider_filter=True, embed="bge-m3", rerank="bge-rr"),
    "r09_dedup": dict(chunk="clause", prefix=True, mode="hybrid", rider_filter=True, embed="bge-m3", rerank="bge-rr", dedup=True),
}
BEST_NO_RR = dict(chunk="clause", prefix=True, mode="hybrid", rider_filter=True, embed="bge-m3")
CONFIGS["r10_hyde"] = dict(BEST_NO_RR, rewrite=True)
CONFIGS["r11_hyde_rerank"] = dict(BEST_NO_RR, rewrite=True, rerank="bge-rr")

# ---------- 질의 재작성 (HyDE: 질문 → 약관 문체 가상 조항, claude-haiku-5-5) ----------
REWRITE_SYSTEM = """당신은 치아보험 약관 검색을 돕습니다. 상담 질문을 받으면, 그 답이 적혀 있을 법한 약관 조항 문장을 약관 문체로 2~3문장 써 줍니다.
- 일상어는 약관 용어로 바꿉니다 (예: 신경치료→치수치료, 틀니→가철성 의치, 보험 취소→청약의 철회, 연체→납입최고, 되살리기→부활(효력회복)).
- 질문에 특약 이름이 있으면 그대로 씁니다. 숫자는 모르면 지어내지 말고 비워 둡니다.
- 조항 문장만 출력합니다."""
_rw_f = CACHE / "rewrite.json"


def rewrite_all(qs):
    import sys as _s
    _s.path.insert(0, str(HERE.parents[1]))
    from concurrent.futures import ThreadPoolExecutor
    import claude_headless as CH
    cache = json.loads(_rw_f.read_text(encoding="utf-8")) if _rw_f.exists() else {}
    need = [q for q in dict.fromkeys(qs) if q not in cache]
    if need:
        def one(q):
            r = CH.call(REWRITE_SYSTEM, q, effort="low")
            return q, r.text.strip(), r.cost_usd
        with ThreadPoolExecutor(8) as ex:
            res = list(ex.map(one, need))
        for q, t, _ in res:
            cache[q] = t
        print(f"  재작성 {len(need)}개 ${sum(c for *_, c in res):.4f}", flush=True)
        _rw_f.write_text(json.dumps(cache, ensure_ascii=False, indent=0), encoding="utf-8")
    return [cache[q] for q in qs]


def cfg_of(name):
    c = dict(BASE)
    c.update(CONFIGS[name])
    return c


def _h(*parts):
    return hashlib.md5(json.dumps(parts, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


# ---------- 색인 ----------
def build_chunks(cfg):
    P = C.load_pages()
    if cfg["chunk"] == "clause":
        rows = C.chunk_clause(P, cfg["size"], cfg["overlap"])
    else:
        rows = C.chunk_recursive(P, cfg["size"], cfg["overlap"], clean=cfg["clean"], by_section=cfg["by_section"])
    for i, r in enumerate(rows):
        r["chunk_id"] = f"c{i + 1:05d}"
        r["index_text"] = (f"[{r['section']}] {r['clause']}\n" if cfg["prefix"] else "") + r["text"]
    return rows


_models = {}


def model(name):
    if name not in _models:
        from sentence_transformers import SentenceTransformer
        m = SentenceTransformer(EMBED[name][0], device="cpu")
        m.max_seq_length = 512
        _models[name] = m
    return _models[name]


def embed_passages(cfg, rows):
    key = _h(cfg["embed"], [r["index_text"] for r in rows])
    f = CACHE / f"emb_{cfg['embed']}_{key}.npy"
    if f.exists():
        return np.load(f)
    _, _, pp = EMBED[cfg["embed"]]
    t = time.perf_counter()
    e = model(cfg["embed"]).encode([pp + r["index_text"] for r in rows], normalize_embeddings=True, batch_size=16, show_progress_bar=False)
    np.save(f, e)
    print(f"  임베딩 {len(rows)}개 {time.perf_counter() - t:.0f}초", flush=True)
    return e


def embed_queries(cfg, qs):
    key = _h(cfg["embed"], qs)
    f = CACHE / f"q_{cfg['embed']}_{key}.npy"
    if f.exists():
        return np.load(f)
    _, qp, _ = EMBED[cfg["embed"]]
    e = model(cfg["embed"]).encode([qp + q for q in qs], normalize_embeddings=True, batch_size=32, show_progress_bar=False)
    np.save(f, e)
    return e


_kiwi = None
KEEP = ("NN", "VV", "VA", "SL", "SN", "XR", "MM")


def tokenize(s):
    global _kiwi
    if _kiwi is None:
        from kiwipiepy import Kiwi
        _kiwi = Kiwi()
    return [t.form for t in _kiwi.tokenize(s) if t.tag.startswith(KEEP)]


class Index:
    def __init__(self, cfg):
        self.cfg = cfg
        self.rows = build_chunks(cfg)
        self.emb = embed_passages(cfg, self.rows)
        self.bm25 = None
        if cfg["mode"] == "hybrid":
            from rank_bm25 import BM25Okapi
            self.bm25 = BM25Okapi([tokenize(r["index_text"]) for r in self.rows])
        self.rr = None
        self.rr_cache_f = CACHE / f"rr_{cfg['rerank']}.json"
        self.rr_cache = json.loads(self.rr_cache_f.read_text(encoding="utf-8")) if cfg["rerank"] and self.rr_cache_f.exists() else {}

    def search(self, questions):
        cfg, rows = self.cfg, self.rows
        qe = embed_queries(cfg, questions)
        sims = qe @ self.emb.T
        rw = rewrite_all(questions) if cfg["rewrite"] else None
        sims2 = embed_queries(cfg, rw) @ self.emb.T if rw else None
        out = []
        allowed_all = np.ones(len(rows), dtype=bool)
        sec = np.array([r["section"] for r in rows])
        for qi, q in enumerate(questions):
            allowed = allowed_all
            rider = C.detect_rider(q) if cfg["rider_filter"] else None
            if rider:
                allowed = sec == rider
            vs = np.where(allowed, sims[qi], -9)
            v_rank = np.argsort(-vs)[:cfg["cand"]]
            if self.bm25 is not None:
                bs = np.where(allowed, self.bm25.get_scores(tokenize(q)), -9)
                b_rank = np.argsort(-bs)[:cfg["cand"]]
                lists = [v_rank, b_rank]
                if rw:
                    lists.append(np.argsort(-np.where(allowed, sims2[qi], -9))[:cfg["cand"]])
                    lists.append(np.argsort(-np.where(allowed, self.bm25.get_scores(tokenize(rw[qi])), -9))[:cfg["cand"]])
                rrf = {}
                for lst in lists:
                    for r_, i in enumerate(lst):
                        rrf[int(i)] = rrf.get(int(i), 0) + 1 / (60 + r_ + 1)
                cand = sorted(rrf, key=lambda i: -rrf[i])
                score = {i: rrf[i] for i in cand}
            else:
                cand = [int(i) for i in v_rank]
                score = {i: float(vs[i]) for i in cand}
            if cfg["rerank"]:
                cand = cand[:cfg["rr_cand"]]
                score = self.rerank(q, cand)
                if qi % 20 == 19:
                    self.save_rr()   # 몇 시간짜리 실행이 중간에 죽어도 점수를 잃지 않게
                cand = sorted(cand, key=lambda i: -score[i])
            if cfg["dedup"]:
                cand = self.dedup(cand)
            top = cand[:5]
            out.append([{**{k: rows[i][k] for k in ("chunk_id", "text", "page", "page_end", "section", "clause")},
                         "score": round(float(score[i]), 4)} for i in top] + ([{"rider_detected": rider}] if rider else []))
        self.save_rr()
        return out

    def save_rr(self):
        """리랭크 점수 캐시 저장. 다른 프로세스가 같이 쓰고 있을 수 있어 파일에 있는 것과 합쳐서 쓴다."""
        if not self.cfg["rerank"]:
            return
        if self.rr_cache_f.exists():
            self.rr_cache = json.loads(self.rr_cache_f.read_text(encoding="utf-8")) | self.rr_cache
        tmp = self.rr_cache_f.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.rr_cache, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.rr_cache_f)

    def rerank(self, q, cand):
        need = [i for i in cand if _h(q, self.rows[i]["index_text"]) not in self.rr_cache]
        if need:
            if self.rr is None:
                from sentence_transformers import CrossEncoder
                self.rr = CrossEncoder(RERANKER[self.cfg["rerank"]], device="cpu", max_length=512)
            sc = self.rr.predict([(q, self.rows[i]["index_text"]) for i in need], batch_size=8, show_progress_bar=False)
            for i, s in zip(need, sc):
                self.rr_cache[_h(q, self.rows[i]["index_text"])] = float(s)
        return {i: self.rr_cache[_h(q, self.rows[i]["index_text"])] for i in cand}

    def dedup(self, cand, thr=0.8):
        kept, grams = [], []
        for i in cand:
            g = set(C.bigrams(self.rows[i]["text"]))
            if any(len(g & k) / max(1, len(g | k)) > thr for k in grams):
                continue
            kept.append(i)
            grams.append(g)
            if len(kept) == 5:
                break
        return kept


# ---------- 채점·제출 ----------
def evaluate(name, split):
    cfg = cfg_of(name)
    items = [x for x in json.loads((HERE / "evalset.json").read_text(encoding="utf-8")) if split == "all" or x["split"] == split]
    t = time.perf_counter()
    idx = Index(cfg)
    t_idx = time.perf_counter() - t
    t = time.perf_counter()
    res = idx.search([x["question"] for x in items])
    t_q = (time.perf_counter() - t) / len(items)
    per = []
    for x, top in zip(items, res):
        ranked = [r for r in top if "text" in r]
        rr, h1, h5, rank = C.score_ranked(x, ranked)
        best = max((C.coverage(x["evidence"], r["text"]) for r in ranked), default=0)
        per.append({"id": x["id"], "qtype": x["qtype"], "rr": rr, "hit1": h1, "hit5": h5, "rank": rank,
                    "best_cov": round(best, 3), "top": ranked})
    n = len(per)
    m = lambda key, rows: round(sum(p[key] for p in rows) / max(1, len(rows)), 4)
    by_type = {}
    for p in per:
        by_type.setdefault(p["qtype"], []).append(p)
    summary = {"run": name, "split": split, "n": n, "MRR@5": m("rr", per), "Hit@1": m("hit1", per), "Hit@5": m("hit5", per),
               "by_type": {k: {"n": len(v), "MRR@5": m("rr", v)} for k, v in sorted(by_type.items())},
               "chunks": len(idx.rows), "avg_chars": round(sum(len(r["text"]) for r in idx.rows) / len(idx.rows)),
               "short_chunks": sum(len(r["text"]) < 150 for r in idx.rows),
               "sec_per_query": round(t_q, 3), "index_sec": round(t_idx, 1), "config": cfg,
               "time": time.strftime("%Y-%m-%d %H:%M")}
    (RUNS / f"{name}_{split}.json").write_text(json.dumps({"summary": summary, "items": per}, ensure_ascii=False, indent=1), encoding="utf-8")
    with (RUNS / "log.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps(summary, ensure_ascii=False) + "\n")
    print(json.dumps({k: summary[k] for k in ("run", "split", "n", "MRR@5", "Hit@1", "Hit@5", "chunks", "short_chunks", "sec_per_query")}, ensure_ascii=False))
    print("  유형별", {k: v["MRR@5"] for k, v in summary["by_type"].items()})
    return idx


def submit(name, idx=None):
    sys.path.insert(0, str(HERE))
    from baseline import validate
    idx = idx or Index(cfg_of(name))
    tpl = json.loads((HERE / "submission_template.json").read_text(encoding="utf-8"))["results"]
    res = idx.search([x["question"] for x in tpl])
    out = {"results": [{"id": x["id"], "question": x["question"], "contexts": [r["text"][:500] for r in top if "text" in r]}
                       for x, top in zip(tpl, res)]}
    f = SUBS / f"{name}.json"
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    check = [{"id": x["id"], "question": x["question"], "top": [{k: r[k] for k in ("page", "page_end", "section", "clause", "score", "text")} for r in top if "text" in r],
              "rider": next((r["rider_detected"] for r in top if "rider_detected" in r), None)} for x, top in zip(tpl, res)]
    (SUBS / f"{name}_check.json").write_text(json.dumps(check, ensure_ascii=False), encoding="utf-8")
    v = validate(f)
    print("제출 파일", f.name, f"{f.stat().st_size / 1e6:.2f}MB", "형식 검사:", "통과" if v["ok"] else v["errors"])


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a or a[0] == "--list":
        for k, v in CONFIGS.items():
            print(k, v)
        sys.exit()
    split = a[a.index("--split") + 1] if "--split" in a else "dev"
    idx = evaluate(a[0], split)
    if "--submit" in a:
        submit(a[0], idx)
