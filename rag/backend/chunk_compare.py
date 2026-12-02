"""청킹 방식 비교 (policy.pdf 36~45쪽, Docling 파싱 결과 md/p036.md ~ p045.md).

1. p038.md를 3가지로 청킹: 고정 길이(200자/40자 겹침) / 재귀 분할(RecursiveCharacterTextSplitter 200/40) / 문서 구조(줄 맨 앞 '제n조')
2. LLM 없이 규칙으로 메타데이터: page, section(관, PDF 목차 + 본문 '제n관' 제목), clause(정규식), 글자 수
3. ../frontend/chunk_compare.html 하나로 저장
4. 36~45쪽 전체를 조 단위로 자른 뒤 조 안에서 고정 길이(200/40)로 나눠 chunks.jsonl 저장

먼저 parse_pages.py로 md를 만든 뒤 실행: venv\\Scripts\\python.exe rag\\backend\\chunk_compare.py
"""
import base64
import json
import re
from bisect import bisect_right
from pathlib import Path

import pymupdf
from langchain_text_splitters import RecursiveCharacterTextSplitter

BASE = Path(__file__).resolve().parent
PDF = BASE / "data" / "policy.pdf"
MD_DIR = BASE / "md"
OUT_HTML = BASE.parent / "frontend" / "chunk_compare.html"
OUT_JSONL = BASE / "chunks.jsonl"
PAGES = range(36, 46)
TARGET = 38
SIZE, OVERLAP = 200, 40

# 줄 맨 앞(마크다운 제목 기호 허용)의 '제n조' / '제n조의m' + 제목. '제3조에 따라'처럼 조사 붙은 본문은 제외.
CLAUSE_RE = re.compile(r"^(?:#+\s*)?(제\d+조(?:의\d+)?)(?=[\s(\[“\"]|$)\s*(.*)$", re.M)
SECTION_RE = re.compile(r"^(?:#+\s*)?(제\d+관)\s+(.*)$", re.M)


# ---------- 메타데이터 규칙 ----------
def pdf_toc_sections(doc):
    """PDF 목차(북마크)에서 (시작 쪽, 제목). 이 PDF는 제목이 UTF-16 hex라 xref에서 직접 읽는다."""
    out = []
    for lv, title, page, dest in doc.get_toc(simple=False):
        m = re.search(r"/Title<([0-9A-Fa-f]+)>", doc.xref_object(dest["xref"], compressed=True))
        if m:
            raw = bytes.fromhex(m.group(1))
            title = raw[2:].decode("utf-16-be") if raw[:2] == b"\xfe\xff" else raw.decode("cp949", "replace")
        out.append((page, title.strip()))
    return out


def section_for_page(toc, page):
    """그 쪽이 시작될 때 적용 중인 목차 항목."""
    cur = ""
    for p, t in toc:
        if p <= page:
            cur = t
    return cur


class Marks:
    """텍스트 안 위치(offset) → 그 위치에 적용되는 값. 제목이 나온 자리부터 다음 제목 전까지."""

    def __init__(self, items, initial=""):
        self.pos = [o for o, _ in items]
        self.val = [v for _, v in items]
        self.initial = initial

    def at(self, offset):
        i = bisect_right(self.pos, offset) - 1
        return self.val[i] if i >= 0 else self.initial

    def between(self, start, end):
        vals = [self.at(start)] + [v for o, v in zip(self.pos, self.val) if start < o < end]
        return list(dict.fromkeys(v for v in vals if v))


def clause_marks(text):
    return [(m.start(), f"{m.group(1)} {m.group(2)}".strip()) for m in CLAUSE_RE.finditer(text)]


def section_marks(text):
    return [(m.start(), f"{m.group(1)} {m.group(2)}".strip()) for m in SECTION_RE.finditer(text)]


# ---------- 청킹 3가지 (모두 (start, text) 목록) ----------
def chunk_fixed(text, size=SIZE, overlap=OVERLAP):
    step = size - overlap
    out = []
    for s in range(0, len(text), step):
        out.append((s, text[s:s + size]))
        if s + size >= len(text):
            break
    return out


