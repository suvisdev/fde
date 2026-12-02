"""test_questions.json 질문마다 answer()를 돌려 ../frontend/answer_review.html로 저장.
실행: venv\\Scripts\\python.exe rag\\backend\\answer_review.py
"""
import json
from pathlib import Path

from answer import HOLD, MODEL, THRESHOLD, answer

BASE = Path(__file__).resolve().parent
OUT = BASE.parent / "frontend" / "answer_review.html"


def main():
    qs = json.loads((BASE / "test_questions.json").read_text(encoding="utf-8"))
    rows = []
    for q in qs:
        r = answer(q["question"], debug=True)
        rows.append({**q, **r})
        print(q["id"], "보류" if r["answer"] == HOLD else "답변", [c["quote_check"] for c in r["citations"]], r["meta"]["latency"], "s")
    (BASE / "work" / "answer_review.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    payload = {"rows": rows, "threshold": THRESHOLD, "model": MODEL, "hold": HOLD}
    OUT.write_text(TEMPLATE.replace("__DATA__", json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")), encoding="utf-8")
    print("저장:", OUT)


TEMPLATE = r"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>약관 답변 검토</title>
<style>
:root{--bg:#f6f7f9;--panel:#fff;--text:#1d2129;--muted:#667085;--line:#e3e6eb;--accent:#2f6fde;--chip:#eef3fd;
  --ok:#0a7a2f;--okbg:#e6f6ec;--warn:#9a6700;--warnbg:#fff4d6;--bad:#c0362c;--badbg:#fde8e6;--hold:#6b5bd2;--holdbg:#efecfd}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--accent:#6ea1ff;--chip:#24324a;
  --ok:#4cc674;--okbg:#13301f;--warn:#e3b341;--warnbg:#3a3014;--bad:#ff7b6e;--badbg:#3d1c19;--hold:#b3a7ff;--holdbg:#29244a}}
:root[data-theme="dark"]{--bg:#15171b;--panel:#1d2025;--text:#e6e8eb;--muted:#9aa3ae;--line:#30343b;--accent:#6ea1ff;--chip:#24324a;
  --ok:#4cc674;--okbg:#13301f;--warn:#e3b341;--warnbg:#3a3014;--bad:#ff7b6e;--badbg:#3d1c19;--hold:#b3a7ff;--holdbg:#29244a}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.6 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif}
.wrap{padding:16px;max-width:1200px;margin:0 auto}
h1{font-size:18px;margin:0 0 4px} h2{font-size:15px;margin:0}
.muted{color:var(--muted);font-size:12px}
.tiles{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:8px;margin:12px 0}
.tile{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:8px 12px}
.tile b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.card{background:var(--panel);border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin-bottom:12px}
.head{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin-bottom:8px}
.badge{font-size:12px;border-radius:4px;padding:1px 8px;font-weight:600}
.b-ans{background:var(--okbg);color:var(--ok)} .b-hold{background:var(--holdbg);color:var(--hold)}
.b-exact{background:var(--okbg);color:var(--ok)} .b-space{background:var(--warnbg);color:var(--warn)} .b-missing,.b-bad_number{background:var(--badbg);color:var(--bad)}
.b-out{border:1px dashed var(--muted);color:var(--muted);font-weight:400}
.answer{background:var(--bg);border-radius:6px;padding:8px 10px;white-space:pre-wrap}
.answer sup{color:var(--accent);font-weight:700}
table{border-collapse:collapse;width:100%;font-size:12.5px;margin-top:8px}
th,td{border-bottom:1px solid var(--line);padding:5px 6px;text-align:left;vertical-align:top}
td.n{white-space:nowrap}
details{margin-top:8px} summary{cursor:pointer;font-size:12.5px;color:var(--muted)}
.chunk{border:1px solid var(--line);border-radius:6px;margin-top:6px}
.chunk.off{opacity:.45}
.chunk .meta{display:flex;flex-wrap:wrap;gap:5px;padding:4px 8px;font-size:11.5px;border-bottom:1px solid var(--line)}
.meta span{background:var(--chip);border-radius:4px;padding:0 6px}
pre{white-space:pre-wrap;overflow-wrap:anywhere;margin:0;padding:6px 8px;font:12px/1.55 ui-monospace,Consolas,"Malgun Gothic",monospace;max-height:10em;overflow:auto}
mark{background:var(--warnbg);color:inherit}
@media (max-width:700px){.tiles{grid-template-columns:repeat(2,minmax(0,1fr))}}
</style>
</head>
<body>
<div class="wrap">
  <h1>약관 근거 답변 검토</h1>
  <div class="muted" id="sub"></div>
  <div class="tiles" id="tiles"></div>
  <div id="list"></div>
</div>
<script>
const P = __DATA__, R = P.rows;
const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const CHECK = {exact: '본문에 그대로 있음', space: '공백·줄바꿈만 다르고 있음', missing: '본문에 없음', bad_number: '없는 번호'};
const label = c => `p.${c.page} ${c.clause || '(조항 없음)'}`;
const held = r => r.answer === P.hold && !r.citations.length;

$('sub').textContent = `retrieve() Top-5 (Hybrid 20개 → 리랭커) → 리랭커 점수 ${P.threshold} 미만 제거 → ${P.model} 구조화 출력 · quote 검사는 코드(청크 본문 문자열 비교)`;
const cites = R.flatMap(r => r.citations);
const pass = cites.filter(c => c.quote_check === 'exact' || c.quote_check === 'space').length;
const cost = R.reduce((s, r) => s + r.meta.cost_usd, 0);
const lat = R.reduce((s, r) => s + r.meta.latency, 0) / R.length;
$('tiles').innerHTML = [
  ['답변 / 보류', `${R.filter(r => !held(r)).length} / ${R.filter(held).length}`],
  ['quote 검사 통과', `${pass} / ${cites.length}`],
  ['질문당 평균 시간', `${lat.toFixed(1)}초`],
  ['API 비용 합계', `$${cost.toFixed(4)}`],
].map(([k, v]) => `<div class="tile"><span class="muted">${k}</span><b>${v}</b></div>`).join('');

function hlQuote(text, quotes) {
  let h = esc(text);
  quotes.forEach(q => { const e = esc(q.trim()); if (e && h.includes(e)) h = h.split(e).join(`<mark>${e}</mark>`); });
  return h;
}

$('list').innerHTML = R.map(r => {
  const isHold = held(r);
  const ans = esc(r.answer).replace(/\[(\d+)\]/g, '<sup>[$1]</sup>');
  const ctable = r.citations.length ? `<table><tr><th>번호</th><th>쪽 · 조항 (모델이 쓴 것)</th><th>근거 문장 (quote)</th><th>quote 검사</th><th>쪽·조항 대조</th></tr>` +
    r.citations.map(c => `<tr><td class="n">[${c.n}]</td><td>${esc(label(c))}<div class="muted">${esc(c.chunk_id || '')}</div></td><td>${esc(c.quote)}</td>
      <td><span class="badge b-${c.quote_check}">${CHECK[c.quote_check]}</span></td><td>${c.ref_ok ? '맞음' : '<span class="badge b-missing">다름</span>'}</td></tr>`).join('') + '</table>' : '';
  const keptIds = r.retrieved.map(c => c.chunk_id);
  const quotesBy = {}; r.citations.forEach(c => (quotesBy[c.chunk_id] ??= []).push(c.quote));
  const chunks = r.meta.ranked.map(c => {
    const n = keptIds.indexOf(c.chunk_id) + 1;
    return `<div class="chunk ${n ? '' : 'off'}"><div class="meta"><span>${n ? `[${n}]` : '제외'}</span><span>리랭커 ${c.score.toFixed(2)}</span><span>${esc(label(c))}</span><span>${c.chunk_id}</span></div><pre>${hlQuote(c.text, quotesBy[c.chunk_id] || [])}</pre></div>`;
  }).join('');
  const why = r.meta.hold_reason ? `<div class="muted">보류 이유: ${esc(r.meta.hold_reason)}</div>` : '';
  return `<div class="card"><div class="head"><h2>${r.id}. ${esc(r.question)}</h2>
      <span class="badge ${isHold ? 'b-hold' : 'b-ans'}">${isHold ? '보류' : '답변'}</span>${r.in_policy ? '' : '<span class="badge b-out">약관 밖 질문</span>'}
      <span class="muted">${r.meta.latency}초 · $${r.meta.cost_usd.toFixed(5)}</span></div>
    <div class="answer">${ans}</div>${why}${ctable}
    <details><summary>검색 청크 ${r.meta.ranked.length}개 (모델에 넣은 것 ${r.retrieved.length}개, 흐린 것 = threshold 미만 제외, 노란 표시 = quote)</summary>${chunks}</details></div>`;
}).join('');
</script>
</body>
</html>
"""

if __name__ == "__main__":
    main()
