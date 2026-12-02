"""chunks.jsonl → Chroma 벡터 DB (chroma_db/, 컬렉션 policy, 코사인 거리).

임베딩: intfloat/multilingual-e5-small, 문서는 'passage: ' 접두어 (질문은 search.py에서 'query: ').
실행: venv\\Scripts\\python.exe rag\\backend\\build_chroma.py
"""
import json
from pathlib import Path

import chromadb
from sentence_transformers import SentenceTransformer

BASE = Path(__file__).resolve().parent
CHUNKS = BASE / "chunks.jsonl"
DB_DIR = BASE / "chroma_db"
COLLECTION = "policy"
MODEL = "intfloat/multilingual-e5-small"


def main():
    rows = [json.loads(line) for line in CHUNKS.open(encoding="utf-8")]
    model = SentenceTransformer(MODEL, device="cpu")
    emb = model.encode([f"passage: {r['text']}" for r in rows], normalize_embeddings=True,
                       batch_size=32, show_progress_bar=False)

    client = chromadb.PersistentClient(path=str(DB_DIR))
    if COLLECTION in [c.name for c in client.list_collections()]:
        client.delete_collection(COLLECTION)  # 다시 만들 때 중복 방지
    col = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine"}, embedding_function=None)
    col.add(
        ids=[r["chunk_id"] for r in rows],
        documents=[r["text"] for r in rows],  # 저장은 원문 그대로 (접두어는 임베딩에만)
        embeddings=emb.tolist(),
        metadatas=[{"page": r["page"], "section": r["section"], "clause": r["clause"]} for r in rows],
    )
    print(f"{col.count()}개 저장 → {DB_DIR} (컬렉션 {COLLECTION}, 차원 {emb.shape[1]}, 거리 {col.metadata})")


if __name__ == "__main__":
    main()
