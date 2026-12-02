"""평가 결과 보고서(eval/report.html) 생성기. results/*_summary.csv와 *_items.csv만 읽는다(숫자를 손으로 옮기지 않음).

실행: ..\\venv\\Scripts\\python.exe -X utf8 eval\\build_report.py
"""

import csv
import html
from pathlib import Path

HERE = Path(__file__).resolve().parent
R = HERE / "results"
csv.field_size_limit(10**9)


def load(task: str) -> dict:
    with open(R / f"{task}_summary.csv", encoding="utf-8-sig") as f:
        return {r["run_id"]: r for r in csv.DictReader(f) if not r["run_id"].startswith("smoke")}


def items(run_id: str) -> list[dict]:
    with open(R / f"{run_id}_items.csv", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


S = {t: load(t) for t in ("cls", "ext", "score", "pipe")}
ALL = {k: v for t in S.values() for k, v in t.items()}


def f(v, kind="pct"):
    if v in ("", None):
        return "-"
    v = float(v)
    return {"pct": f"{v * 100:.1f}%", "sec": f"{v:.2f}초", "usd": f"${v:.3f}", "f": f"{v:.3f}"}[kind]


e = html.escape


def table(head: list, rows: list) -> str:
    th = "".join(f"<th>{e(h)}</th>" for h in head)
    tr = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="tbl"><table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'


def bars(title: str, data: list, kind: str, vmax: float) -> str:
    """가로 막대: data = [(라벨, 값, 강조여부)]"""
    rows = []
    for lab, v, hi in data:
        w = 0 if vmax == 0 else max(0.5, float(v) / vmax * 100)
        rows.append(f'<div class="bar"><span class="bl">{e(lab)}</span><span class="bt"><span class="bf{" hi" if hi else ""}" style="width:{w:.1f}%"></span></span><span class="bv">{f(v, kind)}</span></div>')
    return f'<div class="chart"><div class="ct">{e(title)}</div>{"".join(rows)}</div>'


# ------------------------------------------------------------------ 1. 개선 히스토리 (강의 p57 형식)
ORDER = [("cls", "cls_v1"), ("cls", "cls_v2"), ("cls", "cls_v2_zeroshot"),
         ("ext", "ext_v1"), ("ext", "ext_v2"), ("ext", "ext_v3"),
         ("score", "score_v1"), ("score", "score_v2"), ("score", "score_v2_effort_low"), ("score", "score_v2_effort_high"), ("score", "score_v2_ctx_full"),
         ("score", "score_v2_effort_low_target_rule"), ("score", "score_v2_low_target_rule_full"),
         ("pipe", "pipe_v2"), ("pipe", "pipe_final"), ("pipe", "pipe_final_target_rule"), ("pipe", "pipe_final_target_rule2")]
TASK_KO = {"cls": "분류", "ext": "추출", "score": "조회+스코어링", "pipe": "전체 연결"}
KEY = {"cls": ("macro_f1", "Macro F1", "f"), "ext": ("target_halluc", "대상 환각률", "pct"),
       "score": ("fact_ok", "기록 대조 정확도", "pct"), "pipe": ("fact_ok", "기록 대조 정확도", "pct")}
hist = []
for t, rid in ORDER:
    s = S[t].get(rid)
    if not s:
        continue
    k, kname, kind = KEY[t]
    hist.append([f"<code>{e(rid)}</code>", s["started_at"][5:16].replace("T", " "), TASK_KO[t], e(s["note"]),
                 f"<b>{f(s['accuracy'])}</b>", f"{kname} {f(s.get(k), kind)}", f(s["lat_p50"], "sec"), f(s["lat_p95"], "sec"),
                 f(s["cost_per_1k_usd"], "usd")])

# ------------------------------------------------------------------ 2. 오답 목록 (최종 구성)
def wrong(run_id: str, keys: list) -> list:
    out = []
    for r in items(run_id):
        if r["correct"] != "1" or any(r.get(k) not in ("1", "1.0", None) for k in keys):
            det = " · ".join(f"{k.replace('gold_', '정답 ').replace('pred_', '예측 ')}={e(r[k] or '없음')}" for k in r
                             if k.startswith(("gold_", "pred_")) and k not in ("gold_E", "pred_E", "gold_labels", "pred_labels"))
            out.append([r["id"], e(r["text"]), det])
    return out


c, x, sc, p = S["cls"], S["ext"], S["score"], S["pipe"]
FINAL = "pipe_final_target_rule2"
fin = p[FINAL]

CSS = """
:root{--bg:#f6f7f5;--card:#fff;--ink:#1b2226;--sub:#5d6a70;--line:#d9dedb;--acc:#0e6f67;--acc2:#c46a1f;--bar:#cfe5e1;--hi:#0e6f67;--good:#2c7a3c;--bad:#b23b3b;--code:#eef0ec}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#13181b;--card:#1b2226;--ink:#e5e9eb;--sub:#9fabb2;--line:#323b40;--acc:#56c2b6;--acc2:#f0a05e;--bar:#24423e;--hi:#56c2b6;--good:#7fcf8a;--bad:#ef8a8a;--code:#232b30;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#13181b;--card:#1b2226;--ink:#e5e9eb;--sub:#9fabb2;--line:#323b40;--acc:#56c2b6;--acc2:#f0a05e;--bar:#24423e;--hi:#56c2b6;--good:#7fcf8a;--bad:#ef8a8a;--code:#232b30;color-scheme:dark}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font-family:"Pretendard","Malgun Gothic",system-ui,sans-serif;line-height:1.65;font-size:15px}
main{max-width:1060px;margin:0 auto;padding:28px max(16px,env(safe-area-inset-left,0px)) 60px}
h1{font-size:27px;margin:0 0 6px;text-wrap:balance} h2{font-size:20px;margin:0 0 10px} h3{font-size:16px;margin:18px 0 6px}
.lead{color:var(--sub);margin:0 0 18px}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px 22px;margin-bottom:18px}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:10px;margin:14px 0 0}
.kpi{border:1px solid var(--line);border-radius:10px;padding:12px}
.kpi b{display:block;font-size:24px;color:var(--acc);font-variant-numeric:tabular-nums}
.kpi span{font-size:13px;color:var(--sub)}
.tbl{overflow-x:auto} table{border-collapse:collapse;width:100%;font-size:14px;margin:8px 0}
th,td{border-bottom:1px solid var(--line);padding:7px 8px;text-align:left;vertical-align:top;font-variant-numeric:tabular-nums}
th{color:var(--sub);font-weight:600;font-size:13px;white-space:nowrap}
code{background:var(--code);padding:1px 5px;border-radius:4px;font-size:13px}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.chart{margin:8px 0 4px}.ct{font-weight:600;font-size:13px;color:var(--sub);margin-bottom:4px}
.bar{display:grid;grid-template-columns:150px 1fr 70px;gap:8px;align-items:center;font-size:13px;margin:3px 0}
.bt{background:var(--code);border-radius:4px;height:14px;overflow:hidden}.bf{display:block;height:100%;background:var(--bar)}.bf.hi{background:var(--hi)}
.bv{text-align:right;font-variant-numeric:tabular-nums}
.verdict{border-left:4px solid var(--acc);padding:6px 12px;margin:10px 0;background:var(--code);border-radius:0 8px 8px 0}
.warn{border-left-color:var(--acc2)}
ul{margin:6px 0;padding-left:20px}
@media (max-width:760px){.kpis{grid-template-columns:repeat(2,1fr)}.grid2{grid-template-columns:1fr}.bar{grid-template-columns:110px 1fr 60px}}
"""


def exp_block(title, change, fixed, rows_bars, verdict, warn=False):
    return (f"<h3>{e(title)}</h3><p><b>바꾼 것:</b> {change} · <b>고정:</b> {fixed}</p>"
            f'<div class="grid2">{rows_bars}</div><div class="verdict{" warn" if warn else ""}">{verdict}</div>')


def three_bars(runs: list, labels: list, hi: int) -> str:
    acc = bars("우선순위 정확도", [(l, ALL[r]["accuracy"], i == hi) for i, (l, r) in enumerate(zip(labels, runs))], "pct", 1)
    lat = bars("응답 시간 p50", [(l, ALL[r]["lat_p50"], i == hi) for i, (l, r) in enumerate(zip(labels, runs))], "sec",
               max(float(ALL[r]["lat_p95"]) for r in runs))
    p95 = bars("응답 시간 p95", [(l, ALL[r]["lat_p95"], i == hi) for i, (l, r) in enumerate(zip(labels, runs))], "sec",
               max(float(ALL[r]["lat_p95"]) for r in runs))
    cost = bars("1,000건당 비용", [(l, ALL[r]["cost_per_1k_usd"], i == hi) for i, (l, r) in enumerate(zip(labels, runs))], "usd",
                max(float(ALL[r]["cost_per_1k_usd"]) for r in runs))
    return f"<div>{acc}{lat}</div><div>{p95}{cost}</div>"


body = f"""
<header style="margin-bottom:18px">
  <h1>게임 신고 검토 서비스 평가 결과</h1>
  <p class="lead">태스크 3개(분류 · 추출 · 조회+스코어링)를 같은 평가셋 60건으로 베이스라인부터 한 변수씩 바꿔 평가했습니다. 모델은 모두 claude-haiku-5-5입니다. 이 페이지의 숫자는 <code>eval/results</code>의 CSV에서 자동 생성했습니다.</p>
</header>

<section>
  <h2>최종 구성 (전체 연결 평가)</h2>
  <p>분류 v2 → 추출 v3 → 조회+스코어링 v2 (effort low, 이력 최근 90일 선별, 대상 미기재 규칙). 앞 단계의 실제 출력을 다음 단계에 그대로 넘겨 채점했습니다.</p>
  <div class="kpis">
    <div class="kpi"><b>{f(fin['accuracy'])}</b><span>검토 우선순위 정확도 (60건)</span></div>
    <div class="kpi"><b>{f(fin['macro_f1'], 'f')}</b><span>우선순위 Macro F1</span></div>
    <div class="kpi"><b>{f(fin['lat_p50'], 'sec')}</b><span>신고 1건 처리 p50 (p95 {f(fin['lat_p95'], 'sec')})</span></div>
    <div class="kpi"><b>{f(fin['cost_per_1k_usd'], 'usd')}</b><span>신고 1,000건당 비용</span></div>
  </div>
</section>

<section>
  <h2>개선 히스토리</h2>
  <p class="lead">실험(Run) 하나를 한 줄로 기록했습니다(강의 p57 형식). 각 줄은 바로 위 기준 실험에서 한 가지만 바꿨습니다.</p>
  {table(["Run", "일시", "태스크", "바꾼 것", "정확도", "보조 지표", "p50", "p95", "1,000건당"], hist)}
  <p style="font-size:13px;color:var(--sub)">정확도 정의: 분류=primary 일치, 추출=game_id와 target 모두 일치, 조회+스코어링·전체 연결=검토 우선순위 일치.</p>
</section>

<section>
  <h2>태스크별 결과</h2>
  <h3>1. 분류</h3>
  {table(["Run", "정확도", "Macro F1", "복수 유형 완전 일치", "p50", "1,000건당"],
         [[f"<code>{r}</code>", f(c[r]['accuracy']), f(c[r]['macro_f1'], 'f'), f(c[r]['labels_exact']), f(c[r]['lat_p50'], 'sec'), f(c[r]['cost_per_1k_usd'], 'usd')] for r in ("cls_v1", "cls_v2")])}
  <p>v1은 "기타"를 다른 유형과 헷갈렸습니다(부적절한 닉네임 → 욕설·비매너, 처리 결과 문의 → 판단불가, 잠수 → 기타). v2의 유형 정의표에 "고의 잠수"와 "기타"의 범위를 적어서 모두 맞혔습니다.</p>
  <h3>2. 추출 (단독 평가: 정답 분류를 입력으로 줌)</h3>
  {table(["Run", "정확도", "game_id", "target", "game_id 환각", "target 환각", "시점 유무", "증거 수준", "p50"],
         [[f"<code>{r}</code>", f(x[r]['accuracy']), f(x[r]['game_id_ok']), f(x[r]['target_ok']), f(x[r]['game_id_halluc']), f(x[r]['target_halluc']), f(x[r]['time_ok']), f(x[r]['evidence_ok']), f(x[r]['lat_p50'], 'sec')] for r in ("ext_v1", "ext_v2", "ext_v3")])}
  <ul>
    <li><b>v1</b>: ID 형식을 몰라서 game_id를 자주 비우거나 "MT-"만 남겼고, "TR-7802 냥냥펀치"처럼 ID를 대상 닉네임에 붙였습니다. 신고자 본인("저 조용한늑대고요")을 대상으로 뽑기도 했습니다.</li>
    <li><b>v2</b>: 필드 규칙표(형식, 정규화, 신고자·목격자 제외)를 넣어 game_id를 모두 맞혔습니다. 남은 오답 2건은 닉네임에 조사가 붙은 경우("불꽃난다라", "초보탈출이")였습니다.</li>
    <li><b>v3</b>: "조사와 호칭은 뗀다" 규칙 한 줄만 추가해 60건을 모두 맞혔습니다. 연결 평가에서 이 오류가 이력 조회 실패로 이어지는 것을 확인했기 때문에 고쳤습니다(아래 오답 분석).</li>
  </ul>
  <h3>3. 조회+스코어링 (단독 평가: 정답 분류·추출을 입력으로 줌)</h3>
  {table(["Run", "우선순위 정확도", "Macro F1", "기록 대조", "반복 위반", "증거 완성도", "E 지표 완전 일치", "자기 일관성", "p50", "1,000건당"],
         [[f"<code>{r}</code>", f(sc[r]['accuracy']), f(sc[r]['macro_f1'], 'f'), f(sc[r]['fact_ok']), f(sc[r]['repeat_ok']), f(sc[r]['level_ok']), f(sc[r]['E_exact']), f(sc[r]['self_consistent']), f(sc[r]['lat_p50'], 'sec'), f(sc[r]['cost_per_1k_usd'], 'usd')] for r in ("score_v1", "score_v2")])}
  <p>v1(지시문 한 줄)은 증거 완성도 기준이 없어서 E 지표 일치율이 {f(sc['score_v1']['E_exact'])}였고, 자기가 낸 근거와 우선순위가 맞지 않는 경우가 {f(1 - float(sc['score_v1']['self_consistent']))}였습니다. v2는 Rubric 4종(증거 완성도, 기록 대조, 반복 위반, 우선순위)을 표로 주고 CoT 단계를 적어서 정확도가 {f(sc['score_v1']['accuracy'])} → {f(sc['score_v2']['accuracy'])}로 올랐고 응답도 빨라졌습니다. 기준이 분명하니 덜 망설이고 출력이 짧아졌습니다.</p>
</section>

<section>
  <h2>한 변수씩 바꾼 비교 실험 3개</h2>
  {exp_block("실험 1. 모델 설정 비교 (effort low / medium / high)", "추론 강도(effort)", "모델(claude-haiku-5-5), 프롬프트 v2, 도구, Schema, 입력",
             three_bars(["score_v2_effort_low", "score_v2", "score_v2_effort_high"], ["low", "medium (기준)", "high"], 0),
             f"정확도는 세 설정이 모두 {f(sc['score_v2']['accuracy'])}로 같았습니다. low가 p95 기준 {f(sc['score_v2']['lat_p95'], 'sec')} → {f(sc['score_v2_effort_low']['lat_p95'], 'sec')}로 가장 빠르고 비용도 가장 낮아서 <b>low를 최종 구성으로 선택</b>했습니다. 단, 기록 대조 정확도는 low가 {f(sc['score_v2_effort_low']['fact_ok'])}로 조금 낮았습니다(우선순위에는 영향 없음). 강의는 모델 A↔B 비교를 예로 들지만, 이번 과제는 Haiku만 쓰기로 해서 같은 모델의 effort를 비교했습니다.")}
  {exp_block("실험 2. Few-shot 비교 (분류: 예시 없음 / 3건)", "few-shot 예시 3건 유무", "모델, 입력, 유형 정의표, 제약, CoT",
             "<div>" + bars("정확도", [("예시 없음", c['cls_v2_zeroshot']['accuracy'], False), ("예시 3건", c['cls_v2']['accuracy'], True)], "pct", 1)
             + bars("복수 유형 완전 일치", [("예시 없음", c['cls_v2_zeroshot']['labels_exact'], False), ("예시 3건", c['cls_v2']['labels_exact'], True)], "pct", 1) + "</div><div>"
             + bars("응답 시간 p50", [("예시 없음", c['cls_v2_zeroshot']['lat_p50'], False), ("예시 3건", c['cls_v2']['lat_p50'], True)], "sec", 3)
             + bars("1,000건당 비용", [("예시 없음", c['cls_v2_zeroshot']['cost_per_1k_usd'], False), ("예시 3건", c['cls_v2']['cost_per_1k_usd'], True)], "usd", 0.15) + "</div>",
             f"primary 정확도는 둘 다 {f(c['cls_v2']['accuracy'])}로 차이가 없었습니다. 예시가 없으면 복수 유형 하나를 더 붙이는 실수가 1건 있었습니다. 예시를 넣으면 입력 토큰은 늘지만 고정 system 프롬프트라 캐시로 읽혀서, 오히려 비용이 더 낮았습니다(예시가 없으면 추론 출력이 길어짐). <b>유형 정의표가 이미 경계를 충분히 설명해서 이 평가셋에서는 few-shot의 효과가 작았습니다.</b> 차이를 보려면 더 어려운 경계 사례가 필요합니다.", warn=True)}
  {exp_block("실험 3. Context 비교 (이력: 전체 원본 / 최근 90일 선별 요약)", "get_player_history가 돌려주는 이력", "모델, 필수 규칙(Rubric), 근거 조회 방식, 질문",
             three_bars(["score_v2_ctx_full", "score_v2"], ["전체 이력", "관련 정보 선별 (기준)"], 1),
             f"우선순위 정확도는 같았지만, 전체 이력을 주면 반복 위반 판단이 {f(sc['score_v2']['repeat_ok'])} → {f(sc['score_v2_ctx_full']['repeat_ok'])}로 떨어졌습니다. 유형을 알 수 없는 신고(\"xXSniperXx 신고요\")에서 모델이 과거 욕설 제재 이력을 보고 반복 위반으로 판단했습니다. 2024년 이력이 많은 Raven 문항 5건은 두 조건 모두 우선순위를 맞혔지만, 전체 이력 조건에서는 \"Raven 핵 의심\"의 기록 대조를 contradicted 대신 unverifiable로 판단한 오류가 1건 더 있었습니다. 선별 요약은 모델이 날짜를 계산할 필요가 없고 입력이 짧아서 <b>판단 오류 가능성과 토큰을 함께 줄입니다.</b> 그래서 선별을 유지했습니다.")}
</section>

<section>
  <h2>오답 분석</h2>
  <h3>최종 연결 평가({FINAL})에서 우선순위나 기록 대조가 틀린 문항</h3>
  {table(["id", "신고", "정답 / 예측"], wrong(FINAL, ["target_ok", "game_id_ok", "fact_ok"])) or "<p>없음</p>"}
  <p style="font-size:13px;color:var(--sub)">우선순위는 60건 모두 맞았습니다. 위 문항은 기록 대조(fact_check)만 정답과 다릅니다. 정상 스탯을 신고 반박 근거(contradicted)로 볼지, 확인 불가(unverifiable)로 볼지는 사람마다 갈리는 경계 사례입니다.</p>
  <h3>추출 오류가 다음 단계로 전파된 사례 (pipe_v2, 추출 v2 사용)</h3>
  {table(["id", "신고", "정답 / 예측"], [w for w in wrong("pipe_v2", ["target_ok", "fact_ok"]) if w[0] == "gm-014"])}
  <p>추출 v2가 대상을 "초보탈출이"로 뽑자 이력 조회가 실패했고, 매치 기록에서도 대상을 찾지 못해 기록 대조가 unverifiable로 바뀌었습니다. 우선순위는 규칙상 우연히 같은 \"보통\"이 나와 정답 처리됐지만, 운영자 화면에는 조회 사실이 비어 보입니다. 단독 평가에서는 작아 보인 추출 오류가 다음 단계의 근거를 잃게 만든다는 것을 연결 평가로 확인했습니다. 추출 v3로 고친 뒤 최종 연결 평가에서는 이 문항을 맞혔습니다.</p>
  <h3>정답 라벨 검토 결과</h3>
  <p><b>gm-042</b> "MT-58213 판에서 상대팀 한 명이 핵 쓰는 것 같은데 닉은 기억 안 나요": 평가셋은 대상이 특정되지 않아 unverifiable(낮음)로 정했습니다. 모델은 매치 기록에서 안티치트 플래그가 있는 상대팀 플레이어를 찾아 supported(높음)로 판단했습니다. 검토 결과 정답을 그대로 두기로 했습니다. 신고자가 대상을 특정하지 못하면 기록으로 대상을 추정하지 않고 검증 불가로 봅니다. 추정이 틀리면 엉뚱한 플레이어가 제재받을 수 있기 때문입니다. 이 문항은 규칙 추가 전 모든 실험에서 공통으로 틀렸고, 아래 규칙 추가 실험으로 고쳤습니다.</p>
</section>

<section>
  <h2>규칙 추가 실험: 대상 미기재 신고</h2>
  <p class="lead">gm-042의 정답 기준을 프롬프트 규칙으로 옮겼습니다. 한 번에 되지 않았고, 두 번째에 회귀 없이 고쳤습니다.</p>
  {table(["시도", "규칙을 넣은 위치와 내용", "우선순위 정확도 (연결 / 단독)", "결과"], [
    ["0. 규칙 없음", "-", f"{f(p['pipe_final']['accuracy'])} / {f(sc['score_v2_effort_low']['accuracy'])}", "gm-042만 틀림 (높음으로 판정)"],
    ["1. 넓은 규칙", "fact_check의 unverifiable 정의에 \"대상 닉네임이 없으면 unverifiable\" 추가", f"{f(p['pipe_final_target_rule']['accuracy'])} / {f(sc['score_v2_effort_low_target_rule']['accuracy'])}", "gm-042는 고쳐졌지만 <b>멀쩡하던 문항이 틀림</b>: 거래 신고(gm-048), 닉네임이 있는 신고(gm-055, gm-049)까지 검증 불가로 판단"],
    ["2. 범위를 좁힌 규칙", "Constraints에 별도 항목: 매치 신고 + 닉네임 없음일 때만 적용, 닉네임이 있거나 거래 신고면 적용 안 함, \"OOO 신고합니다\"의 OOO은 대상", f"<b>{f(p['pipe_final_target_rule2']['accuracy'])} / {f(sc['score_v2_low_target_rule_full']['accuracy'])}</b>", "gm-042 고쳐짐, 회귀 없음"],
  ])}
  <div class="verdict warn">규칙 한 줄도 다른 판단에 번집니다. 1차 규칙은 판정 기준(unverifiable 정의) 자체를 바꿔서 모델이 전반적으로 소극적이 됐습니다. 원래 "버그헌터 신고합니다"를 자기소개로 읽을지 망설이던 문항(gm-055)이 그 망설임 때문에 검증 불가로 넘어갔습니다. <b>고친 문항만 보지 않고 60건 전체를 다시 돌려 문항 단위로 이전 실험과 비교해야</b> 이런 회귀를 잡을 수 있습니다. 2차에서는 적용 조건과 예외를 명시해 범위를 좁혔습니다.</div>
</section>

<section>
  <h2>한계와 다음 실험</h2>
  <ul>
    <li><b>천장 효과:</b> v2 이후 정확도가 98~100%이고 최종은 60건 모두 맞혀서 실험 간 차이가 작게 보입니다. 평가셋과 프롬프트를 같은 사람이 함께 만들어서 실제보다 쉬울 수 있습니다. 프롬프트 개선에 쓰지 않은 별도 평가셋(실제 신고 문장)으로 다시 확인해야 합니다.</li>
    <li><b>표본 크기:</b> 60건이라 1문항이 1.7%p입니다. effort 실험의 기록 대조 차이(1~2문항)는 반복 실행해서 흔들림을 확인해야 합니다.</li>
    <li><b>정답 주관성:</b> E2(행위 구체성), E3(시점), fact_check의 일부(정상 스탯을 반박 근거로 볼지)는 사람마다 판단이 갈립니다. 우선순위는 이 값들에서 규칙으로 계산했습니다.</li>
    <li><b>규칙 과적합:</b> 대상 미기재 규칙은 gm-042를 보고 만들었습니다. 같은 평가셋으로만 확인했으므로, 닉네임 없는 신고를 새로 모아 별도로 확인해야 합니다.</li>
    <li><b>다음 후보:</b> 프롬프트 개선에 쓰지 않은 새 평가셋(대상 미기재·거래·자기소개가 섞인 신고 포함), 더 어려운 분류 경계 사례로 few-shot 재실험, 신고 이력이 많은 플레이어를 늘려 Context 실험 강화.</li>
  </ul>
</section>
"""

page = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>게임 신고 서비스 평가 결과</title><style>{CSS}</style></head><body><main>{body}</main></body></html>"""
(HERE / "report.html").write_text(page, encoding="utf-8")
print("written", HERE / "report.html", len(page))
