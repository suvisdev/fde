"""평가셋_설계.xlsx → 읽기용 HTML (Desktop/심화/1주차/02_설계_평가셋/평가셋_설계_보기.html).
엑셀을 고친 뒤 다시 실행하면 HTML도 갱신된다.
    venv\\Scripts\\python.exe -X utf8 game_ops\\eval_design\\render_design.py
"""
import html
from pathlib import Path
from openpyxl import load_workbook

HERE = Path(__file__).resolve().parent
XLSX = HERE / "평가셋_설계.xlsx"
OUT = Path.home() / "Desktop" / "심화" / "1주차" / "02_설계_평가셋" / "평가셋_설계_보기.html"
if not OUT.parent.exists():
    OUT = Path(r"C:\Users\suteagy\Desktop\심화\1주차\02_설계_평가셋\평가셋_설계_보기.html")

wb = load_workbook(XLSX, data_only=False)
e = lambda v: html.escape("" if v is None else str(v))


def rows(ws, first=3, ncol=None, stop_blank_col=1):
    out = []
    for r in range(first, ws.max_row + 1):
        vals = [ws.cell(row=r, column=c).value for c in range(1, (ncol or ws.max_column) + 1)]
        if vals[stop_blank_col - 1] in (None, ""):
            continue
        out.append(vals)
    return out


def fc_badge(v):
    v = v or ""
    cls = {"supported": "ok", "contradicted": "no", "unverifiable": "q"}.get(v.split()[0] if v else "", "")
    label = {"ok": "✅ supported", "no": "❌ contradicted", "q": "❓ unverifiable"}.get(cls, v)
    return f'<span class="b {cls}">{e(label)}</span>'


def pr_badge(v):
    cls = {"높음": "hi", "보통": "mid", "낮음": "lo"}.get(v or "", "")
    return f'<span class="b {cls}">{e(v)}</span>'


# 1 counts
ws = wb["1_유형별건수"]
cnt = []
for r in range(3, 10):
    d, t = ws[f"B{r}"].value, ws[f"C{r}"].value
    cnt.append((ws[f"A{r}"].value, d, t, d + t, ws[f"F{r}"].value, ws[f"G{r}"].value, ws[f"H{r}"].value))
tot = [sum(x[i] for x in cnt) for i in range(1, 7)]
t1 = "".join(f"<tr><td>{e(a)}</td>" + "".join(f"<td class='n'>{e(v)}</td>" for v in rest) + "</tr>" for a, *rest in cnt)
t1 += "<tr class='sum'><td>합계</td>" + "".join(f"<td class='n'>{v}</td>" for v in tot) + "</tr>"

# 2 difficulty + factors
ws = wb["2_난이도기준"]
t2 = "".join(f"<tr><td>{e(ws[f'A{r}'].value)}</td><td>{e(ws[f'B{r}'].value)}</td><td>{e(ws[f'C{r}'].value)}</td><td class='n'>{e(ws[f'D{r}'].value)}%</td></tr>" for r in (3, 4, 5))
fac = "".join(f"<tr><td class='n'>{e(ws.cell(row=r,column=1).value)}</td><td>{e(ws.cell(row=r,column=2).value)}</td><td>{e(ws.cell(row=r,column=3).value)}</td><td>{e(ws.cell(row=r,column=4).value)}</td></tr>" for r in range(10, 19))

# 3 traps
traps = rows(wb["3_함정목록"], ncol=6)
t3 = "".join(f"<tr><td class='n'>{e(a)}</td><td>{e(b)}</td><td>{e(c)}</td><td>{e(d)}</td><td>{e(x)}</td><td class='sm'>{e(f)}</td></tr>" for a, b, c, d, x, f in traps)

ws5 = wb["5_우선순위기준"]
t5 = "".join(f"<tr><td class='n'>{pr_badge(ws5[f'A{r}'].value)}</td><td>{e(ws5[f'B{r}'].value)}</td><td>{e(ws5[f'C{r}'].value)}</td></tr>" for r in (3, 4, 5))

