"""대회 개선용 공용 모듈: 쪽 → 문서 구간(주계약/특약/별첨), 노이즈 제거, 청킹, 대회식 채점.

- 파싱 결과는 baseline.py가 만든 pages.json(pymupdf4llm, OCR 끔)을 그대로 쓴다.
- 문서 구간은 약관 목차(9쪽)의 시작 쪽으로 정한다. 특약 지정 질문 채점·필터에 쓴다.
- 채점: 근거 문장의 글자 2-gram 중 passage 하나에 든 비율 ≥ 0.7이면 정답 (공백은 빼고 비교 — 대회 채점기의 공백 처리는 모름, 가정).
"""
import json
import re
import unicodedata
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGES_JSON = HERE / "pages.json"

# (시작 쪽, 구간 이름, 특약 여부) — 목차 9쪽 기준
SECTIONS = [
    (1, "안내·약관 가이드북·요약서", False),
    (32, "주계약(보통약관)", False),
    (83, "보철치료보장특약A10", True),
    (117, "크라운치료보장특약A10", True),
    (149, "특정임플란트치조골이식술치료보장특약A10", True),
    (185, "보험금 대리청구 지정서비스특약Ⅱ", True),
    (193, "신한단체취급보험료할인특약Ⅱ", True),
    (197, "장애인전용보험전환특약", True),
    (205, "특정신체부위·질병보장제한부 인수특약", True),
    (221, "표준하체인수특약", True),
    (231, "별첨1 법 관련 인용 조문", False),
    (263, "별첨2 표1 재해분류표", False),
    (265, "별첨2 표3 장해분류표", False),
    (293, "별첨2 표28 치아관련 질병 분류표", False),
]
TOC_PAGES = {7, 8, 9}          # 목차: 조항 제목과 쪽 번호만 있어 검색을 흐린다
RIDER_NAMES = [n for _, n, r in SECTIONS if r]


def section_of(page):
    name = SECTIONS[0][1]
    for start, n, _ in SECTIONS:
        if page >= start:
            name = n
    return name


def load_pages():
    return {int(k): v for k, v in json.loads(PAGES_JSON.read_text(encoding="utf-8")).items()}


# ---------- 노이즈 제거 ----------
_FOOTER = re.compile(r"^\s*(SHINHAN LIFE|ThePride.*?갱신형\)|\S*특약\S*(\(무배당, 갱신형\))?|\[별첨\d\].*?)\s*\d{1,3}\s*$")
_DOCNO = re.compile(r"^\s*\d{15,}\s*$")
_PAGENO = re.compile(r"^\s*-\s*\d+\s*-\s*$")
_TABLE_RULE = re.compile(r"^\|?(\s*:?-{3,}:?\s*\|)+\s*$")


def clean_page(text):
    out = []
    for line in text.split("\n"):
        if _FOOTER.match(line) or _DOCNO.match(line) or _PAGENO.match(line) or _TABLE_RULE.match(line.strip()):
            continue
        line = re.sub(r"^#{1,6}\s*", "", line.strip())         # 마크다운 제목 기호
        line = line.replace("**", "").replace("`", "").replace("<br>", " ")
        line = re.sub(r"</?u>", "", line)
        line = re.sub(r"[ \t]+", " ", line).strip()
        out.append(line)
    t = "\n".join(out)
    return re.sub(r"\n{3,}", "\n\n", t).strip()


# ---------- 청킹 ----------
def _splitter(size, overlap):
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    return RecursiveCharacterTextSplitter(chunk_size=size, chunk_overlap=overlap, add_start_index=True,
                                          separators=["\n\n", "\n", ". ", " ", ""])


def _section_texts(pages, clean):
    """구간마다 쪽을 이어 붙인 (구간, 전체 글, [(시작 위치, 쪽)])."""
    groups = {}
    for p in sorted(pages):
        if clean and (p in TOC_PAGES or not pages[p].strip()):
            continue
        groups.setdefault(section_of(p), []).append(p)
    for sec, plist in groups.items():
        full, starts = "", []
        for p in plist:
            t = clean_page(pages[p]) if clean else pages[p].rstrip()
            if not t:
                continue
            starts.append((len(full), p))
            full += t + "\n\n"
        yield sec, full, starts


def _page_at(starts, off):
    p = starts[0][1]
    for s, pg in starts:
        if s <= off:
            p = pg
    return p


CLAUSE_HEAD = re.compile(r"^(제\s?\d+\s?관\s.*|제\s?\d+\s?조(의\s?\d+)?\s*[\(\[【]?.{0,40}|\[?부표\d.*|표\s?\d+\s?[｜|].*|\d{1,2}\.\s.{2,40}\(.*\)\s*)$", re.M)