def chunk_recursive(text):
    sp = RecursiveCharacterTextSplitter(chunk_size=SIZE, chunk_overlap=OVERLAP, add_start_index=True)
    return [(d.metadata["start_index"], d.page_content) for d in sp.create_documents([text])]


def chunk_structure(text):
    cuts = [m.start() for m in CLAUSE_RE.finditer(text)]
    if not cuts or cuts[0] != 0:
        cuts = [0] + cuts
    cuts.append(len(text))
    return [(a, text[a:b].strip()) for a, b in zip(cuts, cuts[1:]) if text[a:b].strip()]


def with_meta(chunks, page, clauses, sections):
    rows, prev_end = [], 0
    for start, t in chunks:
        end = start + len(t)
        rows.append({
            "page": page,
            "section": sections.at(start),
            "clause": clauses.at(start),
            "clauses_covered": clauses.between(start, end),  # 청크가 걸친 조항 (경계를 넘는지 보려고)
            "chars": len(t),
            "overlap": max(0, min(prev_end - start, len(t))),  # 앞 청크와 겹친 글자 수
            "text": t,
        })
        prev_end = end
    return rows


# ---------- 4. 전체 36~45쪽 → chunks.jsonl ----------
def build_jsonl(texts, toc):
    # 쪽을 이어 붙이고, 각 쪽이 시작하는 위치를 기억한다
    full, page_starts = "", []
    for p in PAGES:
        page_starts.append((len(full), p))
        full += texts[p].rstrip("\n") + "\n\n"
    page_at = Marks(page_starts)

    # section: 첫 쪽은 목차 값으로 시작, 본문에 '제n관' 제목이 있으면 그 자리부터 바뀜.
    # 목차상 관이 바뀌는 쪽인데 본문에서 제목을 못 찾으면 그 쪽 시작부터 바꿈.
    in_text = section_marks(full)
    found = {t.split()[0] for _, t in in_text}
    sec_items = [(0, section_for_page(toc, PAGES[0]))] + in_text
    for o, p in page_starts[1:]:
        t = section_for_page(toc, p)
        if t != section_for_page(toc, p - 1) and t.split()[0] not in found:
            sec_items.append((o, t))
    sections = Marks(sorted(sec_items))

    # 자르는 곳: '제n조' 제목과 '제n관' 제목. 관 제목 줄은 section으로만 쓰고 본문에서는 뺀다.
    cuts = sorted({0, len(full)} | {m.start() for m in CLAUSE_RE.finditer(full)} | {m.start() for m in SECTION_RE.finditer(full)})
    rows = []
    for a, b in zip(cuts, cuts[1:]):
        seg = full[a:b]
        sm = SECTION_RE.match(seg)
        if sm:
            seg_start = a + sm.end()
            seg = full[seg_start:b]
        else:
            seg_start = a
        cm = CLAUSE_RE.match(full, a)
        clause = f"{cm.group(1)} {cm.group(2)}".strip() if cm and cm.start() == a else ""  # 조 제목으로 시작하지 않으면 모름
        lead = len(seg) - len(seg.lstrip())
        seg = seg.strip()
        if not seg:
            continue
        for off, t in chunk_fixed(seg):
            s = seg_start + lead + off
            rows.append({
                "chunk_id": f"policy-{len(rows) + 1:04d}",
                "text": t,
                "page": page_at.at(s),
                "page_end": page_at.at(s + len(t) - 1),
                "section": sections.at(s),
                "clause": clause,
                "chars": len(t),
            })
    with OUT_JSONL.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return rows


def summarize(rows):
    n = len(rows)
    lens = [r["chars"] for r in rows]
    return {
        "count": n,
        "avg": round(sum(lens) / n, 1) if n else 0,
        "min": min(lens) if n else 0,
        "max": max(lens) if n else 0,
        "cross": sum(1 for r in rows if len(r["clauses_covered"]) > 1),
    }


