"""약관 검색 3가지. 반환은 모두 [{chunk_id, page, clause, text, score}] (score 큰 순).

- vector_search: Chroma + multilingual-e5-small. score = 코사인 유사도 (1 - 코사인 거리)
- bm25_search:   rank_bm25 BM25Okapi + kiwipiepy 내용어. score = BM25 점수 (상한 없음). 점수 0(겹치는 단어 없음)은 뺀다
- hybrid_search: BM25 Top-20 + Vector Top-20을 RRF(k=60)로 합침. score = RRF 점수
- retrieve:      hybrid_search 후보 20개를 리랭커(cross-encoder)로 다시 채점해 Top-k. score = 리랭커 점수 (로짓, 범위 제한 없음)
"""
import json
from functools import lru_cache
from pathlib import Path

import chromadb
from kiwipiepy import Kiwi
from rank_bm25 import BM25Okapi
from sentence_transformers import SentenceTransformer

BASE = Path(__file__).resolve().parent
DB_DIR = BASE / "chroma_db"
CHUNKS = BASE / "chunks.jsonl"
COLLECTION = "policy"
MODEL = "intfloat/multilingual-e5-small"
RERANKER = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
CANDIDATES = 20  # 하이브리드에서 각 방식이 내놓는 후보 수
RRF_K = 60

# 내용어 품사: 일반·고유명사, 수사, 외국어·한자·숫자, 어근, 동사·형용사 어간. 조사(J*)·어미(E*)·기호는 뺀다.
CONTENT_TAGS = ("NNG", "NNP", "NR", "SL", "SH", "SN", "XR", "VV", "VA")


@lru_cache(maxsize=1)
def _model():
    return SentenceTransformer(MODEL, device="cpu")


@lru_cache(maxsize=1)
def _collection():
    return chromadb.PersistentClient(path=str(DB_DIR)).get_collection(COLLECTION)


def set_corpus(chunks_path, db_dir, collection):
    """검색 대상을 바꾼다 (기본: 36~45쪽 chunks.jsonl + chroma_db/policy). 평가용 다른 코퍼스에 같은 검색을 쓰기 위함."""
    global CHUNKS, DB_DIR, COLLECTION
    CHUNKS, DB_DIR, COLLECTION = Path(chunks_path), Path(db_dir), collection
    _collection.cache_clear()
    _bm25.cache_clear()


def vector_search(query, k=5):
    q = _model().encode([f"query: {query}"], normalize_embeddings=True).tolist()
    res = _collection().query(query_embeddings=q, n_results=k, include=["documents", "metadatas", "distances"])
    return [
        {"chunk_id": cid, "page": meta["page"], "clause": meta["clause"], "text": doc, "score": round(1 - dist, 4)}
        for cid, doc, meta, dist in zip(res["ids"][0], res["documents"][0], res["metadatas"][0], res["distances"][0])
    ]


# ---------- BM25 ----------
@lru_cache(maxsize=1)
def _kiwi():
    return Kiwi()


def tokenize(text):
    """kiwipiepy 형태소 분석 → 내용어만.
    붙어 있는 명사+명사파생접미사는 한 단어로(영구+치 → 영구치), 붙어 있는 영문+숫자도 한 단어로(G+9701 → G9701)."""
    out, prev = [], None  # prev = (끝 위치, 품사 묶음)
    for t in _kiwi().tokenize(text):
        tag = t.tag.split("-")[0]  # 'VV-R' → 'VV'
        glued = prev is not None and t.start == prev[0]
        if tag == "XSN" and glued and prev[1] == "N":
            out[-1] += t.form
        elif tag in ("SL", "SN") and glued and prev[1] == "S":
            out[-1] += t.form
        elif tag in CONTENT_TAGS:
            out.append(t.form)
        else:
            prev = None
            continue
        prev = (t.start + t.len, "N" if tag.startswith("N") or tag == "XSN" else "S" if tag in ("SL", "SN") else "V")
    return out


@lru_cache(maxsize=1)
def _bm25():
    rows = [json.loads(line) for line in CHUNKS.open(encoding="utf-8")]
    return BM25Okapi([tokenize(r["text"]) for r in rows]), rows


def bm25_search(query, k=5):
    bm, rows = _bm25()
    scores = bm.get_scores(tokenize(query))
    order = sorted(range(len(rows)), key=lambda i: -scores[i])
    return [
        {"chunk_id": rows[i]["chunk_id"], "page": rows[i]["page"], "clause": rows[i]["clause"],
         "text": rows[i]["text"], "score": round(float(scores[i]), 4)}
        for i in order[:k] if scores[i] > 0
    ]


# ---------- 하이브리드 (RRF) ----------
def hybrid_search(query, k=5):
    """각 방식 Top-20에서 순위만 써서 합친다: score = Σ 1/(60 + 순위)."""
    fused, info = {}, {}
    for results in (bm25_search(query, CANDIDATES), vector_search(query, CANDIDATES)):
        for rank, r in enumerate(results, start=1):
            fused[r["chunk_id"]] = fused.get(r["chunk_id"], 0.0) + 1.0 / (RRF_K + rank)
            info[r["chunk_id"]] = r
    top = sorted(fused, key=lambda c: -fused[c])[:k]
    return [{**{f: info[c][f] for f in ("chunk_id", "page", "clause", "text")}, "score": round(fused[c], 5)} for c in top]


# ---------- 리랭킹 ----------
@lru_cache(maxsize=1)
def _reranker():
    from sentence_transformers import CrossEncoder
    return CrossEncoder(RERANKER, device="cpu")


def retrieve(query, k=5):
    """하이브리드 후보 20개 → 리랭커가 (질문, 청크)를 한 쌍씩 함께 읽고 채점 → 점수 큰 순 Top-k.
    접두어(query:/passage:)는 e5 전용이라 리랭커에는 붙이지 않는다."""
    cands = hybrid_search(query, CANDIDATES)
    if not cands:
        return []
    scores = _reranker().predict([(query, c["text"]) for c in cands], batch_size=CANDIDATES)
    ranked = sorted(zip(cands, scores), key=lambda x: -x[1])[:k]
    return [{**{f: c[f] for f in ("chunk_id", "page", "clause", "text")}, "score": round(float(s), 4)} for c, s in ranked]


def all_chunks():
    """DB에 든 청크 전체 (chunk_id 순)."""
    got = _collection().get(include=["documents", "metadatas"])
    rows = [{"chunk_id": i, **m, "text": d} for i, d, m in zip(got["ids"], got["documents"], got["metadatas"])]
    return sorted(rows, key=lambda r: r["chunk_id"])


if __name__ == "__main__":
    import sys
    q = " ".join(sys.argv[1:]) or "사랑니도 영구치인가요?"
    print("토큰:", tokenize(q))
    for name, fn in (("vector", vector_search), ("bm25", bm25_search), ("hybrid", hybrid_search), ("rerank", retrieve)):
        print(f"== {name}")
        for r in fn(q, 3):
            print(r["score"], r["page"], r["clause"], r["text"][:60].replace("\n", " "))