def chunk_recursive(pages, size=500, overlap=100, clean=False, by_section=False):
    """베이스라인과 같은 재귀 분할. by_section이면 구간 경계를 넘지 않는다."""
    rows = []
    if not by_section:
        full, starts = "", []
        for p in sorted(pages):
            t = clean_page(pages[p]) if clean else pages[p].rstrip()
            if clean and (p in TOC_PAGES or not t):
                continue
            starts.append((len(full), p))
            full += t + "\n\n"
        items = [(None, full, starts)]
    else:
        items = list(_section_texts(pages, clean))
    sp = _splitter(size, overlap)
    for sec, full, starts in items:
        for d in sp.create_documents([full]):
            s, t = d.metadata["start_index"], d.page_content
            p = _page_at(starts, s)
            rows.append({"text": t, "page": p, "page_end": _page_at(starts, s + len(t) - 1),
                         "section": sec or section_of(p), "clause": ""})
    return rows


def chunk_clause(pages, size=500, overlap=100, min_len=150):
    """구간 안에서 조항(제n조·관·부표·표 제목) 단위로 자르고, 긴 조항은 재귀 분할, 짧은 조각은 다음 조각과 합친다."""
    sp = _splitter(size, overlap)
    rows = []
    for sec, full, starts in _section_texts(pages, clean=True):
        heads = [m.start() for m in CLAUSE_HEAD.finditer(full)]
        bounds = sorted(set([0] + heads + [len(full)]))
        units = []
        for a, b in zip(bounds, bounds[1:]):
            seg = full[a:b]
            if seg.strip():
                title = seg.strip().split("\n", 1)[0][:60]
                units.append([a, seg, title if CLAUSE_HEAD.match(title) else ""])
        merged = []   # 짧은 조각(제목만 있는 관 제목 등)은 다음 조각 앞에 붙인다
        for u in units:
            if merged and len(merged[-1][1].strip()) < min_len and len(merged[-1][1]) + len(u[1]) <= size:
                merged[-1][1] += u[1]
                merged[-1][2] = merged[-1][2] or u[2]
            else:
                merged.append(u)
        for a, seg, title in merged:
            pieces = [(0, seg)] if len(seg.strip()) <= size else [(d.metadata["start_index"], d.page_content) for d in sp.create_documents([seg])]
            for off, t in pieces:
                t = t.strip()
                if not t:
                    continue
                s = a + off
                rows.append({"text": t, "page": _page_at(starts, s), "page_end": _page_at(starts, s + len(t) - 1),
                             "section": sec, "clause": title})
    return _merge_short(rows, size, min_len)


def _merge_short(rows, size, min_len):
    """150자 미만 청크는 같은 구간의 이웃(뒤 우선, 안 되면 앞)과 합친다 (대회: 150자 미만 불리)."""
    out = []
    i = 0
    while i < len(rows):
        r = dict(rows[i])
        while len(r["text"]) < min_len and i + 1 < len(rows) and rows[i + 1]["section"] == r["section"] \
                and len(r["text"]) + 1 + len(rows[i + 1]["text"]) <= size:
            i += 1
            r["text"] += "\n" + rows[i]["text"]
            r["page_end"] = rows[i]["page_end"]
            r["clause"] = r["clause"] or rows[i]["clause"]
        if len(r["text"]) < min_len and out and out[-1]["section"] == r["section"] and len(out[-1]["text"]) + 1 + len(r["text"]) <= size:
            out[-1]["text"] += "\n" + r["text"]
            out[-1]["page_end"] = r["page_end"]
        else:
            out.append(r)
        i += 1
    return out


# ---------- 대회식 채점 ----------
_WS = re.compile(r"\s+")


_NONWORD = re.compile(r"[\W_]+")


def bigrams(s):
    """대회 채점과 같게: NFKC 정규화 → 공백·문장부호 제거 → 글자 2-gram."""
    s = _NONWORD.sub("", unicodedata.normalize("NFKC", s))
    return [s[i:i + 2] for i in range(len(s) - 1)]


def coverage(evidence, passage):
    """근거 2-gram 중 passage에 든 비율 (중복 횟수까지 센다)."""
    from collections import Counter
    ev, ps = Counter(bigrams(evidence)), Counter(bigrams(passage))
    total = sum(ev.values())
    return sum(min(c, ps[g]) for g, c in ev.items()) / total if total else 0.0


def is_hit(item, passage_row, thr=0.7):
    if item.get("rider") and passage_row.get("section") != item["rider"]:
        return False
    return coverage(item["evidence"], passage_row["text"][:500]) >= thr   # 사이트도 500자까지만 봄


def score_ranked(item, ranked):
    """ranked: [{"text","section"}...] Top-5 → (rr, hit1, hit5, first_rank)."""
    for i, r in enumerate(ranked[:5], start=1):
        if is_hit(item, r):
            return 1 / i, int(i == 1), 1, i
    return 0.0, 0, 0, None


def detect_rider(question):
    """질문에 특약 이름이 있으면 그 구간 이름 (공백 무시, 가장 긴 이름 우선)."""
    q = _WS.sub("", question)
    for n in sorted(RIDER_NAMES, key=len, reverse=True):
        if _WS.sub("", n) in q:
            return n
    return None