def main():
    texts = {p: (MD_DIR / f"p{p:03d}.md").read_text(encoding="utf-8") for p in PAGES}
    doc = pymupdf.open(PDF)
    toc = pdf_toc_sections(doc)

    # 1~2. p038 세 방식
    text = texts[TARGET]
    clauses = Marks(clause_marks(text))  # p038은 '제2조의4' 제목으로 시작
    sections = Marks(section_marks(text), initial=section_for_page(toc, TARGET))
    methods = [
        ("고정 길이", f"{SIZE}자씩, {OVERLAP}자 겹침. 글자 수만 보고 자름", chunk_fixed(text)),
        ("재귀 분할", f"RecursiveCharacterTextSplitter {SIZE}/{OVERLAP}. 문단→줄→공백 순으로 자를 곳을 찾음", chunk_recursive(text)),
        ("문서 구조", "줄 맨 앞 '제n조'에서 자름. 길이 제한 없음", chunk_structure(text)),
    ]
    result = []
    for name, desc, ch in methods:
        rows = with_meta(ch, TARGET, clauses, sections)
        result.append({"name": name, "desc": desc, "chunks": rows, "summary": summarize(rows)})
        print(name, result[-1]["summary"])

    # 4. 전체 jsonl
    jrows = build_jsonl(texts, toc)
    print(f"chunks.jsonl {len(jrows)}개, clause 빈 청크 {sum(1 for r in jrows if not r['clause'])}개")

    pix = doc[TARGET - 1].get_pixmap(dpi=110)
    data = {
        "page": TARGET,
        "image": "data:image/jpeg;base64," + base64.b64encode(pix.tobytes("jpeg", jpg_quality=80)).decode(),
        "md": text,
        "methods": result,
        "jsonl": {
            "count": len(jrows),
            "avg": round(sum(r["chars"] for r in jrows) / len(jrows), 1),
            "no_clause": sum(1 for r in jrows if not r["clause"]),
            "sample": jrows[:3],
        },
        "toc_used": [t for p, t in toc if 32 <= p <= 45],
    }
    OUT_HTML.write_text(TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/")), encoding="utf-8")
    print("저장:", OUT_HTML, OUT_JSONL)


TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>청킹 방식 비교</title>
<style>
:root{--bg:#f6f7f9;--panel:#fff;--text:#1d2129;--muted:#667085;--line:#e3e6eb;--accent:#2f6fde;--ov:#fff1c2;--chip:#eef3fd;--warn:#b54708}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--accent:#6ea1ff;--ov:#4a3d12;--chip:#24324a;--warn:#f79009}}
:root[data-theme="dark"]{--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--accent:#6ea1ff;--ov:#4a3d12;--chip:#24324a;--warn:#f79009}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif}
.wrap{padding:16px}
h1{font-size:18px;margin:0 0 4px}
.muted{color:var(--muted);font-size:12px}
table.sum{border-collapse:collapse;margin:12px 0;background:var(--panel);font-size:13px}
table.sum th,table.sum td{border:1px solid var(--line);padding:6px 12px;text-align:right}
table.sum th:first-child,table.sum td:first-child{text-align:left}
.grid{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;align-items:start}
.pane{background:var(--panel);border:1px solid var(--line);border-radius:8px;max-height:calc(100vh - 230px);overflow:auto}
.pane h2{font-size:14px;margin:0;padding:8px 12px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--panel);z-index:1}
.pane h2 .muted{display:block;font-weight:normal}
.tabs{display:flex;gap:4px;padding:8px 12px 0}
.tabs button{font:inherit;font-size:12px;border:1px solid var(--line);background:var(--panel);color:var(--text);border-radius:6px;padding:2px 8px;cursor:pointer}
.tabs button.on{background:var(--accent);color:#fff;border-color:var(--accent)}
.src img{width:100%;display:block}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font:12px/1.6 ui-monospace,Consolas,"Malgun Gothic",monospace;margin:0}
.src pre{padding:10px 12px}
.chunk{margin:10px;border:1px solid var(--line);border-radius:6px}
.chunk .meta{display:flex;flex-wrap:wrap;gap:4px;padding:6px 8px;border-bottom:1px solid var(--line);font-size:11px}
.chunk .meta span{background:var(--chip);border-radius:4px;padding:1px 6px}
.chunk .meta .cross{color:var(--warn);background:transparent;border:1px solid var(--warn)}
.chunk pre{padding:8px}
mark{background:var(--ov);color:inherit}
.jsonl{margin-top:16px;background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px}
.jsonl pre{background:var(--bg);padding:8px;border-radius:6px}
@media (max-width:1000px){.grid{grid-template-columns:1fr}.pane{max-height:70vh}}
</style>
</head>
<body>
<div class="wrap">
  <h1>청킹 방식 비교: policy.pdf <span id="pg"></span>쪽</h1>
  <div class="muted">Docling 파싱 결과(md)로 청킹. 메타데이터는 LLM 없이 규칙으로: page · section(관: PDF 목차 + 본문 '제n관' 제목) · clause(줄 맨 앞 '제n조' 정규식) · 글자 수. <mark>노란 부분</mark> = 앞 청크와 겹친 글자.</div>
  <table class="sum" id="sum"></table>
  <div class="grid" id="grid">
    <div class="pane src">
      <h2>원문 페이지<span class="muted" id="srcmeta"></span></h2>
      <div class="tabs"><button class="on" data-v="img">PDF 이미지</button><button data-v="md">Docling md</button></div>
      <div id="srcbody"></div>
    </div>
  </div>
  <div class="jsonl" id="jsonl"></div>
</div>
<script>
const D = __DATA__;
const $ = id => document.getElementById(id);
const esc = s => s.replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
$('pg').textContent = D.page;
$('srcmeta').textContent = `md ${D.md.length.toLocaleString()}자`;

$('sum').innerHTML = '<tr><th>방식</th><th>청크 수</th><th>평균 길이</th><th>최소</th><th>최대</th><th>조항 경계를 넘는 청크</th></tr>' +
  D.methods.map(m => `<tr><td>${m.name}</td><td>${m.summary.count}</td><td>${m.summary.avg}자</td><td>${m.summary.min}</td><td>${m.summary.max}</td><td>${m.summary.cross}</td></tr>`).join('');

function src(v) {
  $('srcbody').innerHTML = v === 'img' ? `<img src="${D.image}" alt="원본 ${D.page}쪽">` : `<pre>${esc(D.md)}</pre>`;
  document.querySelectorAll('.tabs button').forEach(b => b.classList.toggle('on', b.dataset.v === v));
}
document.querySelectorAll('.tabs button').forEach(b => b.onclick = () => src(b.dataset.v));
src('img');

for (const m of D.methods) {
  const col = document.createElement('div');
  col.className = 'pane';
  col.innerHTML = `<h2>${m.name} · ${m.summary.count}개<span class="muted">${esc(m.desc)}</span></h2>` +
    m.chunks.map((c, i) => {
      const ov = c.overlap ? `<mark>${esc(c.text.slice(0, c.overlap))}</mark>` : '';
      const cross = c.clauses_covered.length > 1 ? `<span class="cross">조항 ${c.clauses_covered.length}개에 걸침</span>` : '';
      return `<div class="chunk"><div class="meta"><span>#${i + 1}</span><span>page ${c.page}</span><span>${esc(c.section || '(section 없음)')}</span><span>${esc(c.clause || '(clause 없음)')}</span><span>${c.chars}자</span>${cross}</div><pre>${ov}${esc(c.text.slice(c.overlap))}</pre></div>`;
    }).join('');
  $('grid').appendChild(col);
}

const J = D.jsonl;
$('jsonl').innerHTML = `<h2 style="font-size:14px;margin:0 0 6px">chunks.jsonl (36~45쪽 전체: 조 단위로 자른 뒤 조 안에서 200자/40자 겹침)</h2>
  <div class="muted">청크 ${J.count}개 · 평균 ${J.avg}자 · clause를 알 수 없어 비운 청크 ${J.no_clause}개 · 사용한 목차 항목: ${D.toc_used.map(esc).join(' / ')}</div>
  <p class="muted">처음 3줄:</p><pre>${esc(J.sample.map(r => JSON.stringify(r, null, 0)).join('\n'))}</pre>`;
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
