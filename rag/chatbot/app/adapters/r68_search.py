"""검색 포트 → r68 파이프라인 (rag/mine/pipeline.py, 프리셋 "pick").

BM25(kiwi) + bge-m3 → 특약 필터 → 후보 20 → 리랭커 2개 → 중복 제거.
속도: 리랭커는 fp16으로 GPU에 올려 두고(fp32 둘은 8GB에 안 들어가 질문당 70초 넘게 걸렸음), 질문 벡터는 CPU.
"""
import pipeline as P

from app.core.domain import Card, Ranking

LABELS = ("한국어 리랭커", "bge 리랭커")    # PRESETS["pick"]["rerankers"] 순서


class FastReranker(P.Reranker):
    """fp16으로 미리 올려 두고, 점수를 파일 캐시에 쓰지 않는다 (대회 측정용 fp32 캐시를 건드리지 않으려고)."""
    def __init__(self, name, title_ctx):
        import torch
        from sentence_transformers import CrossEncoder
        self.name, self.title_ctx = name, title_ctx
        self.model = CrossEncoder(name, device=P.device(), max_length=512, model_kwargs={"torch_dtype": torch.float16})
        self.memo = {}

    def scores(self, q, cands):
        key = (q, tuple(c["id"] for c in cands))
        if key not in self.memo:   # 한 질문 안에서 두 번 불리므로(순위 매기기, 1위 고르기) 기억해 둔다
            self.memo = {key: [float(s) for s in self.model.predict([(q, self.view(c)) for c in cands], batch_size=20)]}
        return self.memo[key]


class R68Search:
    def __init__(self):
        p = P.PRESETS["pick"]
        r = P.Retriever.__new__(P.Retriever)
        r.chunks = P.build_chunks()
        r.index = P.Index(r.chunks)
        r.index.emb.to("cpu")
        r.rerankers = [FastReranker(n, p["title_ctx"]) for n in p["rerankers"]]
        r.grams = {}
        self.r = r
        self.cards = [Card(id=c["id"], section=c["section"], title=c["title"], page=c["page"], text=c["text"]) for c in r.chunks]

    def rank(self, q):
        r = self.r
        idx = [i for i, _ in r.rider_filter(q, r.index.hybrid(q))[:P.RR_N]]
        ranked = r.rerank(q, idx)
        cs = [r.chunks[i] for i in idx]
        tops = [idx[max(range(len(idx)), key=lambda n: sc[n])] for sc in (rr.scores(q, cs) for rr in r.rerankers)]
        return Ranking(ranked=[(self.cards[i], s) for i, s in ranked], tops=[(lab, self.cards[i]) for lab, i in zip(LABELS, tops)])

    def dedup(self, ranked, k):
        return [self.cards[i] for i, _ in self.r.dedup([(c.id, s) for c, s in ranked], k)]
