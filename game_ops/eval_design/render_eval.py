"""lostark_eval.jsonl → 읽기용 HTML (Desktop/심화/1주차/02_설계_평가셋/평가셋_300건_보기.html). 필터: split·유형·난이도·사실 확인."""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = Path(r"C:\Users\suteagy\Desktop\심화\1주차\02_설계_평가셋\평가셋_300건_보기.html")
items = [json.loads(l) for l in open(HERE / "lostark_eval.jsonl", encoding="utf-8")]
MOD = {"missing_target": "② 대상 모름", "wrong_id": "③ 번호 틀림", "slang": "⑥ 은어", "form_mismatch": "폼 유형 다름"}
for it in items:
    it["mods_ko"] = [MOD[m] for m in it["mods"]]
data = json.dumps(items, ensure_ascii=False).replace("</", "<\\/")

html = """<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>평가셋 300건 보기</title><style>
:root{--bg:#f6f7f4;--card:#fff;--ink:#1d2327;--sub:#5b6670;--line:#d9dcd6;--teal:#0f7b72;--ts:#e3f2ef;--or:#c8611b;--os:#fbeee2;--red:#b3261e;--rs:#fbe6e4;--blue:#2257a8;--bs:#e4ecf9;--code:#f0f1ec}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){--bg:#15191c;--card:#1d2327;--ink:#e7eaec;--sub:#a3adb5;--line:#3a434a;--teal:#4fc1b5;--ts:#183531;--or:#f0995a;--os:#3a2a1d;--red:#f08a80;--rs:#3d1f1c;--blue:#8db3f0;--bs:#1c2a40;--code:#252c31;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#15191c;--card:#1d2327;--ink:#e7eaec;--sub:#a3adb5;--line:#3a434a;--teal:#4fc1b5;--ts:#183531;--or:#f0995a;--os:#3a2a1d;--red:#f08a80;--rs:#3d1f1c;--blue:#8db3f0;--bs:#1c2a40;--code:#252c31;color-scheme:dark}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font-family:"Pretendard","Malgun Gothic",system-ui,sans-serif;font-size:15.5px;line-height:1.65}
main{max-width:1150px;margin:0 auto;padding:26px 16px 70px}h1{font-size:26px;margin:0 0 4px}.sub{color:var(--sub);margin:0 0 14px}
.bar{position:sticky;top:0;background:var(--bg);padding:10px 0;display:flex;flex-wrap:wrap;gap:8px;align-items:center;z-index:2;border-bottom:1px solid var(--line);margin-bottom:14px}
select,input{font:inherit;padding:5px 8px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--ink);max-width:100%}
#n{color:var(--sub);font-size:14px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(330px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:12px 14px;min-width:0}
.top{display:flex;flex-wrap:wrap;gap:5px;align-items:center;margin-bottom:6px}.top b{margin-right:2px}
.b{display:inline-block;border-radius:6px;padding:0 7px;font-size:12px;font-weight:700;background:var(--code)}
.e{background:var(--ts);color:var(--teal)}.m{background:var(--os);color:var(--or)}.h{background:var(--rs);color:var(--red)}.md{background:var(--bs);color:var(--blue);font-weight:600}
.form{font-size:13px;color:var(--sub);display:grid;grid-template-columns:auto 1fr;gap:0 8px;margin-bottom:6px}
.say{background:var(--bg);border-radius:8px;padding:8px 10px;margin-bottom:8px;font-size:14.5px}
.gold{border-top:1px dashed var(--line);padding-top:7px;font-size:13.5px;display:flex;flex-wrap:wrap;gap:5px;align-items:center}
.ok{background:var(--ts);color:var(--teal)}.no{background:var(--rs);color:var(--red)}.q{background:var(--bs);color:var(--blue)}
.hi{background:var(--rs);color:var(--red)}.mid{background:var(--os);color:var(--or)}.lo{background:var(--code);color:var(--sub)}
.dim{color:var(--sub);font-size:12px}
</style></head><body><main>
<h1>로스트아크 신고 평가셋 300건</h1>
<p class="sub">원본: <code>game_ops\\eval_design\\lostark_eval.jsonl</code> (엑셀: <code>lostark_eval.csv</code>). 정답은 규칙으로 계산했고, 신고 글만 Haiku가 썼습니다.</p>
<div class="bar">
<select id="sp"><option value="">dev+test</option><option>dev</option><option>test</option></select>
<select id="ty"><option value="">전체 유형</option></select>
<select id="df"><option value="">전체 난이도</option><option>쉬움</option><option>보통</option><option>어려움</option></select>
<select id="fc"><option value="">전체 사실 확인</option><option>supported</option><option>contradicted</option><option>unverifiable</option></select>
<input id="qq" placeholder="글·닉네임 검색"><span id="n"></span></div>
<div class="grid" id="g"></div>
<script>
const D=__DATA__;
const T=[...new Set(D.map(x=>x.gold.primary))];const ty=document.getElementById('ty');T.forEach(t=>ty.add(new Option(t,t)));
const esc=s=>String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const dc={쉬움:'e',보통:'m',어려움:'h'},fcc={supported:'ok',contradicted:'no',unverifiable:'q'},fcl={supported:'✅ supported',contradicted:'❌ contradicted',unverifiable:'❓ unverifiable'},pc={높음:'hi',보통:'mid',낮음:'lo'};
function card(x){const f=x.form,g=x.gold;return `<div class="card"><div class="top"><b>${x.id}</b><span class="b">${x.split}</span><span class="b ${dc[x.difficulty]}">${x.difficulty}</span>${x.trap?`<span class="b md">${esc(x.trap)}</span>`:''}${x.mods_ko.map(m=>`<span class="b md">${m}</span>`).join('')}<span class="dim">${esc(x.kind)}</span></div>
<div class="form"><span>폼 유형</span><span>${esc(f.type)}</span><span>번호</span><span>${esc(f.related_id)||'-'}</span><span>대상</span><span>${f.target_unknown?'모름 ☑':(esc(f.target)||'-')}</span>${f.occurred_at?`<span>시각</span><span>${esc(f.occurred_at)}</span>`:''}</div>
<div class="say">${esc(f.detail)}</div>
<div class="gold"><b>${esc(g.primary)}</b>${g.secondary.length?`<span class="b">+ ${esc(g.secondary.join(', '))}</span>`:''}${g.type_mismatch?'<span class="b m">신고유형 다름</span>':''}<span class="b ${fcc[g.fact_check]}">${fcl[g.fact_check]}</span><span class="b ${pc[g.priority]}">${g.priority}</span><span class="dim">번호 ${esc(g.related_id)||'-'} · 대상 ${esc(g.target)||'-'} · ${esc(g.occurred_date)||'-'}</span></div></div>`}
function draw(){const v=id=>document.getElementById(id).value,q=v('qq').trim();
const r=D.filter(x=>(!v('sp')||x.split==v('sp'))&&(!v('ty')||x.gold.primary==v('ty'))&&(!v('df')||x.difficulty==v('df'))&&(!v('fc')||x.gold.fact_check==v('fc'))&&(!q||JSON.stringify(x).includes(q)));
document.getElementById('g').innerHTML=r.map(card).join('');document.getElementById('n').textContent=r.length+'건';}
document.querySelectorAll('select,input').forEach(e=>e.addEventListener('input',draw));draw();
</script></main></body></html>"""
OUT.write_text(html.replace("__DATA__", data), encoding="utf-8")
print(OUT)
