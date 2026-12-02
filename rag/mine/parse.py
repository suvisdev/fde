"""1단계: 파싱(docling) + 정제.

결과
- pages_raw.json   : {쪽: docling 마크다운 그대로}  (파싱은 오래 걸리니 한 번만, 있으면 읽음)
- pages_clean.json : {쪽: {"text": 정제한 글, "section": 구간 이름, "kind": 종류}}  (버린 쪽은 없음)

실행 (fde 폴더에서)
  venv\\Scripts\\python.exe -X utf8 rag\\mine\\parse.py            전체
  venv\\Scripts\\python.exe -X utf8 rag\\mine\\parse.py 30 40      30~40쪽만 시험 (pages_raw_test.json)
"""
import html
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PDF = HERE.parent / "contest" / "policy.pdf"
RAW = HERE / "pages_raw.json"
CLEAN = HERE / "pages_clean.json"
N_PAGES = 294

# ============ 이 문서 전용 설정 (다른 문서로 바꿀 때는 여기만 고친다) ============
# 구간: (시작 쪽, 이름, 종류). 다음 구간 시작 전까지가 이 구간. 약관 7~9쪽 목차에서 옮김.
SECTIONS = [
    (1,   "표지",                                   "표지"),
    (3,   "고객 권리 안내",                          "안내"),
    (7,   "목차",                                   "목차"),
    (11,  "약관 가이드북",                           "안내"),
    (15,  "약관 요약서",                             "안내"),
    (27,  "주요보험용어 해설",                        "안내"),
    (29,  "가입부터 지급까지 쉽게 찾기",               "안내"),
    (32,  "주계약",                                  "조항"),
    (78,  "주계약 부표",                              "부표"),
    (83,  "보철치료보장특약A10",                      "조항"),
    (117, "크라운치료보장특약A10",                    "조항"),
    (149, "특정임플란트치조골이식술치료보장특약A10",    "조항"),
    (185, "보험금 대리청구 지정서비스특약Ⅱ",           "조항"),
    (193, "신한단체취급보험료할인특약Ⅱ",               "조항"),
    (197, "장애인전용보험전환특약",                    "조항"),
    (205, "특정신체부위·질병보장제한부 인수특약",       "조항"),
    (221, "표준하체인수특약",                         "조항"),
    (231, "별첨1 법 관련 인용 조문",                  "법조문"),
    (263, "별첨2 표1 재해분류표",                     "분류표"),
    (265, "별첨2 표3 장해분류표",                     "분류표"),
    (293, "별첨2 표28 치아관련 질병 분류표",           "분류표"),
]
# 구간과 상관없이 버리는 쪽 (사용자 결정 11-30: 표지·빈 쪽·목차만 버리고 나머지는 다 넣음)
DROP = {
    "빈 쪽": {2, 6, 10, 116, 148, 184, 192, 204, 264, 292, 294},
    "구간 표지(제목만)": {1, 11, 27, 29, 83, 117, 149, 185, 193, 197, 205, 221, 231},
    "목차": {7, 8, 9},
    "특약 목차": {84, 118, 150, 186, 194, 198, 206, 222},
}
# =============================================================================


def section_of(page):
    cur = SECTIONS[0]
    for s in SECTIONS:
        if page >= s[0]:
            cur = s
    return cur[1], cur[2]


def drop_reason(page):
    for reason, pages in DROP.items():
        if page in pages:
            return reason
    return None


