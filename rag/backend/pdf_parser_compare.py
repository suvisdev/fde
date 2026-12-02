"""policy.pdf에서 랜덤 10페이지(38·78쪽 포함)를 파서 3개로 Markdown 변환해 HTML 하나로 비교한다.

파서: pymupdf4llm (OCR 끔) / Docling (기본 파이프라인, OCR 끔, CPU) / MarkItDown
실행: venv\\Scripts\\python.exe rag\\backend\\pdf_parser_compare.py
"""
import base64
import json
import random
import time
from pathlib import Path

import pymupdf

BASE = Path(__file__).resolve().parent
PDF = BASE / "data" / "policy.pdf"
WORK = BASE / "work" / "pages"
OUT = BASE.parent / "frontend" / "pdf_parser_compare.html"

SEED = 20261128
N_PAGES = 10
MUST = [38, 78]  # 1부터 세는 쪽 번호


def pick_pages(total):
    rng = random.Random(SEED)
    rest = [p for p in range(1, total + 1) if p not in MUST]
    return sorted(MUST + rng.sample(rest, N_PAGES - len(MUST)))


def split_pages(src, pages):
    """한 쪽짜리 PDF 파일과 미리보기 이미지를 만든다. 세 파서가 같은 파일을 받는다."""
    WORK.mkdir(parents=True, exist_ok=True)
    files, images = {}, {}
    for p in pages:
        one = pymupdf.open()
        one.insert_pdf(src, from_page=p - 1, to_page=p - 1)
        path = WORK / f"p{p:03d}.pdf"
        one.save(path)
        one.close()
        files[p] = path
        pix = src[p - 1].get_pixmap(dpi=110)
        images[p] = "data:image/jpeg;base64," + base64.b64encode(pix.tobytes("jpeg", jpg_quality=80)).decode()
    return files, images


def make_parsers():
    """파서마다 (준비 시간, 변환 함수)를 돌려준다. 준비 = import + 모델 로딩."""
    parsers = {}

    t = time.perf_counter()
    import pymupdf4llm
    parsers["pymupdf4llm"] = (time.perf_counter() - t,
                              lambda f: pymupdf4llm.to_markdown(str(f), use_ocr=False, show_progress=False))

    t = time.perf_counter()
    from docling.datamodel.accelerator_options import AcceleratorDevice, AcceleratorOptions
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption
    opts = PdfPipelineOptions(do_ocr=False,
                              accelerator_options=AcceleratorOptions(device=AcceleratorDevice.CPU))
    conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
    conv.initialize_pipeline(InputFormat.PDF)  # 레이아웃·표 모델 로딩을 준비 시간에 넣는다
    parsers["Docling"] = (time.perf_counter() - t,
                          lambda f: conv.convert(f).document.export_to_markdown())

    t = time.perf_counter()
    from markitdown import MarkItDown
    md = MarkItDown()
    parsers["MarkItDown"] = (time.perf_counter() - t, lambda f: md.convert(str(f)).text_content)

    return parsers


