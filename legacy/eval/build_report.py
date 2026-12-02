"""IT 문의 태스크 평가 결과(eval/results/*.csv)를 읽어 보고서 HTML(eval/report.html)을 만든다. API 호출 없음.

실행 (프로젝트 루트에서):
    .\\venv\\Scripts\\python.exe -X utf8 eval\\build_report.py
"""
import csv
import html
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
OUT = HERE / "report.html"
sys.path.insert(0, str(HERE))
from common_metrics import cost_summary, latency_summary  # noqa: E402

MODEL = "claude-haiku-5-5"

# (task, run_id, 요약 CSV, 라벨, 바꾼 것)
RUNS = [
    ("분류", "exp0_baseline_llm_cls", "cls", "cls v1", "베이스라인: 지시문 한 줄, 자연어 응답"),
    ("분류", "exp1b_llm_cls_v2_retry", "cls", "cls v2", "Markdown 구조 + few-shot 3개 + CoT + 빈 값 제약 (거절 재시도 2회)"),
    ("분류", "exp2_llm_cls_v3", "cls", "cls v3", "v2에서 빈 값 기준만 완화"),
    ("추출", "full_ext_v1", "ext", "ext v1", "베이스라인: 지시문 한 줄, 자연어 응답"),
    ("추출", "full_ext_v2", "ext", "ext v2", "Markdown 구조 + CoT + few-shot(추론 포함) + 없는 정보 null + 분류 결과 chaining"),
    ("스코어링", "full_score_v1", "score", "score v1", "베이스라인: 0~2점을 기준 없이 판정"),
    ("스코어링", "full_score_v2", "score", "score v2", "Rubric 지표 7개 + 규칙 기반 종합 점수 + CoT + 분류·추출 chaining"),
]
# 모델 비교 실험: 같은 프롬프트(분류 v2)에서 모델만 바꾼 Run. 히스토리 표와 따로 보여 준다.
MODEL_RUNS = [
    ("분류", "exp1b_llm_cls_v2_retry", "cls", "Haiku 5.5", "기준: claude-haiku-5-5"),
    ("분류", "full_cls_v2_gemini", "cls", "Gemini 3.1 Flash-Lite", "모델만 gemini-3.1-flash-lite로 변경"),
]
SUMMARY_FILES = {"cls": "cls_summary.csv", "ext": "ext_summary.csv", "score": "score_summary.csv"}
ACC_COL = {"cls": "accuracy", "ext": "strict_acc", "score": "total_acc"}


