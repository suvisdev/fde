"""Claude 버전 — 대회 점수만 보고 고른 파이프라인 (사용자 r68과 비교용, rag/mine은 건드리지 않는다).

r68과 같은 것: 파싱(docling) · 청킹 · BM25+bge-m3 하이브리드 · 특약 필터
다른 것:
  1. 리랭커: 이 약관으로 학습한 리랭커(ft)를 섞는다 (train_reranker.py가 만든 모델이 있으면).
  2. 제출 문단 500자 채우기: 고른 청크를 원문에서 앞뒤로 넓혀 500자를 꽉 채운다 (꼬리표는 빼고, 줄바꿈·겹친 공백은 한 칸으로).
     원래 청크 글은 그대로 들어 있으므로 맞던 문단이 틀려질 수 없고, 옆 청크에 있던 근거까지 품는다.
  3. 중복 제거: 이미 낸 문단들이 후보 청크의 글자를 대부분 품고 있으면 건너뛴다.

실행 (fde 루트에서)
  venv\\Scripts\\python.exe -X utf8 rag\\best\\best.py eval <설정> [dev|holdout|stress|all]
  venv\\Scripts\\python.exe -X utf8 rag\\best\\best.py submit <설정>
"""
import json
import math
import re
import sys
import time
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "mine"))
import pipeline as P                                    # noqa: E402  사용자 파이프라인의 부품을 그대로 쓴다
from chunk_compare import EVAL, c_recursive_head, coverage, join_pages, load_sections, page_at, strip_marks  # noqa: E402

SIZE = 500
FT = HERE / "models" / "ft"
SUMM = "약관 요약서"
CONFIGS = {
    "b0": dict(desc="r68 그대로 (기준 재현)"),
    "b1": dict(desc="r68 + 500자 채우기(양쪽 고르게)", fill="sym"),
    "b2": dict(desc="r68 + 500자 채우기(양쪽) + 덮임 중복 제거 0.7", fill="sym", cover=0.7),
    "b3": dict(desc="r68 + 500자 채우기(점수 높은 이웃 쪽) + 덮임 중복 제거 0.7", fill="guide", cover=0.7),
    "b7": dict(desc="b3 + 요약서 좁은 규칙(1위가 요약서이고 본문과 점수 차 ≤0.03이면 본문을 1위로)", fill="guide", cover=0.7, summ_gap=0.03),
    "b4": dict(desc="b2 + 꼬리표 유지", fill="sym", cover=0.7, tag=True),
    "b5": dict(desc="b2 + 덮임 0.5", fill="sym", cover=0.5),
    "b6": dict(desc="b2 + 덮임 0.9", fill="sym", cover=0.9),
    "p1": dict(desc="맛보기 학습(600묶음) 리랭커만 + b3", fill="guide", cover=0.7, ft=True, ft_dir="ft_part", ft_tag="part600"),
    "p2": dict(desc="맛보기 학습(600묶음) 0.5 + 기존 두 리랭커 평균 0.5 + b3", fill="guide", cover=0.7, ft=True, w_ft=0.5, ft_dir="ft_part", ft_tag="part600"),
    "f1": dict(desc="학습한 리랭커만 + 500자 채우기 + 덮임 0.7", fill="sym", cover=0.7, ft=True),
    "f2": dict(desc="학습한 리랭커 0.5 + 기존 두 리랭커 평균 0.5 + 채우기", fill="sym", cover=0.7, ft=True, w_ft=0.5),
    "f3": dict(desc="학습한 리랭커 0.7 + 기존 0.3 + 채우기", fill="sym", cover=0.7, ft=True, w_ft=0.7),
    "f4": dict(desc="f1 + 후보 40", fill="sym", cover=0.7, ft=True, rr_n=40),
    "f5": dict(desc="f3 + 후보 40", fill="sym", cover=0.7, ft=True, w_ft=0.7, rr_n=40),
}


def squash(t):
    return re.sub(r"\s+", " ", strip_marks(t)).strip()


def build_chunks():
    """pipeline.build_chunks와 같은 청크(같은 번호)에 원문 위치(a, e)를 더한다."""
    pages = json.loads((P.HERE / "pages_clean.json").read_text(encoding="utf-8"))
    kind_of = {v["section"]: v["kind"] for v in pages.values()}
    chunks, sec_text = [], {}
    for name, plist in load_sections().items():
        text, starts = join_pages(plist)
        sec_text[name] = text
        titles, pos = [], 0
        for ln in text.split("\n"):
            if ln.startswith("## "):
                titles.append((pos, ln[3:].strip()))
            pos += len(ln) + 1
        head = f"[{name}] "
        for a, t in P._attach_titles(text, c_recursive_head(text), len(head)):
            s = strip_marks(t)
            if not s:
                continue
            chunks.append({"id": len(chunks), "section": name, "kind": kind_of[name], "page": page_at(starts, a),
                           "title": next((h for p, h in reversed(titles) if p <= a), ""),
                           "text": (head + s)[:SIZE], "search_text": head + s, "a": a, "e": a + len(t)})
    return chunks, sec_text