def main():
    src = pymupdf.open(PDF)
    pages = pick_pages(src.page_count)
    print("페이지:", pages)
    files, images = split_pages(src, pages)

    parsers = make_parsers()
    results = {name: {} for name in parsers}
    for name, (_, fn) in parsers.items():
        fn(files[pages[0]])  # 예열 1번 (첫 호출의 지연 로딩을 시간에서 뺀다)
        for p in pages:
            t = time.perf_counter()
            try:
                text, err = fn(files[p]), None
            except Exception as e:  # 한 페이지 실패가 전체를 멈추지 않게
                text, err = "", f"{type(e).__name__}: {e}"
            sec = time.perf_counter() - t
            results[name][p] = {"md": text, "sec": round(sec, 3), "chars": len(text), "error": err}
            print(f"{name:12s} p{p:3d} {sec:6.2f}s {len(text):6d}자" + (f"  ERROR {err}" if err else ""))

    data = {
        "source": PDF.name,
        "total_pages": src.page_count,
        "seed": SEED,
        "pages": pages,
        "images": {str(p): images[p] for p in pages},
        "parsers": [
            {"name": n,
             "init_sec": round(parsers[n][0], 2),
             "total_sec": round(sum(r["sec"] for r in results[n].values()), 2),
             "total_chars": sum(r["chars"] for r in results[n].values()),
             "pages": {str(p): r for p, r in results[n].items()}}
            for n in parsers
        ],
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    html = TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    OUT.write_text(html, encoding="utf-8")
    print("저장:", OUT)


TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>PDF 파서 비교</title>
<script src="https://cdnjs.cloudflare.com/ajax/libs/marked/12.0.2/marked.min.js"></script>
<script src="https://cdnjs.cloudflare.com/ajax/libs/dompurify/3.1.6/purify.min.js"></script>
<style>
:root{--bg:#f6f7f9;--panel:#fff;--text:#1d2129;--muted:#667085;--line:#e3e6eb;--accent:#2f6fde;--code:#f2f4f7;--bad:#c4352b}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--accent:#6ea1ff;--code:#262a31;--bad:#ff7b6e}}
:root[data-theme="dark"]{--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--accent:#6ea1ff;--code:#262a31;--bad:#ff7b6e}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif}
header{position:sticky;top:0;z-index:5;background:var(--panel);border-bottom:1px solid var(--line);padding:10px 16px;display:flex;flex-wrap:wrap;gap:10px 18px;align-items:center}
h1{font-size:16px;margin:0}
.nav{display:flex;gap:6px;align-items:center}
button,input,select{font:inherit;color:var(--text);background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:4px 10px}
button{cursor:pointer}button:hover{border-color:var(--accent)}
input{width:70px}
.chips{display:flex;gap:4px;flex-wrap:wrap}
.chip{padding:2px 8px;border-radius:999px;border:1px solid var(--line);cursor:pointer;font-size:12px}
.chip.on{background:var(--accent);color:#fff;border-color:var(--accent)}
.meta{color:var(--muted);font-size:12px}
main{display:grid;grid-template-columns:minmax(300px,1fr) 3fr;gap:12px;padding:12px 16px;height:calc(100vh - 58px)}
.pane{background:var(--panel);border:1px solid var(--line);border-radius:8px;overflow:auto;min-height:0}
.img img{width:100%;display:block}
.cols{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;min-height:0}
.col{display:flex;flex-direction:column}
.col h2{font-size:14px;margin:0;padding:8px 12px;border-bottom:1px solid var(--line);position:sticky;top:0;background:var(--panel)}
.col h2 .meta{display:block;font-weight:normal}
.body{padding:10px 12px;overflow-wrap:anywhere}
.body table{border-collapse:collapse;font-size:12px;margin:6px 0}
.body td,.body th{border:1px solid var(--line);padding:2px 5px;vertical-align:top}
.body pre.raw{white-space:pre-wrap;font:12px/1.5 ui-monospace,Consolas,monospace;background:var(--code);padding:8px;border-radius:6px;margin:0}
.body h1,.body h2,.body h3{font-size:15px}
.err{color:var(--bad)}
.summary{font-size:12px;color:var(--muted)}
@media (max-width:900px){main{grid-template-columns:1fr;height:auto}.cols{grid-template-columns:1fr}.pane{max-height:80vh}}
</style>
</head>
<body>
<header>
  <h1>PDF 파서 비교</h1>
  <div class="nav">
    <button id="prev">◀ 이전</button>
    <input id="pageInput" type="number" title="쪽 번호">
    <button id="go">이동</button>
    <button id="next">다음 ▶</button>
  </div>
  <div class="chips" id="chips"></div>
  <label class="meta"><select id="mode"><option value="rendered">렌더링</option><option value="raw">Markdown 원문</option></select></label>
  <span class="summary" id="summary"></span>
</header>
<main>
  <div class="pane img"><img id="img" alt="원본 PDF 페이지"></div>
  <div class="cols" id="cols"></div>
</main>
<script>
const D = __DATA__;
let idx = 0;
const $ = id => document.getElementById(id);
const esc = s => s.replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));

$('summary').textContent = `${D.source} ${D.total_pages}쪽 중 ${D.pages.length}쪽 (seed ${D.seed}) · ` +
  D.parsers.map(p => `${p.name}: 준비 ${p.init_sec}s / 변환 합계 ${p.total_sec}s / ${p.total_chars.toLocaleString()}자`).join(' · ');

D.pages.forEach((p, i) => {
  const c = document.createElement('span');
  c.className = 'chip'; c.textContent = p; c.onclick = () => show(i);
  $('chips').appendChild(c);
});

function show(i) {
  idx = (i + D.pages.length) % D.pages.length;
  const p = String(D.pages[idx]);
  $('pageInput').value = p;
  $('img').src = D.images[p];
  [...$('chips').children].forEach((c, j) => c.classList.toggle('on', j === idx));
  const raw = $('mode').value === 'raw';
  $('cols').innerHTML = '';
  for (const parser of D.parsers) {
    const r = parser.pages[p];
    const col = document.createElement('div');
    col.className = 'pane col';
    const body = r.error ? `<p class="err">${esc(r.error)}</p>`
      : raw ? `<pre class="raw">${esc(r.md)}</pre>`
      : DOMPurify.sanitize(marked.parse(r.md));
    col.innerHTML = `<h2>${parser.name}<span class="meta">${r.sec.toFixed(2)}초 · ${r.chars.toLocaleString()}자</span></h2><div class="body">${body}</div>`;
    $('cols').appendChild(col);
  }
}
$('prev').onclick = () => show(idx - 1);
$('next').onclick = () => show(idx + 1);
$('mode').onchange = () => show(idx);
function go() {
  const i = D.pages.indexOf(Number($('pageInput').value));
  if (i >= 0) show(i); else alert('비교한 쪽: ' + D.pages.join(', '));
}
$('go').onclick = go;
$('pageInput').onkeydown = e => { if (e.key === 'Enter') go(); };
document.addEventListener('keydown', e => {
  if (e.target.tagName === 'INPUT') return;
  if (e.key === 'ArrowLeft') show(idx - 1);
  if (e.key === 'ArrowRight') show(idx + 1);
});
show(0);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