def read_csv(name):
    p = RES / name
    if not p.exists():
        return []
    with open(p, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def last_by_id(rows):
    out = {}
    for r in rows:
        out[r["id"]] = r
    return list(out.values())


def f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def pct(v):
    return f"{f(v) * 100:.1f}%"


def esc(s):
    return html.escape(str(s or ""))


summaries = {k: {r["run_id"]: r for r in read_csv(v)} for k, v in SUMMARY_FILES.items()}

def load_run(task, rid, kind, label, change):
    items = last_by_id(read_csv(f"{rid}_items.csv"))
    summ = summaries[kind].get(rid)
    if not items or not summ:
        return None
    model = summ.get("model") or MODEL
    n_correct = sum(1 for r in items if str(r.get("correct")) == "True")
    lat = latency_summary([f(r.get("latency_sec")) for r in items])
    cost = cost_summary(model, items, n_correct)
    toks = {k: sum(f(r.get(k)) for r in items) / len(items) for k in ("input_tokens", "cache_read_tokens", "output_tokens")}
    return dict(task=task, rid=rid, kind=kind, label=label, change=change, items=items, summ=summ, model=model,
                n=len(items), acc=f(summ[ACC_COL[kind]]), lat=lat, cost=cost, toks=toks,
                date=summ.get("started_at", "")[5:16])


runs = [r for r in (load_run(*x) for x in RUNS) if r]
model_runs = [r for r in (load_run(*x) for x in MODEL_RUNS) if r]
R = {r["rid"]: r for r in runs}


# ---------------------------------------------------------------- 스코어링 v2 파서 완화 재채점
def lenient_rescore(items):
    """'→ 빈 값'처럼 '점수' 단어 없이 쓴 지표 줄도 인정해 다시 채점. API 호출 없음."""
    import run_score_eval as rse
    rse.METRIC_LINE = re.compile(
        rf"^[ \t>*\-•]*\**\s*M([1-7])(?![0-9]).*{rse.ARROW}\s*\**\s*(?:점수)?(?P<rest>.*)$", re.M)
    ok = 0
    recovered = []
    for r in items:
        _, total, parsed = rse.parse_v2(r.get("raw_output", ""))
        gold = int(r["gold_total"])
        good = parsed and total == gold
        ok += good
        if r.get("parse_ok") != "True":
            recovered.append(dict(id=r["id"], q=r["question"], gold=gold, pred=total, good=good))
    return ok / len(items), recovered


lenient = None
if "full_score_v2" in R:
    lenient = lenient_rescore(R["full_score_v2"]["items"])


# ---------------------------------------------------------------- 조각들
def aux(r):
    s = r["summ"]
    if r["kind"] == "cls":
        return f"Macro F1 {f(s['macro_f1']):.3f}"
    if r["kind"] == "ext":
        return f"환각률 자산 {pct(s['asset_halluc_rate'])} · OS {pct(s['os_halluc_rate'])}"
    return f"Macro F1 {f(s['total_macro_f1']):.3f} · 파싱 실패 {pct(s['parse_fail_rate'])}"


def history_rows():
    out = []
    for r in runs:
        out.append(
            f"<tr><td><code>{esc(r['rid'])}</code></td><td>{esc(r['date'])}</td><td>{r['task']}</td><td>{esc(r['change'])}</td>"
            f"<td class='num'><b>{r['acc'] * 100:.1f}%</b></td><td>{aux(r)}</td>"
            f"<td class='num'>{r['lat']['p50']:.2f}초</td><td class='num'>{r['lat']['p95']:.2f}초</td>"
            f"<td class='num'>${r['cost']['cost_per_1k_usd']:.3f}</td><td class='num'>${r['cost']['cost_per_correct_usd'] * 1000:.3f}</td></tr>")
    return "".join(out)


def bars(title, key, fmt, getter):
    vals = [(r, getter(r)) for r in runs]
    mx = max((v for _, v in vals), default=1) or 1
    rows = []
    for r, v in vals:
        cls = "bf v2" if r["label"].endswith(("v2", "v3")) else "bf"
        rows.append(f"<div class='bar'><span class='bl'>{esc(r['label'])}</span><span class='bt'><span class='{cls}' style='width:{v / mx * 100:.1f}%'></span></span><span class='bv'>{fmt(v)}</span></div>")
    return f"<div class='chart'><div class='ct'>{title}</div>{''.join(rows)}</div>"


def task_pair(kind):
    return [r for r in runs if r["kind"] == kind]


def ext_detail():
    pair = task_pair("ext")
    if not pair:
        return ""
    cols = [("strict_acc", "strict (세 필드 모두)"), ("asset_acc_present", "자산번호: 값 있는 문항"),
            ("asset_acc_absent", "자산번호: 없다고 답함"), ("os_acc_present", "OS: 값 있는 문항"),
            ("os_acc_absent", "OS: 없다고 답함"), ("asset_halluc_rate", "자산번호 환각률 ↓"),
            ("os_halluc_rate", "OS 환각률 ↓"), ("symptom_kw_acc", "증상 키워드")]
    head = "".join(f"<th>{esc(r['label'])}</th>" for r in pair)
    body = "".join("<tr><td>" + name + "</td>" + "".join(f"<td class='num'>{pct(r['summ'][c])}</td>" for r in pair) + "</tr>" for c, name in cols)
    tags = {}
    for r in pair:
        for t in read_csv(f"{r['rid']}_by_tag.csv"):
            tags.setdefault(t["tag"], {"n": t["n"]})[r["label"]] = t["strict_acc"]
    tag_rows = "".join(
        f"<tr><td>{esc(t)}</td><td class='num'>{v['n']}</td>" + "".join(f"<td class='num'>{pct(v.get(r['label']))}</td>" for r in pair) + "</tr>"
        for t, v in tags.items())
    errs = {r["label"]: read_csv(f"{r['rid']}_errors.csv") for r in pair}
    err_html = []
    for label, rows in errs.items():
        lis = "".join(
            f"<tr><td><code>{esc(e['id'])}</code></td><td>{esc(e['question'])}</td><td>{esc(e['wrong_fields'])}</td>"
            f"<td>자산 {esc(e['gold_asset_id']) or '없음'} → {esc(e['pred_asset_id']) or '없음'}<br>OS {esc(e['gold_os']) or '없음'} → {esc(e['pred_os']) or '없음'}</td></tr>"
            for e in rows)
        err_html.append(f"<h3>{esc(label)} 틀린 문항 {len(rows)}개</h3>" + (f"<div class='tbl'><table><thead><tr><th>id</th><th>문의</th><th>틀린 필드</th><th>정답 → 예측</th></tr></thead><tbody>{lis}</tbody></table></div>" if rows else "<p>없음</p>"))
    return f"""
  <h3>필드별 정확도</h3>
  <div class="tbl"><table><thead><tr><th>지표</th>{head}</tr></thead><tbody>{body}</tbody></table></div>
  <h3>함정 유형별 strict 정확도</h3>
  <div class="tbl"><table><thead><tr><th>태그</th><th>n</th>{head}</tr></thead><tbody>{tag_rows}</tbody></table></div>
  {''.join(err_html)}"""


def score_detail():
    pair = task_pair("score")
    if not pair:
        return ""
    head = "".join(f"<th>{esc(r['label'])}</th>" for r in pair)
    cols = [("total_acc", "종합 점수 정확도", pct), ("total_macro_f1", "Macro F1", lambda v: f"{f(v):.3f}"),
            ("total_within1_rate", "±1 이내", pct), ("total_mae", "MAE ↓", lambda v: f"{f(v):.3f}"),
            ("parse_fail_rate", "파싱 실패(INVALID) ↓", pct), ("self_consistent_rate", "자기 일관성", pct)]
    body = "".join("<tr><td>" + name + "</td>" + "".join(f"<td class='num'>{fn(r['summ'][c]) if r['summ'].get(c, '') != '' else '—'}</td>" for r in pair) + "</tr>" for c, name, fn in cols)
    v2 = R.get("full_score_v2")
    metric_html = conf_html = len_html = ""
    if v2:
        mrows = read_csv("full_score_v2_by_metric.csv")
        metric_html = "<h3>v2 지표별 정확도 (M1~M7)</h3><div class='tbl'><table><thead><tr><th>지표</th><th>n</th><th>완전 일치</th><th>±1 이내</th></tr></thead><tbody>" + "".join(
            f"<tr><td>{m['metric'].upper()} {esc(m['name'])}</td><td class='num'>{m['n']}</td><td class='num'>{pct(m['exact_acc'])}</td><td class='num'>{pct(m['within1'])}</td></tr>" for m in mrows) + "</tbody></table></div>"
        conf = read_csv("full_score_v2_confusion.csv")
        if conf:
            keys = list(conf[0].keys())
            th = "".join(f"<th class='num'>{esc(k)}</th>" for k in keys[1:])
            trs = []
            for row in conf:
                g = row[keys[0]]
                tds = "".join(
                    f"<td class='num {'diag' if k == g else ('inv' if k == 'INVALID' and row[k] != '0' else '')}'>{row[k]}</td>" for k in keys[1:])
                trs.append(f"<tr><td><b>정답 {esc(g)}점</b></td>{tds}</tr>")
            conf_html = f"<h3>v2 혼동 행렬 (행=정답, 열=예측)</h3><div class='tbl'><table class='conf'><thead><tr><th></th>{th}</tr></thead><tbody>{''.join(trs)}</tbody></table></div>"
        if lenient:
            acc, rec = lenient
            n_ok = sum(1 for x in rec if x["good"])
            lis = "".join(
                f"<tr><td><code>{esc(x['id'])}</code></td><td>{esc(x['q'][:48])}</td><td class='num'>{x['gold']}</td><td class='num'>{x['pred'] if x['pred'] is not None else '—'}</td><td>{'<span class=ok>맞음</span>' if x['good'] else '<span class=ng>틀림</span>'}</td></tr>"
                for x in rec)
            len_html = f"""
  <div class="verdict warn">v2 오답 중 {len(rec)}건은 모델이 답을 냈는데 채점 스크립트가 읽지 못한 경우(INVALID)입니다. 적용 대상이 아닌 지표를 형식대로 <code>→ 점수 </code>로 비우지 않고 <code>→ 빈 값</code>이라고 적었고, 파서는 "점수"라는 단어가 있어야 지표 줄로 인식합니다. 이 형식도 인정하고 <b>기존 응답을 다시 채점만 하면</b>(API 재호출 없음) {len(rec)}건 중 {n_ok}건이 정답이고 정확도는 <b>{acc * 100:.0f}%</b>입니다. 형식 위반을 오답으로 볼지는 측정 규칙의 문제라 공식 수치는 그대로 두었습니다.</div>
  <details><summary>INVALID {len(rec)}건 다시 채점한 결과</summary><div class="tbl"><table><thead><tr><th>id</th><th>문의</th><th>정답</th><th>모델 종합 점수</th><th>재채점</th></tr></thead><tbody>{lis}</tbody></table></div></details>"""
    return f"""
  <h3>종합 점수 지표</h3>
  <div class="tbl"><table><thead><tr><th>지표</th>{head}</tr></thead><tbody>{body}</tbody></table></div>
  <p class="note">v1은 지표 없이 종합 점수만 내므로 자기 일관성은 v2만 있습니다.</p>
  {len_html}{conf_html}{metric_html}"""


def model_compare():
    if len(model_runs) < 2:
        return ""
    rows = "".join(
        f"<tr><td><b>{esc(r['label'])}</b><br><code>{esc(r['model'])}</code></td><td class='num'><b>{r['acc'] * 100:.1f}%</b></td>"
        f"<td class='num'>{f(r['summ']['macro_f1']):.3f}</td><td class='num'>{r['lat']['p50']:.2f}초</td><td class='num'>{r['lat']['p95']:.2f}초</td>"
        f"<td class='num'>{r['toks']['input_tokens']:.0f} / {r['toks']['output_tokens']:.0f}</td>"
        f"<td class='num'>${r['cost']['cost_per_1k_usd']:.3f}</td><td class='num'>${r['cost']['cost_per_correct_usd'] * 1000:.3f}</td></tr>"
        for r in model_runs)
    a, b = model_runs[0], model_runs[1]
    ia, ib = {x["id"]: x for x in a["items"]}, {x["id"]: x for x in b["items"]}
    only_a = [i for i in ia if i in ib and ia[i]["correct"] == "True" and ib[i]["correct"] != "True"]
    only_b = [i for i in ia if i in ib and ib[i]["correct"] == "True" and ia[i]["correct"] != "True"]

    def lst(ids, src):
        return "".join(f"<tr><td><code>{esc(i)}</code></td><td>{esc(src[i]['question'])}</td><td>{esc(src[i]['answer'])}</td>"
                       f"<td>{esc(ia[i]['predicted'] or ia[i]['error'][:30])}</td><td>{esc(ib[i]['predicted'] or ib[i]['error'][:30])}</td></tr>" for i in ids)
    th = f"<tr><th>id</th><th>문의</th><th>정답</th><th>{esc(a['label'])}</th><th>{esc(b['label'])}</th></tr>"
    refusal = {r["label"]: sum(1 for x in r["items"] if int(f(x.get("refusals"))) > 0) for r in model_runs}
    return f"""
<section>
  <h2>모델 비교: Haiku 5.5 vs Gemini 3.1 Flash-Lite</h2>
  <p class="lead">강의 p61 실험 1. 분류 v2 프롬프트, 평가셋 100문항, 거절 재시도 2회를 그대로 두고 <b>모델만</b> 바꿨습니다. 두 모델 모두 sampling 파라미터는 보내지 않았습니다.</p>
  <div class="tbl"><table><thead><tr><th>모델</th><th class="num">정확도</th><th class="num">Macro F1</th><th class="num">p50</th><th class="num">p95</th><th class="num">요청당 토큰 입력/출력</th><th class="num">1,000건당</th><th class="num">정답 1,000개당</th></tr></thead><tbody>{rows}</tbody></table></div>
  <p class="note">거절을 한 번 이상 받은 문항: {' · '.join(f'{k} {v}건' for k, v in refusal.items())}. 비용은 실제 청구액 기준입니다. Haiku 5.5는 유료(입력 $0.10·출력 $0.50 / 100만 토큰), Gemini 3.1 Flash-Lite는 <b>무료 등급 키</b>로 실행해 $0입니다. 무료 등급은 분당 호출 한도가 있어 실제 서비스 운영에는 맞지 않습니다. Gemini 출력 토큰에는 thinking 토큰을 더했습니다. 같은 한국어 문장도 모델마다 토크나이저가 달라 토큰 수가 다릅니다.</p>
  {gemini_latency_note()}
  <h3>{esc(a['label'])}만 맞힌 문항 {len(only_a)}개</h3>
  {f"<div class='tbl'><table><thead>{th}</thead><tbody>{lst(only_a, ia)}</tbody></table></div>" if only_a else "<p>없음</p>"}
  <h3>{esc(b['label'])}만 맞힌 문항 {len(only_b)}개</h3>
  {f"<div class='tbl'><table><thead>{th}</thead><tbody>{lst(only_b, ia)}</tbody></table></div>" if only_b else "<p>없음</p>"}
</section>"""


def gemini_latency_note():
    log = RES / "_console_full_cls_v2_gemini.txt"
    if not log.exists():
        return ""
    t = log.read_text(encoding="utf-8", errors="replace")
    n429, n5xx = len(re.findall(r"재시도 \d+\] HTTP 429", t)), len(re.findall(r"재시도 \d+\] HTTP 5\d\d", t))
    if not (n429 or n5xx):
        return ""
    return (f"<div class='verdict warn'>Gemini 응답 시간에는 분당 호출 한도 초과(HTTP 429) 재시도 {n429}회와 서버 오류(HTTP 5xx) 재시도 {n5xx}회의 대기 시간이 들어 있습니다. "
            "API 키의 사용 등급(무료·유료) 문제라 모델 속도와는 별개입니다. 그래서 평균·p95는 실제보다 크게 나오고, 대기가 거의 없는 <b>p50으로 비교하는 게 공정</b>합니다. "
            "유료 등급 키로 다시 재면 p95도 비교할 수 있습니다.</div>")


def kpis():
    tiles = []
    for kind, name in (("cls", "분류"), ("ext", "추출"), ("score", "스코어링")):
        pair = task_pair(kind)
        if not pair:
            continue
        best = pair[1] if len(pair) > 1 else pair[0]
        base = pair[0]
        tiles.append(f"<div class='kpi'><span class='kt'>{name} · {esc(best['label'])}</span><b>{best['acc'] * 100:.0f}%</b><span>베이스라인 {base['acc'] * 100:.0f}%에서 {(best['acc'] - base['acc']) * 100:+.0f}%p</span><span>p50 {best['lat']['p50']:.1f}초 · 1,000건당 ${best['cost']['cost_per_1k_usd']:.2f}</span></div>")
    return "".join(tiles)


def tradeoff_text():
    lines = []
    for kind, name in (("cls", "분류"), ("ext", "추출"), ("score", "스코어링")):
        pair = task_pair(kind)
        if len(pair) < 2:
            continue
        a, b = pair[0], pair[1]
        lines.append(f"<li><b>{name}</b>: 정확도 {a['acc'] * 100:.0f}% → {b['acc'] * 100:.0f}%, p50 {a['lat']['p50']:.1f}초 → {b['lat']['p50']:.1f}초 ({b['lat']['p50'] / max(a['lat']['p50'], 1e-9):.1f}배), 1,000건당 ${a['cost']['cost_per_1k_usd']:.2f} → ${b['cost']['cost_per_1k_usd']:.2f} ({b['cost']['cost_per_1k_usd'] / max(a['cost']['cost_per_1k_usd'], 1e-9):.1f}배)</li>")
    return "".join(lines)


page = f"""<!doctype html>
<html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>IT 문의 태스크 평가 결과</title>
<meta name="claude:viewport-fit-sides" content="cover">
<style>
/* 레이아웃: 단일 칼럼 보고서. 요약 → 개선 히스토리 → 속도·비용 → 태스크별 상세 → 측정 방법 */
:root{{--bg:#f5f6f3;--card:#fff;--ink:#1c2326;--sub:#5a676d;--line:#d8ddd9;--acc:#2a5f8f;--acc2:#b8641e;--bar:#cfdbe6;--v2:#2a5f8f;--good:#2c7a3c;--bad:#b23b3b;--code:#eceee9;--diag:#dcebdc;--inv:#f6e3d3}}
@media (prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--bg:#12171a;--card:#1a2125;--ink:#e4e8ea;--sub:#9eaab0;--line:#313a3f;--acc:#7fb3e0;--acc2:#eea063;--bar:#2a3a48;--v2:#7fb3e0;--good:#7fcf8a;--bad:#ef8a8a;--code:#232b30;--diag:#203a26;--inv:#3d2b1d;color-scheme:dark}}}}
:root[data-theme="dark"]{{--bg:#12171a;--card:#1a2125;--ink:#e4e8ea;--sub:#9eaab0;--line:#313a3f;--acc:#7fb3e0;--acc2:#eea063;--bar:#2a3a48;--v2:#7fb3e0;--good:#7fcf8a;--bad:#ef8a8a;--code:#232b30;--diag:#203a26;--inv:#3d2b1d;color-scheme:dark}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font-family:"Pretendard","Malgun Gothic",system-ui,sans-serif;line-height:1.65;font-size:15px}}
main{{max-width:1060px;margin:0 auto;padding-block:28px 60px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}}
h1{{font-size:27px;margin:0 0 6px;text-wrap:balance}} h2{{font-size:20px;margin:0 0 10px}} h3{{font-size:16px;margin:20px 0 6px}}
.lead{{color:var(--sub);margin:0 0 16px}} .note{{font-size:13px;color:var(--sub)}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px 22px;margin-bottom:18px;min-width:0}}
.kpis{{display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-top:14px}}
.kpi{{border:1px solid var(--line);border-radius:10px;padding:12px;display:flex;flex-direction:column;gap:2px}}
.kpi .kt{{font-size:13px;font-weight:600;color:var(--sub)}}
.kpi b{{font-size:28px;color:var(--acc);font-variant-numeric:tabular-nums;line-height:1.2}}
.kpi span{{font-size:13px;color:var(--sub)}}
.tbl{{overflow-x:auto}} table{{border-collapse:collapse;width:100%;font-size:14px;margin:8px 0}}
th,td{{border-bottom:1px solid var(--line);padding:7px 8px;text-align:left;vertical-align:top}}
th{{color:var(--sub);font-weight:600;font-size:13px;white-space:nowrap}}
.num{{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
table.conf{{max-width:520px}} td.diag{{background:var(--diag);font-weight:700}} td.inv{{background:var(--inv)}}
code{{background:var(--code);padding:1px 5px;border-radius:4px;font-size:13px}}
pre{{background:var(--code);padding:12px 14px;border-radius:8px;overflow-x:auto;font-size:13px;line-height:1.55}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:18px}} .grid2>div{{min-width:0}}
.chart{{margin:8px 0 12px}} .ct{{font-weight:600;font-size:13px;color:var(--sub);margin-bottom:4px}}
.bar{{display:grid;grid-template-columns:72px 1fr 64px;gap:8px;align-items:center;font-size:13px;margin:3px 0}}
.bt{{background:var(--code);border-radius:4px;height:14px;overflow:hidden}} .bf{{display:block;height:100%;background:var(--bar)}} .bf.v2{{background:var(--v2)}}
.bv{{text-align:right;font-variant-numeric:tabular-nums}}
.verdict{{border-left:4px solid var(--acc);padding:8px 12px;margin:12px 0;background:var(--code);border-radius:0 8px 8px 0}}
.warn{{border-left-color:var(--acc2)}}
.ok{{color:var(--good);font-weight:600}} .ng{{color:var(--bad);font-weight:600}}
details{{margin:10px 0}} summary{{cursor:pointer;font-weight:600}}
ul{{margin:6px 0;padding-left:20px}}
@media (max-width:760px){{.kpis,.grid2{{grid-template-columns:1fr}}}}
</style></head><body><main>
<header style="margin-bottom:18px">
  <h1>IT 문의 태스크 평가 결과</h1>
  <p class="lead">IT 헬프데스크 문의의 분류 · 정보 추출 · 스코어링을 태스크마다 평가셋 100문항으로 베이스라인(v1)과 고도화 버전을 비교했습니다. 품질과 함께 응답 시간(p50·p95)과 비용(1,000건당·정답당)을 같은 표에 기록했습니다. 모델은 모두 {MODEL}이고, 이 페이지의 숫자는 <code>eval/results</code>의 CSV에서 자동 생성했습니다.</p>
</header>

<section>
  <h2>요약</h2>
  <div class="kpis">{kpis()}</div>
  <ul style="margin-top:14px">{tradeoff_text()}</ul>
  <p class="note">고도화하면 정확도는 오르지만 few-shot·규칙으로 입력이, CoT로 출력이 길어져 느려지고 비싸집니다. 이 표가 있어야 "품질을 얻은 대가가 감수할 만한가"를 판단할 수 있습니다.</p>
</section>

<section>
  <h2>개선 히스토리</h2>
  <p class="lead">실험(Run) 하나를 한 줄로 기록했습니다(강의 p57 형식). 같은 태스크 안에서 위 줄과 비교해 프롬프트만 바꿨습니다.</p>
  <div class="tbl"><table><thead><tr><th>Run</th><th>일시</th><th>태스크</th><th>바꾼 것</th><th class="num">정확도</th><th>보조 지표</th><th class="num">p50</th><th class="num">p95</th><th class="num">1,000건당</th><th class="num">정답 1,000개당</th></tr></thead><tbody>{history_rows()}</tbody></table></div>
  <p class="note">정확도 정의: 분류=라벨 일치, 추출=자산번호·OS·증상 키워드 모두 일치(strict), 스코어링=종합 점수(0/1/2) 일치. 모든 Run은 거절(refusal) 응답을 최대 2회 재시도했습니다. 단 분류 v1은 재시도 없이 실행했고 거절이 없었습니다.</p>
</section>

<section>
  <h2>속도와 비용</h2>
  <div class="grid2"><div>
    {bars("정확도", "acc", lambda v: f"{v * 100:.0f}%", lambda r: r["acc"])}
    {bars("응답 시간 p50 (초)", "p50", lambda v: f"{v:.2f}", lambda r: r["lat"]["p50"])}
  </div><div>
    {bars("응답 시간 p95 (초)", "p95", lambda v: f"{v:.2f}", lambda r: r["lat"]["p95"])}
    {bars("1,000건당 비용 ($)", "cost", lambda v: f"${v:.3f}", lambda r: r["cost"]["cost_per_1k_usd"])}
  </div></div>
  <p class="note">진한 막대가 고도화 버전입니다. p50은 보통 사용자가 기다리는 시간, p95는 100명 중 가장 느린 5명이 기다리는 시간입니다.</p>
</section>

{model_compare()}

<section>
  <h2>정보 추출 상세</h2>
  <p class="lead">추출은 "없는 값을 지어내지 않는가"(환각률)가 핵심입니다. 평가셋 100문항 중 자산번호가 없는 문항 50개, OS가 없는 문항 60개를 넣었습니다.</p>
  {ext_detail()}
</section>

<section>
  <h2>스코어링 상세</h2>
  <p class="lead">스코어링은 점수에 순서가 있어서 완전 일치와 함께 ±1 이내, 평균 절대 오차(MAE)를 봅니다. v2는 지표 7개(M1~M7)를 따로 채점한 뒤 규칙으로 종합 점수를 계산합니다.</p>
  {score_detail()}
</section>

<section>
  <h2>속도·비용 측정 방법</h2>
<pre>응답 시간 = API 요청 1건의 왕복 시간 (거절 재시도 포함), 문항별로 기록 → p50·p95·최대
비용($)   = 입력 토큰 × 입력 단가 + 출력 토큰 × 출력 단가
            + 캐시 쓰기 × 입력 단가 × 1.25 + 캐시 읽기 × 입력 단가 × 0.1   (응답의 usage 값 사용)
            {MODEL}: 입력 $0.10 · 출력 $0.50 / 100만 토큰
1,000건당 = 총비용 ÷ 문항 수 × 1,000
정답당    = 총비용 ÷ 맞힌 문항 수      (표에는 정답 1,000개당으로 표시)</pre>
  <p class="note">계산은 <code>eval/common_metrics.py</code> 한 곳에서 하고 세 평가 스크립트가 같은 함수를 씁니다. 이 페이지는 <code>eval/build_report.py</code>가 문항별 CSV에서 다시 계산합니다. 단가는 추정치이며 바뀌면 <code>PRICES</code>만 고치면 됩니다.</p>
</section>
</main></body></html>
"""

OUT.write_text(page, encoding="utf-8")
print("written", OUT, len(page), "runs:", ", ".join(r["rid"] for r in runs))
