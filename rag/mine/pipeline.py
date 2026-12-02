"""나만의 RAG — 최종 파이프라인 (실험에서 채택한 부품만).

실험 기록과 후보 설정은 run.py에 그대로 있다. 여기는 고른 것만 남긴 정리본이다.

  색인 (한 번):  pages_clean.json → 청크(재귀 + '## 제목' 앞 자르기, 제목만 청크는 뒤에 붙임, [구간] 꼬리표)
                 → BM25(kiwi 형태소) + bge-m3 벡터
  질문마다:      하이브리드(BM25·벡터 각 Top-50, 0~1 맞춰 0.5:0.5) → 특약 필터(다른 특약 거르기, 그 특약 +0.1)
                 → 리랭커(상위 20) → 중복 제거(글자 겹침 ≥0.6 AND 벡터 ≥0.85) → Top-5

프리셋
  simple : 한국어 리랭커 하나 (run.py r37, 리더보드 0.9032)
  pick   : 두 리랭커가 [구간 > 조항 제목]을 함께 보고 채점, 질문마다 1위 확신도가 높은 쪽 순위 (run.py r68)

실행
  venv\\Scripts\\python.exe -X utf8 rag\\mine\\pipeline.py eval  simple [dev|holdout|stress]
  venv\\Scripts\\python.exe -X utf8 rag\\mine\\pipeline.py submit simple
  venv\\Scripts\\python.exe -X utf8 rag\\mine\\pipeline.py ask   simple "질문"
캐시(cache/의 임베딩·리랭커 점수)는 run.py와 같은 파일을 쓴다.
"""
import hashlib
import json
import math
import re
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np

from chunk_compare import EVAL, c_recursive_head, coverage, join_pages, load_sections, page_at, strip_marks

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
SIZE = 500

PRESETS = {
    "simple": {"rerankers": ["dragonkue/bge-reranker-v2-m3-ko"], "title_ctx": False},
    "pick": {"rerankers": ["dragonkue/bge-reranker-v2-m3-ko", "BAAI/bge-reranker-v2-m3"], "title_ctx": True},
}
EMBED = "BAAI/bge-m3"
DEPTH, W_BM25, RR_N, BOOST, DUP_TEXT, DUP_VEC = 50, 0.5, 20, 0.1, 0.6, 0.85
RIDERS = ["보철치료보장특약A10", "크라운치료보장특약A10", "특정임플란트치조골이식술치료보장특약A10", "보험금 대리청구 지정서비스특약Ⅱ",
          "신한단체취급보험료할인특약Ⅱ", "장애인전용보험전환특약", "특정신체부위·질병보장제한부 인수특약", "표준하체인수특약"]


def device():
    import torch
    return "cuda" if torch.cuda.is_available() else "cpu"


# ---------------- 1. 청크 ----------------
def _title_only(t):
    lines = [ln for ln in t.split("\n") if ln.strip()]
    return bool(lines) and all(ln.startswith("## ") for ln in lines)


def _attach_titles(text, pieces, head_len):
    """'## 제목'만 있는 조각은 꼬리표까지 500자 안에 들어가면 바로 뒤 조각에 붙인다."""
    spans = [[a, a + len(t)] for a, t in pieces]
    i = 0
    while i < len(spans) - 1:
        a, e = spans[i][0], spans[i + 1][1]
        if _title_only(text[spans[i][0]:spans[i][1]]) and len(strip_marks(text[a:e])) + head_len <= SIZE:
            spans[i] = [a, e]
            del spans[i + 1]
        else:
            i += 1
    return [(a, text[a:e]) for a, e in spans]


def build_chunks():
    """구간마다 이어 붙인 글을 자르고, 청크마다 꼬리표·조항 제목·쪽을 붙인다. text = 제출 문단(500자까지)."""
    pages = json.loads((HERE / "pages_clean.json").read_text(encoding="utf-8"))
    kind_of = {v["section"]: v["kind"] for v in pages.values()}
    chunks = []
    for name, plist in load_sections().items():
        text, starts = join_pages(plist)
        titles, pos = [], 0
        for ln in text.split("\n"):
            if ln.startswith("## "):
                titles.append((pos, ln[3:].strip()))
            pos += len(ln) + 1
        head = f"[{name}] "
        for a, t in _attach_titles(text, c_recursive_head(text), len(head)):
            s = strip_marks(t)
            if not s:
                continue
            chunks.append({"id": len(chunks), "section": name, "kind": kind_of[name], "page": page_at(starts, a),
                           "title": next((h for p, h in reversed(titles) if p <= a), ""),
                           "text": (head + s)[:SIZE], "search_text": head + s})
    return chunks