def grams(t):
    t = re.sub(r"[\s\W_]", "", t)
    return Counter(t[i:i + 2] for i in range(len(t) - 1))


class Best(P.Retriever):
    def __init__(self, cfg):
        self.cfg = cfg
        self.chunks, self.sec_text = build_chunks()
        self.index = P.Index(self.chunks)
        self.rerankers = [P.Reranker(n, True) for n in P.PRESETS["pick"]["rerankers"]]
        self.ft = P.Reranker(str(HERE / "models" / cfg.get("ft_dir", "ft")), True) if cfg.get("ft") else None
        if self.ft:
            self.ft.cp = HERE / "cache" / f"rr_ft_{cfg.get('ft_tag', 'v1')}.json"
            self.ft.cache = json.loads(self.ft.cp.read_text(encoding="utf-8")) if self.ft.cp.exists() else {}
        self.grams = {}

    # ---- 순위 ----
    def rank(self, q):
        cfg = self.cfg
        n = cfg.get("rr_n", P.RR_N)
        cand = self.rider_filter(q, self.index.hybrid(q))[:n]
        idx = [i for i, _ in cand]
        if not self.ft:
            return self.summ_rule(self.rerank(q, idx))
        cs = [self.chunks[i] for i in idx]
        sig = lambda xs: [1 / (1 + math.exp(-x)) for x in xs]
        ft = sig(self.ft.scores(q, cs))
        w = cfg.get("w_ft", 1.0)
        if w >= 1:
            sc = ft
        else:
            base = [sig(r.scores(q, cs)) for r in self.rerankers]
            sc = [w * f + (1 - w) * sum(b[k] for b in base) / len(base) for k, f in enumerate(ft)]
        return sorted(zip(idx, sc), key=lambda t: -t[1])

    def summ_rule(self, ranked):
        """요약서 좁은 규칙: 1위가 약관 요약서이고, 가장 높은 본문(요약서 아닌) 청크와 점수(시그모이드) 차이가 summ_gap 이하면 그 본문을 1위로 올린다."""
        gap = self.cfg.get("summ_gap")
        if gap is None or not ranked or self.chunks[ranked[0][0]]["section"] != SUMM:
            return ranked
        j = next((k for k, (i, _) in enumerate(ranked) if self.chunks[i]["section"] != SUMM), None)
        sig = lambda x: 1 / (1 + math.exp(-x))
        if j is None or j >= self.cfg.get("summ_depth", 99) or sig(ranked[0][1]) - sig(ranked[j][1]) > gap:
            return ranked
        return [ranked[j]] + ranked[:j] + ranked[j + 1:]

    # ---- 제출 문단 ----
    def render(self, sec, a, e):
        s = squash(self.sec_text[sec][a:e])
        return (f"[{sec}] " + s) if self.cfg.get("tag") else s

    def fill(self, c, score_of, taken):
        """청크 [a,e)를 원문에서 넓혀 500자를 채운다. taken = 이미 낸 문단의 (구간, a, e) — 그쪽으로는 덜 넓힌다."""
        sec, text = c["section"], self.sec_text[c["section"]]
        a, e = c["a"], c["e"]
        while len(self.render(sec, a, e)) > SIZE and e - a > 50:       # 꼬리표 없이도 넘치면 뒤를 자른다
            e -= 5
        lo = max([0] + [te for ts, ta, te in taken if ts == sec and te <= c["a"] + 50])
        hi = min([len(text)] + [ta for ts, ta, te in taken if ts == sec and ta >= c["e"] - 50])
        wl = wr = 1.0
        if self.cfg.get("fill") == "guide":
            left = max((s for i, s in score_of.items() if self.chunks[i]["section"] == sec and self.chunks[i]["e"] <= c["a"] + 150
                        and self.chunks[i]["e"] >= c["a"] - 20), default=None)
            right = max((s for i, s in score_of.items() if self.chunks[i]["section"] == sec and self.chunks[i]["a"] >= c["e"] - 150
                         and self.chunks[i]["a"] <= c["e"] + 20), default=None)
            if left is not None or right is not None:
                l, r = left or 0.0, right or 0.0
                wl, wr = (3.0, 1.0) if l > r else (1.0, 3.0)
        step, dl, dr = 8, 0.0, 0.0
        while True:
            go_left = a > lo and (e >= hi or dl / wl <= dr / wr)
            if not go_left and e >= hi:
                break
            na, ne = (max(lo, a - step), e) if go_left else (a, min(hi, e + step))
            if len(self.render(sec, na, ne)) > SIZE:
                if step == 1:
                    break
                step = max(1, step // 2)
                continue
            if go_left:
                dl += a - na
            else:
                dr += ne - e
            a, e = na, ne
        return a, e

    def search(self, q, k=5):
        cfg = self.cfg
        ranked = self.rank(q)
        if not cfg.get("fill"):
            top = self.dedup(ranked, k)
            return [dict(self.chunks[i]) for i, _ in top]
        score_of = dict(ranked)
        out, taken, pool = [], [], Counter()
        for i, s in ranked:
            c = self.chunks[i]
            core = grams(squash(self.sec_text[c["section"]][c["a"]:c["e"]]))
            tot = sum(core.values())
            if out and cfg.get("cover") and tot and sum(min(v, pool[g]) for g, v in core.items()) / tot >= cfg["cover"]:
                continue
            a, e = self.fill(c, score_of, taken)
            txt = self.render(c["section"], a, e)[:SIZE]
            out.append({**c, "text": txt, "a2": a, "e2": e})
            taken.append((c["section"], a, e))
            for g, v in grams(txt).items():
                pool[g] = max(pool[g], v)
            if len(out) == k:
                break
        if len(out) < k:
            have = {c["id"] for c in out}
            for i, _ in self.index.hybrid(q):
                if i not in have and len(out) < k:
                    c = self.chunks[i]
                    out.append({**c, "text": self.render(c["section"], c["a"], c["e"])[:SIZE]})
        return out


def is_hit(item, c):
    return (not item.get("rider") or c["section"] == item["rider"]) and coverage(item["evidence"], c["text"][:SIZE]) >= 0.7


def load_items(split):
    src = P.HERE / "evalset_stress.json" if split == "stress" else EVAL
    return [it for it in json.loads(src.read_text(encoding="utf-8")) if it["split"] == split]


def evaluate(name, splits):
    r = Best(CONFIGS[name])
    for split in splits:
        items, rows = load_items(split), []
        for it in items:
            top = r.search(it["question"])
            rank = next((n + 1 for n, c in enumerate(top) if is_hit(it, c)), None)
            rows.append({"id": it["id"], "question": it["question"], "evidence": it["evidence"], "rider": it.get("rider"), "rank": rank,
                         "top": [{"section": c["section"], "page": c["page"], "title": c["title"], "text": c["text"], "hit": is_hit(it, c)} for c in top]})
        n = len(items)
        summ = {"run": name, "split": split, "n": n, "mrr": sum(1 / x["rank"] for x in rows if x["rank"]) / n,
                "hit1": sum(x["rank"] == 1 for x in rows) / n, "hit5": sum(bool(x["rank"]) for x in rows) / n, "desc": CONFIGS[name]["desc"]}
        (HERE / "runs" / f"{name}_{split}.json").write_text(json.dumps({"summary": summ, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")
        with open(HERE / "runs" / "log.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(summ, ensure_ascii=False) + "\n")
        print(f"{name} [{split}] MRR@5 {summ['mrr']:.3f}  Hit@1 {summ['hit1']:.3f}  Hit@5 {summ['hit5']:.3f}  ({n})  {summ['desc']}", flush=True)


def submit(name):
    t = time.time()
    tpl = json.loads((EVAL.parent / "submission_template.json").read_text(encoding="utf-8"))
    r = Best(CONFIGS[name])
    res = [{"id": x["id"], "question": x["question"], "contexts": [c["text"] for c in r.search(x["question"])]} for x in tpl["results"]]
    out = HERE / "submissions" / f"{name}.json"
    out.write_text(json.dumps({"results": res}, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = (len(res) == 250 and len({x["id"] for x in res}) == 250 and out.stat().st_size <= 3 * 1024 * 1024
          and all(len(x["contexts"]) == 5 and all(0 < len(c) <= 500 for c in x["contexts"]) for x in res))
    avg = sum(len(c) for x in res for c in x["contexts"]) / 1250
    print(f"{out} ({out.stat().st_size:,}B, 문단 평균 {avg:.0f}자, {time.time() - t:.0f}초) {'형식 통과' if ok else '형식 오류'}")


if __name__ == "__main__":
    cmd, name = sys.argv[1], sys.argv[2]
    if cmd == "eval":
        sp = sys.argv[3] if len(sys.argv) > 3 else "all"
        evaluate(name, ["dev", "holdout", "stress"] if sp == "all" else [sp])
    elif cmd == "submit":
        submit(name)
