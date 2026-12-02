"""policy.pdf에서 100쪽을 랜덤(seed 고정)으로 뽑아 기존 파서(Docling, CPU, OCR 끔, 기본 파이프라인)로 파싱.

- 뽑은 100쪽만 모은 임시 PDF를 만들어 한 번에 변환 → 쪽마다 md/pNNN.md (NNN = 원본 쪽 번호)
- pages.json에 뽑은 쪽 목록 저장
실행: venv\\Scripts\\python.exe rag\\backend\\eval2\\parse100.py
"""
import json
import random
import time
from pathlib import Path

import pymupdf
from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

HERE = Path(__file__).resolve().parent
PDF = HERE.parent / "data" / "policy.pdf"
MD_DIR = HERE / "md"
SEED = 20261128
N = 100


def main():
    src = pymupdf.open(PDF)
    pages = sorted(random.Random(SEED).sample(range(1, src.page_count + 1), N))
    (HERE / "pages.json").write_text(json.dumps({"seed": SEED, "total": src.page_count, "pages": pages}), encoding="utf-8")
    sub = pymupdf.open()
    for p in pages:
        sub.insert_pdf(src, from_page=p - 1, to_page=p - 1)
    tmp = HERE / "work" / "sample100.pdf"
    tmp.parent.mkdir(exist_ok=True)
    sub.save(tmp)

    opts = PdfPipelineOptions(do_ocr=False, accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU))
    conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    t0 = time.time()
    doc = conv.convert(tmp).document
    MD_DIR.mkdir(exist_ok=True)
    for i, p in enumerate(pages, start=1):
        md = doc.export_to_markdown(page_no=i, escape_html=False, image_placeholder="").strip() + "\n"
        (MD_DIR / f"p{p:03d}.md").write_text(md, encoding="utf-8")
    print(f"{N}쪽 파싱 {time.time() - t0:.0f}초", flush=True)


if __name__ == "__main__":
    main()
