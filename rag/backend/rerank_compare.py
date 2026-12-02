"""test_questions.json 질문마다 Vector / Hybrid / Hybrid+Rerank 세 전략을 비교해 ../frontend/rerank_compare.html로 저장.

- 질문당 평균 검색 시간 (모델을 미리 올린 뒤, 질문마다 REPEAT번 재서 평균)
- 질문마다 세 전략 Top-5 + 순위 변화 (Hybrid는 Vector 순위 대비, Rerank는 Hybrid 순위 대비)
- 리랭커 1위 점수 분포 그래프
실행: venv\\Scripts\\python.exe rag\\backend\\rerank_compare.py
"""
import json
import time
from pathlib import Path

from search import CANDIDATES, hybrid_search, retrieve, vector_search

BASE = Path(__file__).resolve().parent
QUESTIONS = BASE / "test_questions.json"
OUT = BASE.parent / "frontend" / "rerank_compare.html"
K = 5
REPEAT = 3
STRATS = [("Vector", vector_search), ("Hybrid", hybrid_search), ("Rerank", retrieve)]


def timed(fn, q):
    t = time.perf_counter()
    for _ in range(REPEAT):
        res = fn(q, K)
    return res, (time.perf_counter() - t) / REPEAT * 1000


def main():
    qs = json.loads(QUESTIONS.read_text(encoding="utf-8"))
    for _, fn in STRATS:  # 모델·인덱스 미리 올리기 (첫 로딩 시간은 빼고 잰다)
        fn("준비", 1)
    data, times = [], {n: [] for n, _ in STRATS}
    for q in qs:
        text = q["question"]
        res = {}
        for name, fn in STRATS:
            res[name], ms = timed(fn, text)
            times[name].append(ms)
        # 순위 비교용: 각 전략의 후보 20개 전체 순위
        v20 = [r["chunk_id"] for r in vector_search(text, CANDIDATES)]
        h20 = hybrid_search(text, CANDIDATES)
        r20 = retrieve(text, CANDIDATES)
        data.append({**q, "results": res, "vrank": v20, "hrank": [r["chunk_id"] for r in h20],
                     "all": [{"chunk_id": r["chunk_id"], "page": r["page"], "clause": r["clause"], "score": r["score"]} for r in r20],
                     "ms": {n: round(times[n][-1], 1) for n in times}})
        print(q["id"], {n: [r["chunk_id"][-2:] for r in rs] for n, rs in res.items()}, "top1", res["Rerank"][0]["score"])
    avg = {n: round(sum(v) / len(v), 1) for n, v in times.items()}
    print("평균 ms", avg)
    payload = {"q": data, "avg": avg, "repeat": REPEAT}
    html = TEMPLATE.replace("__DATA__", json.dumps(payload, ensure_ascii=False).replace("</", "<\\/"))
    OUT.write_text(html, encoding="utf-8")
    print("저장:", OUT)


TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>리랭킹 비교</title>
<style>
:root{--bg:#f6f7f9;--panel:#fff;--text:#1d2129;--muted:#667085;--line:#e3e6eb;--grid:#eceef2;--accent:#2f6fde;
  --s1:#257de0;--s2:#f47230;--up:#0a7a2f;--down:#c0362c;--new:#7a4cc2;--hit:#fff4d6}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--grid:#272a30;--accent:#6ea1ff;
  --s1:#338ced;--s2:#e76624;--up:#4cc674;--down:#ff7b6e;--new:#b394ff;--hit:#3a3218}}
:root[data-theme="dark"]{--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--grid:#272a30;--accent:#6ea1ff;
  --s1:#338ced;--s2:#e76624;--up:#4cc674;--down:#ff7b6e;--new:#b394ff;--hit:#3a3218}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.55 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif}
.wrap{padding:16px;max-width:1500px;margin:0 auto}
h1{font-size:18px;margin:0 0 4px} h2{font-size:15px;margin:0 0 8px}
.muted{color:var(--muted);font-size:12px}
.grid2{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.4fr);gap:12px;margin:12px 0}
.box{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px;min-width:0}
.tiles{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.tile{border:1px solid var(--line);border-radius:6px;padding:8px 10px}
.tile b{display:block;font-size:22px;font-variant-numeric:tabular-nums}
.tbar{height:6px;background:var(--grid);border-radius:3px;margin-top:6px;overflow:hidden}.tbar i{display:block;height:100%;background:var(--s1);border-radius:3px}
table{border-collapse:collapse;font-size:12px;width:100%}
th,td{border-bottom:1px solid var(--line);padding:4px 6px;text-align:left;vertical-align:top}
td.n{text-align:right;font-variant-numeric:tabular-nums}
svg text{fill:var(--muted);font-size:11px}
.qnav{display:flex;flex-wrap:wrap;gap:6px;margin:4px 0 10px}
.qnav button{font:inherit;font-size:12px;padding:4px 10px;border:1px solid var(--line);border-radius:999px;background:var(--panel);color:var(--text);cursor:pointer}
.qnav button.on{background:var(--accent);border-color:var(--accent);color:#fff}
.qnav button.out{border-style:dashed}
.cols{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px;margin-top:10px}
.col h3{font-size:14px;margin:0 0 6px}
.card{border:1px solid var(--line);border-radius:6px;margin-bottom:8px;overflow:hidden}
.card.hl{background:var(--hit)}
.meta{display:flex;flex-wrap:wrap;gap:5px;padding:5px 8px;font-size:11.5px;border-bottom:1px solid var(--line);align-items:center}
.meta span{background:rgba(127,127,127,.14);border-radius:4px;padding:0 6px}
.meta .rank{background:var(--accent);color:#fff;font-weight:600}
.meta .up{color:var(--up);font-weight:700;background:transparent}
.meta .down{color:var(--down);font-weight:700;background:transparent}
.meta .new{color:var(--new);font-weight:700;background:transparent;border:1px dashed var(--new)}
.meta .same{color:var(--muted);background:transparent}
pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:0;padding:6px 8px;font:12px/1.55 ui-monospace,Consolas,"Malgun Gothic",monospace;max-height:9em;overflow:auto}
details{margin-top:10px} summary{cursor:pointer;font-size:13px}
.tip{position:fixed;pointer-events:none;background:var(--panel);border:1px solid var(--line);border-radius:6px;padding:6px 8px;font-size:12px;box-shadow:0 4px 14px rgba(0,0,0,.15);display:none;max-width:320px;z-index:9}
.legend{display:flex;gap:14px;font-size:12px;margin-top:4px}
.dot{display:inline-block;width:10px;height:10px;border-radius:50%;vertical-align:-1px;margin-right:4px}
@media (max-width:900px){.grid2,.cols{grid-template-columns:1fr}.tiles{grid-template-columns:1fr}}
</style>
</head>
<body>
<div class="wrap">
  <h1>Vector · Hybrid · Hybrid+Rerank 비교</h1>
  <div class="muted">policy.pdf 36~45쪽 66개 청크 · Vector = e5-small 코사인 · Hybrid = BM25 Top-20 + Vector Top-20 RRF(k=60) · Rerank = Hybrid 후보 20개를 cross-encoder/mmarco-mMiniLMv2-L12-H384-v1(CPU)로 다시 채점 → Top-5</div>

  <div class="grid2">
    <div class="box">
      <h2>질문당 평균 검색 시간</h2>
      <div class="tiles" id="tiles"></div>
      <div class="muted" style="margin-top:8px" id="tnote"></div>
    </div>
    <div class="box">
      <h2>리랭커 1위 점수 분포</h2>
      <div class="legend"><span><i class="dot" style="background:var(--s1)"></i>약관 안 질문</span><span><i class="dot" style="border:2px solid var(--s2)"></i>약관 밖 질문</span></div>
      <div id="chart"></div>
      <div class="muted">리랭커 점수 = 로짓 (0보다 크면 "관련 있음" 쪽, 범위 제한 없음). 점에 마우스를 올리면 1위 청크가 보입니다.</div>
    </div>
  </div>

  <div class="box" style="margin-bottom:12px">
    <h2>질문별 요약</h2>
    <table id="sum"></table>
  </div>

  <div class="box">
    <div class="qnav" id="qnav"></div>
    <div id="view"></div>
  </div>
</div>
<div class="tip" id="tip"></div>
<script>
const P = __DATA__, D = P.q;
const S = ['Vector', 'Hybrid', 'Rerank'];
const LABEL = {Vector: 'Vector', Hybrid: 'Hybrid', Rerank: 'Hybrid+Rerank'};
const $ = id => document.getElementById(id);
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const cl = r => esc((r.clause || '(조항 없음)').split(' ')[0]);
const tip = $('tip');
const showTip = (e, html) => { tip.innerHTML = html; tip.style.display = 'block'; tip.style.left = Math.min(e.clientX + 12, innerWidth - 330) + 'px'; tip.style.top = (e.clientY + 12) + 'px'; };
const hideTip = () => tip.style.display = 'none';

// 1) 시간 타일
const maxMs = Math.max(...S.map(s => P.avg[s]));
$('tiles').innerHTML = S.map(s => `<div class="tile"><span class="muted">${LABEL[s]}</span><b>${P.avg[s].toFixed(1)} ms</b>
  <span class="muted">Vector의 ${(P.avg[s] / P.avg.Vector).toFixed(1)}배</span><div class="tbar"><i style="width:${P.avg[s] / maxMs * 100}%"></i></div></div>`).join('');
$('tnote').textContent = `모델을 미리 올린 뒤 질문 ${D.length}개 × ${P.repeat}번씩 잰 평균 (첫 로딩 시간 제외). Hybrid+Rerank 시간에는 Hybrid 시간이 포함됩니다.`;

// 2) 리랭커 1위 점수 dot plot (질문 = 행, x = 점수)
(function chart() {
  const rows = D.map(q => ({q, s: q.results.Rerank[0]?.score ?? null})).filter(r => r.s !== null);
  const W = 560, rowH = 22, padL = 44, padR = 16, top = 8, H = top + rows.length * rowH + 28;
  const vals = rows.map(r => r.s);
  let lo = Math.floor(Math.min(0, ...vals) - 0.5), hi = Math.ceil(Math.max(0, ...vals) + 0.5);
  const x = v => padL + (v - lo) / (hi - lo) * (W - padL - padR);
  const step = (hi - lo) > 12 ? 4 : 2;
  let g = '';
  for (let t = Math.ceil(lo / step) * step; t <= hi; t += step) {
    g += `<line x1="${x(t)}" x2="${x(t)}" y1="${top}" y2="${H - 22}" stroke="var(--grid)" ${t === 0 ? 'stroke="var(--muted)" stroke-dasharray="3 3"' : ''}/>`;
    g += `<text x="${x(t)}" y="${H - 8}" text-anchor="middle">${t}</text>`;
  }
  g += `<line x1="${x(0)}" x2="${x(0)}" y1="${top}" y2="${H - 22}" stroke="var(--muted)" stroke-dasharray="3 3"/>`;
  rows.forEach((r, i) => {
    const y = top + i * rowH + rowH / 2, inP = r.q.in_policy;
    g += `<text x="${padL - 8}" y="${y + 4}" text-anchor="end">${r.q.id}</text>`;
    g += `<line x1="${padL}" x2="${W - padR}" y1="${y}" y2="${y}" stroke="var(--grid)" stroke-width="0.5"/>`;
    g += `<circle cx="${x(r.s)}" cy="${y}" r="5.5" fill="${inP ? 'var(--s1)' : 'var(--panel)'}" stroke="${inP ? 'var(--panel)' : 'var(--s2)'}" stroke-width="2.5"/>`;
    g += `<text x="${x(r.s) + (r.s > hi - 1.2 ? -10 : 10)}" y="${y + 4}" text-anchor="${r.s > hi - 1.2 ? 'end' : 'start'}" style="fill:var(--text)">${r.s.toFixed(2)}</text>`;
    g += `<rect data-i="${i}" x="${padL}" y="${y - rowH / 2}" width="${W - padL - padR}" height="${rowH}" fill="transparent"/>`;
  });
  $('chart').innerHTML = `<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="질문별 리랭커 1위 점수">${g}</svg>`;
  $('chart').querySelectorAll('rect[data-i]').forEach(el => {
    const r = rows[+el.dataset.i], t = r.q.results.Rerank[0];
    el.onmousemove = e => showTip(e, `<b>${r.q.id}</b> ${esc(r.q.question)}${r.q.in_policy ? '' : ' (약관 밖)'}<br>리랭커 1위 ${r.s.toFixed(4)}<br>${t.page}쪽 ${esc(t.clause || '(조항 없음)')}`);
    el.onmouseleave = hideTip;
    el.onclick = () => show(D.indexOf(r.q));
  });
})();

// 3) 요약표
$('sum').innerHTML = '<tr><th>질문</th><th>Vector 1위</th><th>Hybrid 1위</th><th>Rerank 1위</th><th class="n">Vector 1위 유사도</th><th class="n">리랭커 1위 점수</th><th class="n">리랭커 2위와 차이</th></tr>' +
  D.map((q, i) => {
    const r = q.results;
    const gap = r.Rerank.length > 1 ? (r.Rerank[0].score - r.Rerank[1].score).toFixed(2) : '-';
    return `<tr><td><a href="#" data-i="${i}">${q.id}</a> ${esc(q.question)}${q.in_policy ? '' : ' <span class="muted">(약관 밖)</span>'}</td>` +
      S.map(s => `<td>${r[s].length ? `${r[s][0].page}쪽 ${cl(r[s][0])}` : '없음'}</td>`).join('') +
      `<td class="n">${r.Vector[0].score.toFixed(4)}</td><td class="n">${r.Rerank[0].score.toFixed(2)}</td><td class="n">${gap}</td></tr>`;
  }).join('');
$('sum').querySelectorAll('a').forEach(a => a.onclick = e => { e.preventDefault(); show(+a.dataset.i); });

// 4) 질문별 3열
$('qnav').innerHTML = D.map((q, i) => `<button class="${q.in_policy ? '' : 'out'}" data-i="${i}">${q.id}</button>`).join('');
$('qnav').querySelectorAll('button').forEach(b => b.onclick = () => show(+b.dataset.i));

function move(prev, now, base) {  // prev = 이전 전략에서의 순위(1부터, 없으면 0)
  if (!prev) return `<span class="new" title="${base} 후보 20개 밖">새로 (${base} 20위 밖)</span>`;
  const d = prev - now;
  if (d > 0) return `<span class="up" title="${base} ${prev}위 → ${now}위">↑${d} <small>(${base} ${prev}위)</small></span>`;
  if (d < 0) return `<span class="down" title="${base} ${prev}위 → ${now}위">↓${-d} <small>(${base} ${prev}위)</small></span>`;
  return `<span class="same">= (${base} ${prev}위)</span>`;
}

function show(i) {
  const q = D[i];
  $('qnav').querySelectorAll('button').forEach((b, j) => b.classList.toggle('on', j === i));
  const top1 = q.results.Rerank[0]?.chunk_id;
  const col = s => q.results[s].map((r, k) => {
    const now = k + 1;
    const mv = s === 'Hybrid' ? move(q.vrank.indexOf(r.chunk_id) + 1, now, 'Vector')
             : s === 'Rerank' ? move(q.hrank.indexOf(r.chunk_id) + 1, now, 'Hybrid') : '';
    const sc = s === 'Vector' ? `유사도 ${r.score.toFixed(4)}` : s === 'Hybrid' ? `RRF ${r.score.toFixed(5)}` : `리랭커 ${r.score.toFixed(2)}`;
    return `<div class="card ${r.chunk_id === top1 ? 'hl' : ''}"><div class="meta"><span class="rank">${now}</span><span>${sc}</span><span>${r.page}쪽</span><span>${esc(r.clause || '(조항 없음)')}</span>${mv}</div><pre>${esc(r.text)}</pre></div>`;
  }).join('') || '<div class="muted">결과 없음</div>';
  const all = q.all.map((r, k) => {
    const h = q.hrank.indexOf(r.chunk_id) + 1;
    return `<tr><td class="n">${k + 1}</td><td class="n">${h}</td><td>${move(h, k + 1, 'Hybrid').replace(/<small>.*?<\/small>/, '')}</td><td class="n">${r.score.toFixed(2)}</td><td>${r.page}쪽</td><td>${esc(r.clause || '(조항 없음)')}</td><td class="muted">${r.chunk_id}</td></tr>`;
  }).join('');
  $('view').innerHTML = `<h2>${q.id}. ${esc(q.question)} ${q.in_policy ? '' : '<span class="muted">· 약관에 없는 질문</span>'}</h2>
    <div class="muted">이 질문 검색 시간: ${S.map(s => `${LABEL[s]} ${q.ms[s]}ms`).join(' · ')} · 노란 카드 = 리랭커 1위 청크</div>
    <div class="cols">${S.map(s => `<div class="col"><h3>${LABEL[s]} <span class="muted">${s === 'Hybrid' ? '화살표 = Vector 순위 대비' : s === 'Rerank' ? '화살표 = Hybrid 순위 대비' : ''}</span></h3>${col(s)}</div>`).join('')}</div>
    <details><summary>Hybrid 후보 20개 전체의 리랭커 점수 (리랭커 순)</summary>
      <table><tr><th class="n">리랭커 순위</th><th class="n">Hybrid 순위</th><th>변화</th><th class="n">리랭커 점수</th><th>쪽</th><th>조항</th><th>chunk_id</th></tr>${all}</table></details>`;
}
show(0);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