# ---------------- 파싱 ----------------
def parse_pdf(first=1, last=N_PAGES, ocr=False):
    """docling(OCR 끔)으로 문서를 한 번 변환한 뒤 쪽마다 마크다운으로 꺼낸다. 버릴 쪽은 아예 저장 안 함."""
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    opts = PdfPipelineOptions(do_ocr=False)          # 글자 데이터가 있는 PDF라 OCR 불필요
    if ocr:  # 사용자 12-01 B안: 그림(비트맵) 부분만 한글 OCR. 글자 데이터가 있는 곳은 그대로 씀
        from docling.datamodel.pipeline_options import RapidOcrOptions
        from rapidocr import LangRec, ModelType, OCRVersion
        opts = PdfPipelineOptions(do_ocr=True, ocr_options=RapidOcrOptions(rapidocr_params={"Rec.lang_type": LangRec.KOREAN, "Rec.ocr_version": OCRVersion.PPOCRV5, "Rec.model_type": ModelType.MOBILE}))
    conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    t = time.time()
    doc = conv.convert(str(PDF), page_range=(first, last)).document
    print(f"docling 변환 {first}~{last}쪽: {time.time() - t:.0f}초")
    pics = {}  # OCR 글자는 그림의 자식으로 붙어 마크다운에 안 나온다 → 쪽마다 그림 순서대로 글자를 모아 둠
    for pic in doc.pictures:
        if pic.prov:
            words = [getattr(c.resolve(doc), "text", "") for c in pic.children]
            pics.setdefault(pic.prov[0].page_no, []).append(" ".join(w for w in words if w.strip()))
    pages = {}
    for p in range(first, last + 1):
        if drop_reason(p):
            continue
        md = doc.export_to_markdown(page_no=p)
        for words in pics.get(p, []):   # <!-- image --> 자리에 그림 속 글자를 넣음 (글자 없는 그림은 그대로)
            md = md.replace("<!-- image -->", f"[그림] {words}" if words else "<!-- img -->", 1)
        pages[p] = md.replace("<!-- img -->", "<!-- image -->")
    return pages


# ---------------- 정제 ----------------
_PAGENO = re.compile(r"^-?\s*-\s*\d{1,3}\s*-\s*$")                 # "- 135 -" (인쇄된 쪽 번호)
_DOCNO = re.compile(r"^\d{15,}$")                                   # 221215220000000217 (문서번호)
_FOOTER = re.compile(r"^(SHINHAN LIFE\s*\d{1,3}|ThePride.{0,40}갱신형\)\s*\d{1,3})$")
_TABLE_RULE = re.compile(r"^\|?(\s*:?-{3,}:?\s*\|)+\s*:?-*\s*$")   # |---|---|
_COMMENT = re.compile(r"<!--.*?-->", re.S)                          # <!-- image --> 등


def clean_page(text):
    """쓰레기 줄은 지우고, 구조 표시(## 제목, | 표 칸)는 남긴다 → 2단계 청킹에서 자를 위치로 쓴다."""
    text = html.unescape(_COMMENT.sub("", text))      # &lt;별첨1&gt; → <별첨1>
    out = []
    for line in text.split("\n"):
        s = line.strip()
        if _PAGENO.match(s) or _DOCNO.match(s) or _FOOTER.match(s) or _TABLE_RULE.match(s):
            continue
        s = re.sub(r"\s{2,}", " ", s)                 # docling 표의 칸 맞춤 공백
        s = s.replace("<br>", " ").replace("**", "").replace("`", "")
        s = re.sub(r"</?(u|mark)>", "", s)
        out.append(s)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def main():
    ocr = "--ocr" in sys.argv
    args = [int(a) for a in sys.argv[1:] if a != "--ocr"]
    test = len(args) == 2
    sfx = "_ocr" if ocr else ""
    raw_path = HERE / f"pages_raw_test{sfx}.json" if test else HERE / f"pages_raw{sfx}.json"
    clean_path = HERE / f"pages_clean{sfx}.json"
    if raw_path.exists() and not test:
        raw = {int(k): v for k, v in json.loads(raw_path.read_text(encoding="utf-8")).items()}
        print(f"{raw_path.name} 읽음 ({len(raw)}쪽)")
    else:
        raw = parse_pdf(*args, ocr=ocr) if test else parse_pdf(ocr=ocr)
        raw_path.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")

    clean = {}
    for p, t in raw.items():
        name, kind = section_of(p)
        clean[p] = {"text": clean_page(t), "section": name, "kind": kind}
    if not test:
        clean_path.write_text(json.dumps(clean, ensure_ascii=False, indent=1), encoding="utf-8")

    # ---- 확인용 출력 ----
    before = sum(len(t) for t in raw.values())
    after = sum(len(c["text"]) for c in clean.values())
    print(f"남긴 쪽 {len(clean)} / 버린 쪽 {sum(len(v) for v in DROP.values()) if not test else '-'}")
    print(f"글자 수: 정제 전 {before:,} → 후 {after:,} ({(before - after) / max(before, 1):.1%} 줄어듦)")
    empty = [p for p, c in clean.items() if len(c["text"]) < 50]
    if empty:
        print("정제 후 50자 미만인 쪽 (확인 필요):", empty)
    by_kind = {}
    for c in clean.values():
        by_kind[c["kind"]] = by_kind.get(c["kind"], 0) + 1
    print("종류별 쪽 수:", by_kind)


if __name__ == "__main__":
    main()
