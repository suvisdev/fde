"""policy.pdf 36~45쪽을 Docling(CPU, OCR 끔, 기본 파이프라인)으로 파싱해 md/p036.md ~ p045.md로 저장한다.

실행: venv\\Scripts\\python.exe rag\\backend\\parse_pages.py
"""
from pathlib import Path

from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

BASE = Path(__file__).resolve().parent
PDF = BASE / "data" / "policy.pdf"
MD_DIR = BASE / "md"
FIRST, LAST = 36, 45


def main():
    opts = PdfPipelineOptions(do_ocr=False,
                              accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU))
    conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    doc = conv.convert(PDF, page_range=(FIRST, LAST)).document
    MD_DIR.mkdir(exist_ok=True)
    for p in range(FIRST, LAST + 1):
        md = doc.export_to_markdown(page_no=p, escape_html=False, image_placeholder="")  # page_no = 원본 쪽 번호. &lt; 대신 <, 그림 자리표시 뺌
        md = md.strip() + "\n"
        (MD_DIR / f"p{p:03d}.md").write_text(md, encoding="utf-8")
        print(f"p{p:03d}.md {len(md)}자")


if __name__ == "__main__":
    main()
