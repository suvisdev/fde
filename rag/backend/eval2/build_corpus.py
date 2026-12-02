"""parse100.py가 만든 md/pNNN.md(랜덤 100쪽)로 청크 두 벌을 만든다.

1) RAG용 (베이스라인과 같은 방식): 이어지는 쪽끼리 붙인 뒤 '제n조'·'제n관' 제목에서 자르고, 조 안에서 고정 길이 200자/40자 겹침
   → chunks.jsonl + chroma_db(컬렉션 policy_eval100, multilingual-e5-small, 코사인)
2) 평가 문제 생성용 (RAG에는 안 씀): 마크다운 제목(#) 구조의 리프 섹션 단위 → leaf_chunks.jsonl
   리프 섹션 = 제목 바로 아래 본문이 있는 섹션 (본문 없이 바로 하위 제목이 오면 부모라서 뺌)
무작위 쪽은 서로 떨어져 있으므로, 쪽 번호가 연속된 묶음(run)끼리만 이어 붙인다.
실행: venv\\Scripts\\python.exe rag\\backend\\eval2\\build_corpus.py
"""
import json
import re
import sys
from pathlib import Path

import chromadb
import pymupdf
from sentence_transformers import SentenceTransformer

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from chunk_compare import CLAUSE_RE, SECTION_RE, Marks, chunk_fixed, pdf_toc_sections, section_for_page, section_marks  # noqa: E402

MD_DIR = HERE / "md"
DB_DIR = HERE / "chroma_db"
COLLECTION = "policy_eval100"
MODEL = "intfloat/multilingual-e5-small"
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.M)
MIN_LEAF = 100  # 이보다 짧은 리프 섹션은 문제 만들기에 내용이 부족해 뺀다


def runs_of(pages):
    out, cur = [], [pages[0]]
    for p in pages[1:]:
        if p == cur[-1] + 1:
            cur.append(p)
        else:
            out.append(cur)
            cur = [p]
    out.append(cur)
    return out


def join_run(run, texts):
    full, starts = "", []
    for p in run:
        starts.append((len(full), p))
        full += texts[p].rstrip("\n") + "\n\n"
    return full, starts


def rag_chunks(run, texts, toc, rows):
    """chunk_compare.build_jsonl과 같은 규칙을 run 하나에 적용."""
    full, starts = join_run(run, texts)
    page_at = Marks(starts)
    in_text = section_marks(full)
    found = {t.split()[0] for _, t in in_text}
    sec_items = [(0, section_for_page(toc, run[0]))] + in_text
    for o, p in starts[1:]:
        t = section_for_page(toc, p)
        if t != section_for_page(toc, p - 1) and t.split()[0] not in found:
            sec_items.append((o, t))
    sections = Marks(sorted(sec_items))
    cuts = sorted({0, len(full)} | {m.start() for m in CLAUSE_RE.finditer(full)} | {m.start() for m in SECTION_RE.finditer(full)})
    for a, b in zip(cuts, cuts[1:]):
        seg = full[a:b]
        sm = SECTION_RE.match(seg)
        seg_start = a + sm.end() if sm else a
        seg = full[seg_start:b]
        cm = CLAUSE_RE.match(full, a)
        clause = f"{cm.group(1)} {cm.group(2)}".strip() if cm and cm.start() == a else ""
        lead = len(seg) - len(seg.lstrip())
        seg = seg.strip()
        if not seg:
            continue
        for off, t in chunk_fixed(seg):
            s = seg_start + lead + off
            rows.append({"chunk_id": f"e100-{len(rows) + 1:04d}", "text": t, "page": page_at.at(s),
                         "page_end": page_at.at(s + len(t) - 1), "section": sections.at(s), "clause": clause, "chars": len(t)})


def leaf_chunks(run, texts, rows):
    full, starts = join_run(run, texts)
    page_at = Marks(starts)
    heads = list(HEADING_RE.finditer(full))
    bounds = [(None, 0)] + [(h, h.start()) for h in heads] + [(None, len(full))]
    stack = []  # (level, title)
    for (h, a), (_, b) in zip(bounds, bounds[1:]):
        if h is not None:
            level, title = len(h.group(1)), h.group(2)
            stack = [x for x in stack if x[0] < level] + [(level, title)]
            body_start = h.end()
        else:
            if a == len(full):
                continue
            title, body_start = "(앞쪽에서 이어지는 내용)", a  # run 첫머리, 제목 없이 시작하는 부분
        body = full[body_start:b].strip()
        if len(body) < MIN_LEAF:  # 본문 없는 부모 제목 또는 너무 짧은 섹션
            continue
        s = full.index(body, body_start)
        rows.append({"leaf_id": f"leaf-{len(rows) + 1:04d}", "heading": title,
                     "path": " > ".join(t for _, t in stack) if h is not None else title,
                     "text": (f"{h.group(0).strip()}\n\n" if h is not None else "") + body,
                     "page": page_at.at(s), "page_end": page_at.at(s + len(body) - 1), "chars": len(body)})


def main():
    pages = json.loads((HERE / "pages.json").read_text(encoding="utf-8"))["pages"]
    texts = {p: (MD_DIR / f"p{p:03d}.md").read_text(encoding="utf-8") for p in pages}
    toc = pdf_toc_sections(pymupdf.open(HERE.parent / "data" / "policy.pdf"))
    rag, leaf = [], []
    for run in runs_of(pages):
        rag_chunks(run, texts, toc, rag)
        leaf_chunks(run, texts, leaf)
    for name, rows in (("chunks.jsonl", rag), ("leaf_chunks.jsonl", leaf)):
        with (HERE / name).open("w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    model = SentenceTransformer(MODEL, device="cpu")
    emb = model.encode([f"passage: {r['text']}" for r in rag], normalize_embeddings=True, batch_size=32, show_progress_bar=False)
    client = chromadb.PersistentClient(path=str(DB_DIR))
    if COLLECTION in [c.name for c in client.list_collections()]:
        client.delete_collection(COLLECTION)
    col = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine"}, embedding_function=None)
    for i in range(0, len(rag), 1000):
        part = rag[i:i + 1000]
        col.add(ids=[r["chunk_id"] for r in part], documents=[r["text"] for r in part], embeddings=emb[i:i + 1000].tolist(),
                metadatas=[{"page": r["page"], "section": r["section"], "clause": r["clause"]} for r in part])
    stats = {"runs": len(runs_of(pages)), "rag_chunks": len(rag), "rag_avg": round(sum(r["chars"] for r in rag) / len(rag)),
             "rag_no_clause": sum(not r["clause"] for r in rag), "leaf_chunks": len(leaf),
             "leaf_avg": round(sum(r["chars"] for r in leaf) / len(leaf)), "leaf_max": max(r["chars"] for r in leaf)}
    (HERE / "corpus_stats.json").write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()