# ---------------- 2. 색인: BM25 + 벡터 ----------------
class Index:
    KEEP = ("NN", "VV", "VA", "XR", "SL", "SN", "SH", "MM")

    def __init__(self, chunks):
        from kiwipiepy import Kiwi
        from rank_bm25 import BM25Okapi
        from sentence_transformers import SentenceTransformer
        self.kiwi = Kiwi()
        self.bm = BM25Okapi([self.tok(c["search_text"]) for c in chunks])
        self.emb = SentenceTransformer(EMBED, device=device())
        texts = [c["search_text"] for c in chunks]
        cp = CACHE / f"emb_{EMBED.split('/')[-1]}_{hashlib.md5(('\n\x00'.join(texts) + EMBED).encode()).hexdigest()[:12]}.npy"
        if cp.exists():
            self.v = np.load(cp)
        else:
            self.v = self.emb.encode(texts, batch_size=16, normalize_embeddings=True, show_progress_bar=True)
            CACHE.mkdir(exist_ok=True)
            np.save(cp, self.v)

    def tok(self, text):
        return [t.form for t in self.kiwi.tokenize(text) if t.tag.startswith(self.KEEP)]

    def hybrid(self, q, depth=DEPTH):
        """BM25·벡터 각 Top-depth를 후보 안에서 0~1로 맞춰 가중합."""
        lists = []
        for sc in (self.bm.get_scores(self.tok(q)), self.v @ self.emb.encode([q], normalize_embeddings=True)[0]):
            idx = np.argsort(-sc)[:depth]
            lists.append([(int(i), float(sc[i])) for i in idx])
        tot = defaultdict(float)
        for lst, w in zip(lists, (W_BM25, 1 - W_BM25)):
            hi, lo = lst[0][1], lst[-1][1]
            for i, s in lst:
                tot[i] += w * ((s - lo) / (hi - lo) if hi > lo else 1)
        return sorted(tot.items(), key=lambda x: -x[1])


# ---------------- 3. 리랭커 ----------------
class Reranker:
    """(질문, 청크) 쌍을 cross-encoder로 채점. 점수는 cache/rr_<모델>.json에 쌓아 다시 쓴다."""
    def __init__(self, name, title_ctx):
        self.name, self.title_ctx = name, title_ctx
        self.cp = CACHE / f"rr_{name.split('/')[-1]}.json"
        self.cache = json.loads(self.cp.read_text(encoding="utf-8")) if self.cp.exists() else {}
        self.model = None

    def view(self, c):
        """리랭커가 읽는 글. title_ctx면 꼬리표 대신 [구간 > 조항 제목]을 앞에 둔다 (제출 문단은 그대로)."""
        return f"[{c['section']} > {c['title']}] " + re.sub(r"^\[[^\]]*\]\s*", "", c["text"]) if self.title_ctx else c["text"]

    def scores(self, q, cands):
        texts = [self.view(c) for c in cands]
        keys = [hashlib.md5((q + "\x00" + t).encode()).hexdigest() for t in texts]
        todo = [(k, t) for k, t in zip(keys, texts) if k not in self.cache]
        if todo:
            if self.model is None:
                from sentence_transformers import CrossEncoder
                self.model = CrossEncoder(self.name, device=device(), max_length=512)
            for (k, _), s in zip(todo, self.model.predict([(q, t) for _, t in todo], batch_size=8)):
                self.cache[k] = float(s)
            self.cp.write_text(json.dumps(self.cache), encoding="utf-8")
        return [self.cache[k] for k in keys]


# ---------------- 4. 검색기 ----------------
def _bigrams(t):
    t = re.sub(r"[\s\W_]", "", re.sub(r"^\[[^\]]*\]\s*", "", t))
    return {t[i:i + 2] for i in range(len(t) - 1)}


