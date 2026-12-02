"""파서 비교: policy.pdf의 몇 쪽만 뽑아 파서 6개로 돌려 본다.

결과: rag/mine/compare/<파서>_p<쪽>.txt, 걸린 시간은 compare/_times.txt
실행: venv\\Scripts\\python.exe -X utf8 rag\\mine\\compare_parsers.py
"""
import time
from pathlib import Path

import fitz

HERE = Path(__file__).resolve().parent
PDF = HERE.parent / "contest" / "policy.pdf"
OUT = HERE / "compare"
PAGES = [8, 31, 200, 263, 265, 270, 287, 293]   # 목차 / 안내문 / 조항 / 재해분류표 설명 / 장해분류표 설명 / 장해 표 / 장해 표 / 치아질병 분류표
MINI = OUT / "_mini.pdf"           # 고른 쪽만 담은 작은 PDF (모든 파서가 같은 입력을 받게)


def make_mini():
    src = fitz.open(PDF)
    dst = fitz.open()
    for p in PAGES:
        dst.insert_pdf(src, from_page=p - 1, to_page=p - 1)
    dst.save(MINI)


# 각 함수는 mini PDF를 읽어 [쪽1 텍스트, 쪽2 텍스트, ...] (PAGES 순서)를 돌려준다
def run_pymupdf():
    return [page.get_text() for page in fitz.open(MINI)]


def run_pdfplumber():
    import pdfplumber
    with pdfplumber.open(MINI) as pdf:
        return [page.extract_text() or "" for page in pdf.pages]


def run_pdfminer():
    from pdfminer.high_level import extract_text
    return [extract_text(str(MINI), page_numbers=[i]) for i in range(len(PAGES))]


def run_pymupdf4llm():
    import pymupdf4llm
    chunks = pymupdf4llm.to_markdown(str(MINI), page_chunks=True)
    return [c["text"] for c in chunks]


def run_docling():
    from docling.document_converter import DocumentConverter
    conv = DocumentConverter()
    out = []
    for i in range(len(PAGES)):      # 쪽마다 따로 변환해야 쪽 경계가 확실하다
        r = conv.convert(str(MINI), page_range=(i + 1, i + 1))
        out.append(r.document.export_to_markdown())
    return out


def run_markitdown():
    from markitdown import MarkItDown
    text = MarkItDown().convert(str(MINI)).text_content
    parts = text.split("\f")         # pdfminer 기반이라 쪽 사이에 \f가 들어가는 경우가 많다
    if len(parts) < len(PAGES):
        return [text] + [""] * (len(PAGES) - 1)   # 쪽을 못 나누면 첫 파일에 전부 저장
    return parts[:len(PAGES)]


PARSERS = {
    "pymupdf": run_pymupdf,
    "pdfplumber": run_pdfplumber,
    "pdfminer": run_pdfminer,
    "pymupdf4llm": run_pymupdf4llm,
    "docling": run_docling,
    "markitdown": run_markitdown,
}


def main():
    OUT.mkdir(exist_ok=True)
    make_mini()
    times = []
    for name, fn in PARSERS.items():
        t = time.time()
        try:
            texts = fn()
        except Exception as e:
            print(f"{name}: 실패 {type(e).__name__}: {e}")
            times.append(f"{name}\t실패\t{e}")
            continue
        sec = time.time() - t
        for p, txt in zip(PAGES, texts):
            (OUT / f"{name}_p{p}.txt").write_text(txt, encoding="utf-8")
        line = f"{name}\t{sec:.1f}초 ({len(PAGES)}쪽)\t글자 수 " + " / ".join(f"p{p}:{len(x)}" for p, x in zip(PAGES, texts))
        print(line)
        times.append(line)
    (OUT / "_times.txt").write_text("\n".join(times), encoding="utf-8")


if __name__ == "__main__":
    main()
