"""compare/ 결과를 한 화면에서 보는 HTML을 만든다: 쪽마다 원본 PDF 그림 + 파서 6개 결과를 나란히.

실행: venv\\Scripts\\python.exe -X utf8 rag\\mine\\make_compare_html.py  → rag/mine/compare/compare.html
"""
import base64
import html
from pathlib import Path

import fitz

HERE = Path(__file__).resolve().parent
OUT = HERE / "compare"
PAGES = [8, 31, 200, 263, 265, 270, 287, 293]
LABEL = {8: "목차", 31: "안내문", 200: "조항 본문", 263: "재해분류표(설명)", 265: "장해분류표(설명)", 270: "장해분류표(큰 표)", 287: "장해분류표(큰 표)", 293: "치아질병 분류표"}
PARSERS = ["pymupdf", "pdfplumber", "pdfminer", "pymupdf4llm", "docling", "markitdown"]

times = {}
for line in (OUT / "_times.txt").read_text(encoding="utf-8").splitlines():
    name, rest = line.split("\t", 1)
    times[name] = rest.split("\t")[0]

mini = fitz.open(OUT / "_mini.pdf")


def page_png(i):
    pix = mini[i].get_pixmap(dpi=90)
    return base64.b64encode(pix.tobytes("png")).decode()


tabs, panes = [], []
for i, p in enumerate(PAGES):
    tabs.append(f'<button data-i="{i}"{" class=on" if i == 0 else ""}>{p}쪽 · {LABEL[p]}</button>')
    cols = [f'<div class="col orig"><h3>원본 PDF</h3><img src="data:image/png;base64,{page_png(i)}"></div>']
    for name in PARSERS:
        f = OUT / f"{name}_p{p}.txt"
        txt = f.read_text(encoding="utf-8") if f.exists() else "(결과 없음)"
        note = " · 모든 쪽이 첫 파일에 붙어 나옴" if name == "markitdown" else ""
        cols.append(f'<div class="col"><h3>{name} <small>{times.get(name, "")} · {len(txt)}자{note}</small></h3>'
                    f'<pre>{html.escape(txt) or "(빈 결과)"}</pre></div>')
    panes.append(f'<section data-i="{i}"{"" if i == 0 else " hidden"}><div class="grid">{"".join(cols)}</div></section>')

page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>파서 비교</title>
<style>
:root{{--bg:#fafaf8;--fg:#1d1d1b;--card:#fff;--line:#dedcd5;--mut:#77756e;--acc:#2f5fd0}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1b1b1a;--fg:#e8e6e1;--card:#252523;--line:#3a3936;--mut:#9c9a93;--acc:#7da2ff}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.5 system-ui,"Malgun Gothic",sans-serif}}
header{{padding:16px;position:sticky;top:0;background:var(--bg);border-bottom:1px solid var(--line);z-index:1}}
h1{{font-size:18px;margin:0 0 4px}} header p{{margin:0 0 10px;color:var(--mut)}}
nav button{{font:inherit;padding:6px 12px;margin:0 6px 6px 0;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;cursor:pointer}}
nav button.on{{border-color:var(--acc);color:var(--acc);font-weight:600}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(420px,1fr));gap:12px;padding:16px}}
.col{{background:var(--card);border:1px solid var(--line);border-radius:8px;display:flex;flex-direction:column;min-width:0}}
h3{{font-size:14px;margin:0;padding:8px 10px;border-bottom:1px solid var(--line)}} small{{color:var(--mut);font-weight:400}}
pre{{margin:0;padding:10px;white-space:pre-wrap;word-break:break-all;font:12.5px/1.55 ui-monospace,Consolas,"D2Coding",monospace;max-height:70vh;overflow:auto}}
.orig img{{width:100%;background:#fff}}
@media (max-width:480px){{.grid{{grid-template-columns:1fr;padding:16px 8px}}}}
</style></head><body>
<header><h1>파서 6개 비교 (policy.pdf {len(PAGES)}쪽)</h1>
<p>기준: ① 표 구조 ② 문장 순서 ③ 이상한 공백·기호 ④ 속도. 시간은 {len(PAGES)}쪽 전체 기준 (pymupdf4llm·docling은 OCR이 켜진 채라 느림).</p>
<nav>{"".join(tabs)}</nav></header>
{"".join(panes)}
<script>
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{{
  document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x===b));
  document.querySelectorAll('section').forEach(s=>s.hidden=s.dataset.i!==b.dataset.i);
}});
</script></body></html>"""
(OUT / "compare.html").write_text(page, encoding="utf-8")
print(OUT / "compare.html")
