"""RAG 검색 대회 Baseline — 가장 기본 구성으로 submission.json을 만든다.

- 파싱: pymupdf4llm (OCR 끔), 쪽마다 마크다운 → 전체를 이어 붙이고 쪽 시작 위치를 기록
- 청킹: RecursiveCharacterTextSplitter 500자 / 100자 겹침 (쪽 경계를 넘을 수 있음, page~page_end 기록)
- 검색: Chroma(코사인) + intfloat/multilingual-e5-small, Vector Top-5 ("query: " / "passage: " 접두어)
- 출력: submission.json (질문마다 Top-5 청크 원문을 순위대로 contexts에), check_data.json (화면용: 쪽 번호·점수)
- 제출 전 형식 검사: id q001~q250 · 중복 없음 · contexts 5개 · 500자 이하 · 3MB 이하
→ 결과 화면: submit_check.html (check_data.json을 읽음)
실행: venv\\Scripts\\python.exe rag\\contest\\baseline.py   (DB를 다시 만들려면 --rebuild, 화면만 다시 만들려면 --render)
"""
import bisect
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PDF = HERE / "policy.pdf"
TEMPLATE = HERE / "submission_template.json"
PAGES_JSON = HERE / "pages.json"          # 파싱 결과 캐시 (쪽 번호 → 마크다운)
CHUNKS = HERE / "chunks.jsonl"
DB_DIR = HERE / "chroma_db"
COLLECTION = "contest_baseline"
OUT = HERE / "submission.json"
CHECK = HERE / "check_data.json"

MODEL = "intfloat/multilingual-e5-small"
CHUNK_SIZE, OVERLAP, K = 500, 100, 5
MAX_BYTES = 3 * 1024 * 1024


def parse():
    if PAGES_JSON.exists():
        return {int(k): v for k, v in json.loads(PAGES_JSON.read_text(encoding="utf-8")).items()}
    import pymupdf4llm
    t = time.perf_counter()
    rows = pymupdf4llm.to_markdown(str(PDF), page_chunks=True, use_ocr=False, show_progress=False)
    pages = {i + 1: r["text"] for i, r in enumerate(rows)}
    PAGES_JSON.write_text(json.dumps(pages, ensure_ascii=False), encoding="utf-8")
    print(f"파싱 {len(pages)}쪽 {time.perf_counter() - t:.0f}초", flush=True)
    return pages


def chunk(pages):
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    full, starts = "", []
    for p in sorted(pages):
        starts.append(len(full))
        full += pages[p].rstrip() + "\n\n"
    order = sorted(pages)
    page_at = lambda off: order[bisect.bisect_right(starts, off) - 1]
    splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=OVERLAP, add_start_index=True)
    rows = []
    for d in splitter.create_documents([full]):
        s, t = d.metadata["start_index"], d.page_content
        rows.append({"chunk_id": f"c{len(rows) + 1:05d}", "text": t, "page": page_at(s), "page_end": page_at(s + len(t) - 1), "chars": len(t)})
    with CHUNKS.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return rows


def build_db(rows, model):
    import chromadb
    client = chromadb.PersistentClient(path=str(DB_DIR))
    if COLLECTION in [c.name for c in client.list_collections()]:
        client.delete_collection(COLLECTION)
    col = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine"}, embedding_function=None)
    emb = model.encode([f"passage: {r['text']}" for r in rows], normalize_embeddings=True, batch_size=32, show_progress_bar=False)
    for i in range(0, len(rows), 1000):
        part = rows[i:i + 1000]
        col.add(ids=[r["chunk_id"] for r in part], documents=[r["text"] for r in part], embeddings=emb[i:i + 1000].tolist(),
                metadatas=[{"page": r["page"], "page_end": r["page_end"]} for r in part])
    return col