# 4 seeds as cards grouped by type
seeds = rows(wb["4_시나리오"], ncol=12)
TYPES = [x[0] for x in cnt]
cards = []
for t in TYPES:
    group = [s for s in seeds if s[1] == t]
    if not group:
        continue
    cs = []
    for sid, typ, also, diff, trap, text, num, nick, facts, fc, pr, why in group:
        trap_name = next((x[2] for x in traps if x[0] == trap), "")
        cs.append(f"""<div class="card">
  <div class="top"><b>{e(sid)}</b><span class="b d{e(diff)}">{e(diff)}</span>{f'<span class="b trap">{e(trap)} {e(trap_name)}</span>' if trap else ''}{f'<span class="b also">+ {e(also)}</span>' if also else ''}</div>
  <div class="say">“{e(text)}”</div>
  <div class="kv"><span>관련 번호</span>{e(num) or '<i>비어 있음</i>'}<span>대상 닉네임</span>{e(nick) or '<i>비어 있음</i>'}</div>
  <div class="facts"><span>DB에 있는 사실</span>{e(facts)}</div>
  <div class="ans">{fc_badge(fc)} {pr_badge(pr)}<span class="why">{e(why)}</span></div>
</div>""")
    cards.append(f"<h3>{e(t)} <small>{len(group)}개</small></h3><div class='grid'>{''.join(cs)}</div>")