class Retriever:
    def __init__(self, preset="simple"):
        p = PRESETS[preset]
        self.chunks = build_chunks()
        self.index = Index(self.chunks)
        self.rerankers = [Reranker(n, p["title_ctx"]) for n in p["rerankers"]]
        self.grams = {}

    def rider_filter(self, q, cand):
        """질문에 특약 정식 이름이 있으면 다른 특약 청크는 거르고 그 특약에 가산점. 특약 아닌 구간은 그대로."""
        nq = q.replace(" ", "")
        names = {r for r in RIDERS if r.replace(" ", "") in nq}
        if not names:
            return cand
        out = [(i, s + BOOST if self.chunks[i]["section"] in names else s) for i, s in cand
               if self.chunks[i]["section"] in names or self.chunks[i]["section"] not in RIDERS]
        return sorted(out, key=lambda x: -x[1])

    def rerank(self, q, idx):
        """리랭커가 하나면 그 점수. 둘이면 1위 점수(시그모이드)가 더 높은, 즉 더 확신하는 쪽의 점수를 쓴다."""
        best, best_conf = None, -1.0
        for rr in self.rerankers:
            raw = rr.scores(q, [self.chunks[i] for i in idx])
            conf = 1 / (1 + math.exp(-max(raw)))
            if conf > best_conf:
                best, best_conf = raw, conf
        return sorted(zip(idx, best), key=lambda t: -t[1])

    def dedup(self, ranked, k):
        """순위대로 담되, 이미 담은 것과 글자 겹침 ≥0.6 이고 벡터 ≥0.85면 건너뛴다."""
        g = lambda i: self.grams.setdefault(i, _bigrams(self.chunks[i]["text"]))
        out = []
        for i, s in ranked:
            if not any(len(g(i) & g(j)) / max(1, min(len(g(i)), len(g(j)))) >= DUP_TEXT
                       and float(self.index.v[i] @ self.index.v[j]) >= DUP_VEC for j, _ in out):
                out.append((i, s))
            if len(out) == k:
                break
        return out

    def search(self, q, k=5):
        cand = self.rider_filter(q, self.index.hybrid(q))[:RR_N]
        top = self.dedup(self.rerank(q, [i for i, _ in cand]), k)
        if len(top) < k:   # 거의 없지만, 모자라면 하이브리드 다음 순위로 채움
            have = {i for i, _ in top}
            top += [(i, 0.0) for i, _ in self.index.hybrid(q) if i not in have][:k - len(top)]
        return [self.chunks[i] for i, _ in top]


# ---------------- 5. 평가 · 제출 ----------------
def is_hit(item, c):
    return (not item.get("rider") or c["section"] == item["rider"]) and coverage(item["evidence"], c["text"]) >= 0.7


def evaluate(preset, split="dev"):
    src = HERE / "evalset_stress.json" if split == "stress" else EVAL
    items = [it for it in json.loads(src.read_text(encoding="utf-8")) if it["split"] == split]
    r = Retriever(preset)
    ranks = []
    for it in items:
        top = r.search(it["question"])
        ranks.append(next((n + 1 for n, c in enumerate(top) if is_hit(it, c)), None))
    n = len(items)
    print(f"{preset} [{split}] MRR@5 {sum(1 / x for x in ranks if x) / n:.3f}  Hit@1 {sum(x == 1 for x in ranks) / n:.3f}  "
          f"Hit@5 {sum(bool(x) for x in ranks) / n:.3f}  ({n}문항)")


def submit(preset):
    t = time.time()
    tpl = json.loads((EVAL.parent / "submission_template.json").read_text(encoding="utf-8"))
    r = Retriever(preset)
    res = [{"id": x["id"], "question": x["question"], "contexts": [c["text"] for c in r.search(x["question"])]}
           for x in tpl["results"]]
    out = HERE / "submissions" / f"final_{preset}.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"results": res}, ensure_ascii=False, indent=1), encoding="utf-8")
    ok = (len(res) == 250 and len({x["id"] for x in res}) == 250 and out.stat().st_size <= 3 * 1024 * 1024
          and all(len(x["contexts"]) == 5 and all(0 < len(c) <= 500 for c in x["contexts"]) for x in res))
    print(f"{out} ({out.stat().st_size:,}B, {time.time() - t:.0f}초) {'형식 통과' if ok else '형식 오류'}")


if __name__ == "__main__":
    cmd, preset = sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "simple"
    if cmd == "eval":
        evaluate(preset, sys.argv[3] if len(sys.argv) > 3 else "dev")
    elif cmd == "submit":
        submit(preset)
    elif cmd == "ask":
        for n, c in enumerate(Retriever(preset).search(sys.argv[3]), 1):
            print(f"{n}. {c['section']} p{c['page']} {c['title']}\n   {c['text'][:200]}\n")
