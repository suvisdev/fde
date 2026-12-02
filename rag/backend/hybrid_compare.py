"""test_questions.json 질문마다 Vector / BM25 / Hybrid(RRF) Top-5를 비교해 ../frontend/hybrid_compare.html로 저장.

실행: venv\\Scripts\\python.exe rag\\backend\\hybrid_compare.py
"""
import json
from pathlib import Path

from search import bm25_search, hybrid_search, tokenize, vector_search

BASE = Path(__file__).resolve().parent
QUESTIONS = BASE / "test_questions.json"
OUT = BASE.parent / "frontend" / "hybrid_compare.html"
K = 5
METHODS = [("Vector", vector_search), ("BM25", bm25_search), ("Hybrid", hybrid_search)]


def main():
    qs = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    data = []
    for q in qs:
        res = {name: fn(q["question"], K) for name, fn in METHODS}
        data.append({**q, "tokens": tokenize(q["question"]), "results": res})
        print(q["id"], {n: [r["chunk_id"][-2:] for r in rs] for n, rs in res.items()})
    html = TEMPLATE.replace("__DATA__", json.dumps(data, ensure_ascii=False).replace("</", "<\\/"))
    OUT.write_text(html, encoding="utf-8")
    print("저장:", OUT)


TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>하이브리드 검색 비교</title>
<style>
:root{--bg:#f6f7f9;--panel:#fff;--text:#1d2129;--muted:#667085;--line:#e3e6eb;--accent:#2f6fde;--bm:#e8590c;--bmbg:#fff4e6;--chip:#eef3fd;
  --c0:#dbeafe;--c1:#dcfce7;--c2:#f3e8ff;--c3:#fef9c3;--c4:#fce7f3;--c5:#e0f2fe;--c6:#ede9fe;--c7:#ecfccb}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--accent:#6ea1ff;--bm:#ff922b;--bmbg:#3a2412;--chip:#24324a;
  --c0:#1e3a5f;--c1:#14432a;--c2:#3b2556;--c3:#4a4212;--c4:#4c1d3a;--c5:#0c3b52;--c6:#2e2756;--c7:#2f4113}}
:root[data-theme="dark"]{--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--accent:#6ea1ff;--bm:#ff922b;--bmbg:#3a2412;--chip:#24324a;
  --c0:#1e3a5f;--c1:#14432a;--c2:#3b2556;--c3:#4a4212;--c4:#4c1d3a;--c5:#0c3b52;--c6:#2e2756;--c7:#2f4113}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif}
.wrap{padding:16px;max-width:1500px;margin:0 auto}
h1{font-size:18px;margin:0 0 4px}
.muted{color:var(--muted);font-size:12px}
.legend{display:flex;flex-wrap:wrap;gap:12px;margin:8px 0 12px;font-size:12px;align-items:center}
.sw{display:inline-block;width:14px;height:14px;border-radius:3px;vertical-align:-2px;margin-right:4px}
.qnav{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px}
.qnav button{font:inherit;font-size:12px;padding:4px 10px;border:1px solid var(--line);border-radius:999px;background:var(--panel);color:var(--text);cursor:pointer}
.qnav button.on{background:var(--accent);border-color:var(--accent);color:#fff}
.qnav button.out{border-style:dashed}
.q{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px}
.q h2{font-size:16px;margin:0}
.tok span{display:inline-block;background:var(--chip);border-radius:4px;padding:0 6px;margin:2px 2px 0 0;font-size:12px}
.cols{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-top:10px}
.col h3{font-size:14px;margin:0 0 6px}
.card{border:1px solid var(--line);border-radius:6px;margin-bottom:8px;overflow:hidden}
.card.bmonly{border:2px solid var(--bm);background:var(--bmbg)}
.card .meta{display:flex;flex-wrap:wrap;gap:5px;padding:5px 8px;font-size:11.5px;border-bottom:1px solid var(--line)}
.meta span{background:rgba(127,127,127,.15);border-radius:4px;padding:0 6px}
.meta .rank{background:var(--accent);color:#fff;font-weight:600}
.meta .tag{background:var(--bm);color:#fff;font-weight:600}
.meta .note{background:transparent;border:1px dashed var(--muted)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:0;padding:6px 8px;font:12px/1.55 ui-monospace,Consolas,"Malgun Gothic",monospace;max-height:9.5em;overflow:auto}
.empty{color:var(--muted);font-size:13px;padding:8px 0}
table{border-collapse:collapse;font-size:12px;background:var(--panel);margin-bottom:14px;width:100%}
th,td{border:1px solid var(--line);padding:4px 8px;text-align:left;vertical-align:top}
td.num{text-align:center}
@media (max-width:900px){.cols{grid-template-columns:1fr}}
</style>
</head>
<body>
<div class="wrap">
  <h1>Vector · BM25 · Hybrid(RRF) Top-5 비교</h1>
  <div class="muted">policy.pdf 36~45쪽 66개 청크 · Vector = e5-small 코사인 유사도 · BM25 = BM25Okapi + kiwipiepy 내용어 (점수 0은 제외) · Hybrid = 각 Top-20을 RRF(k=60)로 합침</div>
  <div class="legend">
    <span><i class="sw" style="background:var(--c0)"></i><i class="sw" style="background:var(--c1)"></i><i class="sw" style="background:var(--c2)"></i>여러 방식에 함께 나온 청크 (같은 청크 = 같은 색)</span>
    <span><i class="sw" style="background:var(--bmbg);border:2px solid var(--bm)"></i>BM25에만 나온 청크</span>
    <span class="muted">Hybrid 열의 "벡터 Top-5 밖" = BM25 덕분에 올라온 청크</span>
  </div>
  <table id="sum"></table>
  <div class="qnav" id="qnav"></div>
  <div id="view"></div>
</div>
<script>
const D = __DATA__;
const M = ['Vector', 'BM25', 'Hybrid'];
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const top1 = rs => rs.length ? `${rs[0].page}쪽 ${esc((rs[0].clause || '(조항 없음)').split(' ')[0])}` : '없음';
const ids = (q, m) => q.results[m].map(r => r.chunk_id);

$('sum').innerHTML = '<tr><th>질문</th><th>Vector 1위</th><th>BM25 1위</th><th>Hybrid 1위</th><th>Vector∩BM25 (Top-5)</th><th>BM25에만</th></tr>' +
  D.map((q, i) => {
    const v = ids(q, 'Vector'), b = ids(q, 'BM25'), h = ids(q, 'Hybrid');
    const both = v.filter(c => b.includes(c)).length;
    const bmOnly = b.filter(c => !v.includes(c) && !h.includes(c)).length;
    return `<tr><td><a href="#" data-i="${i}">${q.id}</a> ${esc(q.question)}${q.in_policy ? '' : ' <span class="muted">(약관 밖)</span>'}</td>` +
      M.map(m => `<td>${top1(q.results[m])}</td>`).join('') + `<td class="num">${both}</td><td class="num">${bmOnly}</td></tr>`;
  }).join('');
$('sum').querySelectorAll('a').forEach(a => a.onclick = e => { e.preventDefault(); show(+a.dataset.i); });

$('qnav').innerHTML = D.map((q, i) => `<button class="${q.in_policy ? '' : 'out'}" data-i="${i}">${q.id}</button>`).join('');
$('qnav').querySelectorAll('button').forEach(b => b.onclick = () => show(+b.dataset.i));

function show(i) {
  const q = D[i];
  $('qnav').querySelectorAll('button').forEach((b, j) => b.classList.toggle('on', j === i));
  const inM = {};
  M.forEach(m => q.results[m].forEach(r => (inM[r.chunk_id] ??= new Set()).add(m)));
  const color = {}; let n = 0;
  Object.keys(inM).forEach(c => { if (inM[c].size > 1) color[c] = `var(--c${n++ % 8})`; });
  const vIds = ids(q, 'Vector');
  const col = m => {
    const rs = q.results[m];
    if (!rs.length) return `<div class="empty">결과 없음 (질문의 내용어가 어떤 청크에도 없음)</div>`;
    return rs.map((r, k) => {
      const bmOnly = m === 'BM25' && inM[r.chunk_id].size === 1;
      const style = color[r.chunk_id] ? ` style="background:${color[r.chunk_id]}"` : '';
      const tags = (bmOnly ? '<span class="tag">BM25에만</span>' : '') +
        (m === 'Hybrid' && !vIds.includes(r.chunk_id) ? '<span class="note">벡터 Top-5 밖</span>' : '') +
        (inM[r.chunk_id].size > 1 ? `<span class="note">${[...inM[r.chunk_id]].join('·')}</span>` : '');
      const sc = m === 'Vector' ? r.score.toFixed(4) : m === 'BM25' ? r.score.toFixed(2) : r.score.toFixed(5);
      return `<div class="card ${bmOnly ? 'bmonly' : ''}"${style}><div class="meta"><span class="rank">${k + 1}</span><span>${sc}</span><span>${r.page}쪽</span><span>${esc(r.clause || '(조항 없음)')}</span><span>${r.chunk_id}</span>${tags}</div><pre>${esc(r.text)}</pre></div>`;
    }).join('');
  };
  $('view').innerHTML = `<div class="q"><h2>${q.id}. ${esc(q.question)} ${q.in_policy ? '' : '<span class="muted">· 약관에 없는 질문</span>'}</h2>
    <div class="tok muted">BM25 토큰: ${q.tokens.map(t => `<span>${esc(t)}</span>`).join('') || '(없음)'}</div>
    <div class="cols">${M.map(m => `<div class="col"><h3>${m} <span class="muted">${m === 'Vector' ? '코사인 유사도' : m === 'BM25' ? 'BM25 점수' : 'RRF 점수'}</span></h3>${col(m)}</div>`).join('')}</div></div>`;
}
show(0);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