doc = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>평가셋 설계 보기</title><style>
:root{{--bg:#f6f7f4;--card:#fff;--ink:#1d2327;--sub:#5b6670;--line:#d9dcd6;--teal:#0f7b72;--ts:#e3f2ef;--or:#c8611b;--os:#fbeee2;--red:#b3261e;--rs:#fbe6e4;--blue:#2257a8;--bs:#e4ecf9;--code:#f0f1ec}}
@media (prefers-color-scheme: dark){{:root:not([data-theme="light"]){{--bg:#15191c;--card:#1d2327;--ink:#e7eaec;--sub:#a3adb5;--line:#3a434a;--teal:#4fc1b5;--ts:#183531;--or:#f0995a;--os:#3a2a1d;--red:#f08a80;--rs:#3d1f1c;--blue:#8db3f0;--bs:#1c2a40;--code:#252c31;color-scheme:dark}}}}
:root[data-theme="dark"]{{--bg:#15191c;--card:#1d2327;--ink:#e7eaec;--sub:#a3adb5;--line:#3a434a;--teal:#4fc1b5;--ts:#183531;--or:#f0995a;--os:#3a2a1d;--red:#f08a80;--rs:#3d1f1c;--blue:#8db3f0;--bs:#1c2a40;--code:#252c31;color-scheme:dark}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font-family:"Pretendard","Malgun Gothic",system-ui,sans-serif;font-size:16px;line-height:1.7}}
main{{max-width:1100px;margin:0 auto;padding:28px 16px 70px}}h1{{font-size:27px;margin:0 0 4px}}header p{{color:var(--sub);margin:0 0 18px}}
nav{{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:18px}}nav a{{background:var(--card);border:1px solid var(--line);border-radius:20px;padding:3px 12px;color:var(--ink);text-decoration:none;font-size:14px}}
section{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 22px;margin-bottom:20px;min-width:0}}
h2{{font-size:20px;margin:0 0 8px}}h2 .n{{color:var(--teal);margin-right:6px}}h3{{margin:18px 0 8px;font-size:17px}}h3 small{{color:var(--sub);font-weight:400}}
.tbl{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:14.5px}}th,td{{border:1px solid var(--line);padding:7px 9px;text-align:left;vertical-align:top}}th{{background:var(--code)}}
td.n{{text-align:center;white-space:nowrap}}td.sm{{font-size:13px;color:var(--sub)}}tr.sum td{{font-weight:700;background:var(--code)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(320px,1fr));gap:12px}}
.card{{border:1px solid var(--line);border-radius:12px;padding:12px 14px;background:var(--bg);min-width:0}}
.top{{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin-bottom:6px}}
.say{{font-size:15.5px;margin-bottom:8px}}
.kv{{display:grid;grid-template-columns:auto 1fr;gap:2px 10px;font-size:14px;margin-bottom:6px}}.kv span,.facts span{{color:var(--sub)}}.kv i{{color:var(--sub)}}
.facts{{font-size:14px;margin-bottom:8px}}.facts span{{display:block;font-size:12.5px}}
.ans{{display:flex;flex-wrap:wrap;gap:6px;align-items:center;border-top:1px dashed var(--line);padding-top:8px}}.why{{font-size:13.5px;color:var(--sub)}}
.b{{display:inline-block;border-radius:6px;padding:0 7px;font-size:12.5px;font-weight:700;background:var(--code)}}
.ok{{background:var(--ts);color:var(--teal)}}.no{{background:var(--rs);color:var(--red)}}.q{{background:var(--bs);color:var(--blue)}}
.hi{{background:var(--rs);color:var(--red)}}.mid{{background:var(--os);color:var(--or)}}.lo{{background:var(--code);color:var(--sub)}}
.d쉬움{{background:var(--ts);color:var(--teal)}}.d보통{{background:var(--os);color:var(--or)}}.d어려움{{background:var(--rs);color:var(--red)}}
.trap{{background:var(--bs);color:var(--blue);font-weight:600}}.also{{background:var(--code);font-weight:600}}
.box{{border-radius:10px;padding:12px 16px;margin:10px 0;background:var(--os);border-left:5px solid var(--or)}}
</style></head><body><main>
<header><h1>로스트아크 신고 평가셋 설계</h1><p>원본은 <code>game_ops\\eval_design\\평가셋_설계.xlsx</code>입니다. 엑셀을 고치면 <code>render_design.py</code>로 이 페이지를 다시 만듭니다.</p></header>
<nav><a href="#s1">① 유형별 건수</a><a href="#s2">② 난이도</a><a href="#s3">③ 함정 {len(traps)}개</a><a href="#s4">④ 씨앗 문항 {len(seeds)}개</a></nav>
<section id="s1"><h2><span class="n">①</span>유형별 건수 (확정)</h2><p>실제 빈도 70% + 판단 난이도 30%로 나눴습니다. 버그 악용은 최소 20건으로 보정.</p>
<div class="tbl"><table><tr><th>유형</th><th>dev</th><th>test</th><th>합계</th><th>쉬움</th><th>보통</th><th>어려움</th></tr>{t1}</table></div></section>
<section id="s2"><h2><span class="n">②</span>난이도 기준 (확정)</h2>
<div class="tbl"><table><tr><th>난이도</th><th>기준</th><th>예시</th><th>비율</th></tr>{t2}</table></div>
<h3>비트는 요인 ①~⑨</h3><div class="tbl"><table><tr><th>#</th><th>요인</th><th>예시 신고</th><th>모델이 틀리기 쉬운 곳</th></tr>{fac}</table></div></section>
<section id="s3"><h2><span class="n">③</span>유형별 함정 {len(traps)}개 (확정)</h2>
<p>원칙: <b>신고가 들어왔고 기록에 행위가 있으면 인정한다.</b> 누군가 신고했다는 것 자체가 당한 쪽이 문제로 느꼈다는 뜻이기 때문입니다.</p>
<div class="tbl"><table><tr><th>ID</th><th>유형</th><th>함정</th><th>노리는 단계</th><th>정답</th><th>DB에 심을 기록</th></tr>{t3}</table></div></section>
<section id="s4"><h2><span class="n">④</span>씨앗 문항</h2>
<p>이 씨앗을 닉네임·번호·말투를 바꿔 300건으로 늘립니다. "(새 닉)", "(새 레이드)"는 늘릴 때 새로 만들어 DB에 심는다는 뜻입니다.</p>
<h3>우선순위 기준 (확정)</h3><div class="tbl"><table><tr><th>우선순위</th><th>조건 (위에서부터 먼저 맞는 것)</th><th>예시</th></tr>{t5}</table></div>
{''.join(cards)}</section>
</main></body></html>"""
OUT.write_text(doc, encoding="utf-8")
print(OUT)