def validate(path, n_expected=250):
    errs = []
    size = path.stat().st_size
    if size > MAX_BYTES:
        errs.append(f"파일 크기 {size:,}B > 3MB")
    res = json.loads(path.read_text(encoding="utf-8")).get("results", [])
    ids = [r.get("id") for r in res]
    want = [f"q{i:03d}" for i in range(1, n_expected + 1)]
    if len(ids) != len(set(ids)):
        errs.append(f"중복 id {len(ids) - len(set(ids))}개")
    if set(ids) != set(want):
        errs.append(f"빠진 id {sorted(set(want) - set(ids))[:5]} / 모르는 id {sorted(set(ids) - set(want))[:5]}")
    for r in res:
        c = r.get("contexts")
        if not isinstance(c, list) or len(c) != K:
            errs.append(f"{r.get('id')}: contexts {len(c) if isinstance(c, list) else type(c).__name__}개")
        elif any(not isinstance(x, str) or not x.strip() or len(x) > CHUNK_SIZE for x in c):
            errs.append(f"{r.get('id')}: 빈 문자열이거나 500자 초과 passage")
    return {"ok": not errs, "errors": errs[:20], "n": len(res), "bytes": size,
            "max_chars": max((len(x) for r in res for x in r.get("contexts", [])), default=0)}


def render():
    """check_data.json을 템플릿에 넣어 submit_check.html로 (서버 없이 파일로 열리게 데이터를 페이지에 넣음)."""
    tpl = (HERE / "submit_check_template.html").read_text(encoding="utf-8")
    data = CHECK.read_text(encoding="utf-8").replace("</", "<\\/")
    (HERE / "submit_check.html").write_text(tpl.replace("/*DATA*/null", data), encoding="utf-8")
    print("저장:", HERE / "submit_check.html")


def main():
    if "--render" in sys.argv:
        return render()
    t0 = time.perf_counter()
    from sentence_transformers import SentenceTransformer
    import chromadb
    pages = parse()
    rows = chunk(pages)
    model = SentenceTransformer(MODEL, device="cpu")
    client = chromadb.PersistentClient(path=str(DB_DIR))
    have = COLLECTION in [c.name for c in client.list_collections()]
    if "--rebuild" in sys.argv or not have or client.get_collection(COLLECTION).count() != len(rows):
        t = time.perf_counter()
        col = build_db(rows, model)
        print(f"DB {len(rows)}청크 {time.perf_counter() - t:.0f}초", flush=True)
    else:
        col = client.get_collection(COLLECTION)

    qs = json.loads(TEMPLATE.read_text(encoding="utf-8"))["results"]
    t = time.perf_counter()
    qemb = model.encode([f"query: {q['question']}" for q in qs], normalize_embeddings=True, batch_size=32, show_progress_bar=False)
    hits = col.query(query_embeddings=qemb.tolist(), n_results=K, include=["documents", "metadatas", "distances"])
    search_s = time.perf_counter() - t

    results, check = [], []
    for i, q in enumerate(qs):
        docs = hits["documents"][i]
        results.append({"id": q["id"], "question": q["question"], "contexts": docs})
        check.append({"id": q["id"], "question": q["question"],
                      "top": [{"rank": j + 1, "chunk_id": hits["ids"][i][j], "page": m["page"], "page_end": m["page_end"],
                               "score": round(1 - d, 4), "text": doc}
                              for j, (doc, m, d) in enumerate(zip(docs, hits["metadatas"][i], hits["distances"][i]))]})
    OUT.write_text(json.dumps({"results": results}, ensure_ascii=False, indent=1), encoding="utf-8")
    v = validate(OUT, len(qs))
    stats = {"pages": len(pages), "chunks": len(rows), "avg_chars": round(sum(r["chars"] for r in rows) / len(rows)),
             "cross_page": sum(r["page"] != r["page_end"] for r in rows), "empty_pages": sorted(p for p, s in pages.items() if not s.strip()),
             "search_ms_per_q": round(search_s / len(qs) * 1000, 1), "total_s": round(time.perf_counter() - t0, 1)}
    config = {"parser": "pymupdf4llm (use_ocr=False, page_chunks)", "splitter": f"RecursiveCharacterTextSplitter {CHUNK_SIZE}/{OVERLAP}",
              "embedding": MODEL, "db": "Chroma cosine", "k": K}
    CHECK.write_text(json.dumps({"config": config, "stats": stats, "validation": v, "questions": check}, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"stats": stats, "validation": v}, ensure_ascii=False, indent=1))
    render()


if __name__ == "__main__":
    main()
