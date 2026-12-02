"""평가 결과 → 오답 분석 페이지 (Desktop/심화/1주차/03_실습_결과/튜닝_결과.html).

results/summary.csv의 실험들과 각 실험의 문항별 결과를 읽어, 태스크별 지표·약점(함정·비틀기·유형별)·오답 예시를 보여 준다.
    ..\\venv\\Scripts\\python.exe -X utf8 eval\\build_lostark_report.py
"""
import csv
import html
import json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
RES = HERE / "results"
OUT = Path(r"C:\Users\suteagy\Desktop\심화\1주차\03_실습_결과\튜닝_결과.html")
G = {json.loads(l)["id"]: json.loads(l) for l in open(HERE.parent / "eval_design" / "lostark_eval.jsonl", encoding="utf-8")}
CX = {json.loads(l)["id"]: json.loads(l) for l in open(HERE.parent / "eval_design" / "lostark_codex_100.jsonl", encoding="utf-8")}
ALL9 = ["primary_ok", "secondary_ok", "mismatch_ok", "related_id_ok", "target_ok", "target_unknown_ok", "occurred_date_ok", "fact_ok", "priority_ok"]
FACT_KO = {"unverifiable": "확인 불가", "contradicted": "기록과 다름", "supported": "기록이 뒷받침"}


def is_main_dev(r: dict) -> bool:
    """튜닝 비교에 쓰는 실행: 본 평가셋 dev 100건 (test·추가 100건·동작 확인용 실행 제외)."""
    return r["split"] == "dev" and "codex100" not in r["run_id"] and not r["run_id"].startswith(("smoke", "review_"))


def rows_of(run_id: str) -> list[dict]:
    return [json.loads(l) for l in open(RES / f"{run_id}.jsonl", encoding="utf-8")]


def final_section(runs: list[dict]) -> str:
    """최종 확인: 튜닝에 안 쓴 test 200건 + 추가 100건. 핵심 판정 3칸과 9칸 완전 일치, 정답 종류별 정답률."""
    want = [("hl_pipe_final_dev", "dev 100 (튜닝용, 직전 조합 cv2-ev2-sv3)", G),
            ("hl_pipe_final_test", "test 200 · 최초 1회", G),
            ("hl_pipe_final_test_t15fix", "test 200 · 함정 T15 데이터 오류 4건 수정 후 그 4건만 재측정", G),
            ("hl_pipe_final_codex100", "추가 100 (Codex 작성, 확인 불가 80건) · 판단 보류 점검", CX)]
    have = {r["run_id"]: r for r in runs}
    body = ""
    for rid, lab, gold in want:
        if rid not in have:
            continue
        rs = rows_of(rid)
        n = len(rs)
        core = sum(bool(r["correct"]) for r in rs) / n
        all9 = sum(r["error"] is None and all(r.get(k) for k in ALL9) for r in rs) / n
        by = defaultdict(list)
        for r in rs:
            by[gold[r["id"]]["gold"]["fact_check"]].append(r)
        cls_cells = "".join(f"<td class='{color(sum(bool(x['fact_ok']) for x in by[k]) / len(by[k]))}'>{pct1(sum(bool(x['fact_ok']) for x in by[k]) / len(by[k]))}"
                            f"<div class='sub'>{len(by[k])}건</div></td>" if by[k] else "<td>-</td>" for k in FACT_KO)
        sr = have[rid]
        u = defaultdict(int)
        for r in rs:
            for k, v in (r.get("usage") or {}).items():
                u[k] += v
        tot = u["input"] + u["cache_read"] + u["cache_write"]
        hit = f"{u['cache_read'] / tot * 100:.1f}%" if tot else "-"
        body += (f"<tr><td><b>{e(lab)}</b><div class='sub'>{e(rid)}</div></td><td class='{color(core)}'><b>{pct1(core)}</b></td><td class='{color(all9)}'><b>{pct1(all9)}</b></td>"
                 f"<td class='{color(sr['high_recall'])}'>{pct1(sr['high_recall'])}</td>{cls_cells}<td>{e(sr['p50'])}초</td><td>{hit}</td></tr>")
    return f"""<section><h2>최종 확인: 튜닝에 안 쓴 데이터</h2>
<p class='sub'>최종 조합 = 분류 v2 · 추출 v3 · 채점 v3c(자기 검증). test는 튜닝에 한 번도 쓰지 않았고 1회만 측정했다. 이후 함정 T15('길드원 선물') 신고 글이 깨진 것을 발견해(우편은 남이 볼 수 없는데 '봤다'고 쓴 시나리오, 이름·번호 뒤섞임) 세 경로(길드 채팅에서 봄·받은 사람이 자랑함·신고자가 받은 사람)로 고치고 그 4건만 다시 쟀다.</p>
<div class='tbl'><table><tr><th>데이터</th><th>핵심 판정 3칸<div class='sub'>대표 유형·사실 확인·우선순위</div></th><th>9칸 완전 일치<div class='sub'>분류 3 + 추출 4 + 채점 2</div></th><th>'높음' 찾아냄</th>
<th>사실 확인 정답률<br>{FACT_KO['unverifiable']}</th><th>{FACT_KO['contradicted']}</th><th>{FACT_KO['supported']}</th><th>p50</th><th>캐시 적중률<div class='sub'>입력 토큰 중 캐시 읽기</div></th></tr>{body}</table></div>
<p class='sub'>정답 종류별 정답률을 따로 보는 이유: 모델이 대부분을 '확인 불가'로 찍어도 확인 불가가 많은 평가셋에서는 정답률이 높게 나온다. 추가 100건에서 예측 분포가 정답 분포(80/10/10)와 같아, 찍기는 없었다. 추가 100건은 함정이 적어 test보다 쉽다(보조 근거로만 쓴다).</p>
<p class='sub'>캐시 적중률(Prefix cache): 고정 system 프롬프트와 도구 정의를 앞에, 바뀌는 신고 입력을 뒤에 둬서 앞부분을 캐시에서 다시 읽는다. 헤드리스는 캐시 지점을 Claude Code가 자동으로 정한다. test가 dev보다 낮은 건 캐시를 새로 쓴(cache_write) 양이 많았기 때문이다. 왜 많았는지(캐시 만료 시간, 병렬 실행 등)는 따로 확인하지 않았다.</p></section>"""


def ablation_section(runs: list[dict]) -> str:
    """빼 보기 실험: 최종 채점 v3에서 기법을 하나씩 뺀다 (헤드리스, dev, 2회 평균)."""
    vers = [("v3", "최종 v3 (Rubric + Grounding)"), ("v2", "Grounding 뺌 (= v2)"), ("v1g", "Rubric 뺌 (기본 + Grounding)")]
    rows, base = "", None
    for v, lab in vers:
        rs = [r for r in runs if r["task"] == "score" and r["run_id"].startswith(f"hl_score_{v}_dev")]
        if not rs:
            continue
        m = {k: _mean(rs, k)[0] for k in ("accuracy", "fact_ok", "priority_ok")}
        base = base or m
        d = "" if m is base else f"<div class='down'>{(m['accuracy'] - base['accuracy']) * 100:+.1f}%p</div>"
        rows += (f"<tr><td><b>{lab}</b> <small>{len(rs)}회 평균</small></td><td class='{color(m['accuracy'])}'>{m['accuracy'] * 100:.1f}%{d}</td>"
                 f"<td class='{color(m['fact_ok'])}'>{m['fact_ok'] * 100:.1f}%</td><td class='{color(m['priority_ok'])}'>{m['priority_ok'] * 100:.1f}%</td></tr>")
    return f"""<section><h2>빼 보기 실험 (Ablation)</h2>
<p class='sub'>기법을 쌓은 순서(v1 → v2 → v3)대로 보면 앞에 넣은 기법이 공을 더 가져갈 수 있다. 그래서 최종 버전에서 하나씩 빼서 떨어지는 만큼을 쟀다. dev 100건, 헤드리스, 2회 평균.</p>
<div class='tbl'><table><tr><th>채점 프롬프트</th><th>정답률</th><th>사실 확인</th><th>우선순위</th></tr>{rows}</table></div>
<p class='sub'>쌓은 순서로 본 효과(Rubric +50%p, Grounding +7%p)와 뺐을 때 떨어진 크기(−50.5%p, −6.5%p)가 거의 같다. Rubric을 빼면 우선순위가, Grounding을 빼면 사실 확인이 떨어져 맡은 칸도 나뉜다.</p></section>"""


def judge_section() -> str:
    path = RES / "judge_summary.csv"
    if not path.exists():
        return ""
    js = {r["run_id"]: r for r in csv.DictReader(open(path, encoding="utf-8-sig"))}
    lab = {"hl_score_v3_dev": "채점 v3 · dev (자기 검증 없음)", "hl_score_v3c_dev": "채점 v3c · dev (자기 검증)", "hl_pipe_final_test": "최종 조합 · test 200"}
    rows = ""
    for rid, l in lab.items():
        a, b = js.get(rid), js.get(f"{rid}@심사v2")
        rows += (f"<tr><td><b>{l}</b></td><td>{pct1(a['faithful_rate']) + ' · ' + a['unsupported_claims'] + '개' if a else '-'}</td>"
                 f"<td class='{color(b['faithful_rate']) if b else ''}'>{pct1(b['faithful_rate']) + ' · ' + b['unsupported_claims'] + '개' if b else '-'}</td></tr>")
    return f"""<section><h2>요약 근거 충실도 (자기 검증 효과)</h2>
<p class='sub'>정답률은 판정만 보므로, 운영자가 읽는 요약에 근거 없는 말이 섞여도 드러나지 않는다. 그래서 요약마다 근거 없는 주장이 있는지 LLM(Haiku)으로 심사했다. 값 = 근거 없는 주장이 하나도 없는 요약 비율 · 근거 없는 주장 수.</p>
<div class='tbl'><table><tr><th>실행</th><th>심사 v1</th><th>심사 v2</th></tr>{rows}</table></div>
<p class='sub'>심사 v1은 판정·분류 결과·우선순위 정책을 몰라서 "우선순위는 높음" 같은 정당한 말까지 근거 없음으로 잡았다(오답의 약 절반). 심사 v2는 이 셋을 함께 준다. 심사도 같은 Haiku라 사람 판단과 맞춰 보는 검증이 아직 남아 있다.</p></section>"""
TRAPS = {"T01": "친구끼리 장난 욕", "T02": "신고자가 먼저 욕함", "T03": "초성·변형 욕", "T04": "피해자가 제3자", "T05": "초보 실수",
         "T06": "탈주했지만 접속 끊김", "T09": "구매자 착각", "T10": "버스 진행됨", "T11": "선입금 기록 없음", "T12": "열심인 유저",
         "T13": "가족·PC방 같은 IP", "T15": "길드원 선물", "T16": "본캐→부캐", "T18": "우연한 버그 1회", "T20": "정상 무적 스킬",
         "T22": "감정 호소만", "T23": "운영 건의", "T24": "심한 욕(패드립)", "T25": "오래된 같은 유형 제재", "T26": "유형 짝(대표 정하기)",
         "①": "섞인 유형", "④": "기록이 주장과 다름", "⑤": "겉보기와 진짜 유형 다름", "-": "함정 없음"}
MODS = {"missing_target": "② 대상 모름", "wrong_id": "③ 번호 틀림", "slang": "⑥ 은어", "form_mismatch": "폼 유형 다름", "(없음)": "비틀기 없음"}
e = lambda v: html.escape("" if v is None else str(v))
TASK_KO = {"cls": "분류", "ext": "추출", "score": "조회·채점", "pipe": "연결(전체)"}
METRICS = {"cls": [("primary_ok", "대표 유형"), ("secondary_ok", "함께 해당"), ("mismatch_ok", "신고유형 다름")],
           "ext": [("related_id_ok", "번호"), ("target_ok", "대상"), ("target_unknown_ok", "대상 모름"), ("occurred_date_ok", "날짜")],
           "score": [("fact_ok", "사실 확인"), ("priority_ok", "우선순위"), ("high_recall", "'높음' 찾아냄")],
           "pipe": [("primary_ok", "대표 유형"), ("target_ok", "대상"), ("fact_ok", "사실 확인"), ("priority_ok", "우선순위"), ("high_recall", "'높음' 찾아냄")]}


def pct(v):
    return "-" if v in (None, "") else f"{float(v) * 100:.0f}%"


def pct1(v):
    return "-" if v in (None, "") else f"{float(v) * 100:.1f}%"


def color(v):
    if v in (None, ""):
        return ""
    v = float(v)
    return "good" if v >= 0.9 else ("mid" if v >= 0.7 else "bad")


def bars(groups: dict, names: dict) -> str:
    rows = sorted(groups.items(), key=lambda kv: (kv[1]["acc"] if kv[1]["acc"] is not None else 1))
    return "".join(f"<div class='bar'><span class='lab'>{e(names.get(k, k))} <small>{v['n']}건</small></span>"
                   f"<span class='track'><span class='fill {color(v['acc'])}' style='width:{(v['acc'] or 0) * 100:.0f}%'></span></span>"
                   f"<span class='num'>{pct(v['acc'])}</span></div>" for k, v in rows)


def errors(run_id: str, task: str, k: int = 8) -> str:
    rows = [json.loads(l) for l in open(RES / f"{run_id}.jsonl", encoding="utf-8")]
    bad = [r for r in rows if not r["correct"]]
    out = []
    for r in bad[:k]:
        g = G[r["id"]]
        gold, pred = g["gold"], []
        if "cls" in r and not r.get("primary_ok", True) or "cls" in r and not r.get("secondary_ok", True):
            pred.append(f"분류: 정답 <b>{e(gold['primary'])}</b>{' +' + e(','.join(gold['secondary'])) if gold['secondary'] else ''} → 예측 <b>{e(r['cls']['primary'])}</b>{' +' + e(','.join(r['cls']['secondary'])) if r['cls']['secondary'] else ''}")
        if "ext" in r:
            for f, lab in (("related_id", "번호"), ("target", "대상"), ("occurred_date", "날짜")):
                if not r.get(f"{f}_ok", True):
                    pred.append(f"추출 {lab}: 정답 <b>{e(gold.get(f))}</b> → 예측 <b>{e(r['ext'].get(f))}</b>")
        if "score" in r and not (r.get("fact_ok") and r.get("priority_ok")):
            pred.append(f"채점: 정답 <b>{e(gold['fact_check'])} / {e(gold['priority'])}</b> → 예측 <b>{e(r['score']['fact_check'])} / {e(r['score']['priority'])}</b>"
                        f"<div class='why'>모델 요약: {e(r['score']['fact_summary'])}</div>")
        if r["error"]:
            pred.append(f"오류: {e(r['error'])}")
        out.append(f"<div class='err'><div class='top'><b>{r['id']}</b> <span class='b'>{e(r['difficulty'])}</span> <span class='b'>{e(TRAPS.get(r['trap'] or '-', r['trap']))}</span>"
                   f"{''.join(f'<span class=b>{e(MODS[m])}</span>' for m in r['mods'])}</div>"
                   f"<div class='say'>폼 유형: {e(g['form']['type'])} · 번호: {e(g['form']['related_id'] or '-')} · 대상: {'모름' if g['form']['target_unknown'] else e(g['form']['target'] or '-')}<br>“{e(g['form']['detail'])}”</div>"
                   f"{'<br>'.join(pred)}</div>")
    return f"<p class='sub'>틀린 {len(bad)}건 중 {min(k, len(bad))}건</p>" + "".join(out)


def _mean(rs, k):
    xs = [float(r[k]) for r in rs if r.get(k) not in (None, "")]
    return (sum(xs) / len(xs), min(xs), max(xs)) if xs else None


def _item_rates(rs):
    """반복 실행을 합쳐 문항별 정답 비율 (0~1)."""
    acc = defaultdict(list)
    for r in rs:
        for l in open(RES / f"{r['run_id']}.jsonl", encoding="utf-8"):
            x = json.loads(l)
            acc[x["id"]].append(bool(x["correct"]))
    return {k: sum(v) / len(v) for k, v in acc.items()}


def compare_section(groups) -> str:
    blocks = []
    for task in ("cls", "ext", "score", "pipe"):
        vs = [v for (t, v) in groups if t == task]
        if len(vs) < 2:
            continue
        keys = [("accuracy", "정답률")] + METRICS[task] + [("p50", "p50(초)"), ("cost_total", "비용($)")]
        head = "".join(f"<th>{lab}</th>" for _, lab in keys)
        base = groups[(task, vs[0])]
        rows = ""
        for v in vs:
            rs = groups[(task, v)]
            cells = ""
            for k, _ in keys:
                m = _mean(rs, k)
                if m is None:
                    cells += "<td>-</td>"; continue
                mb = _mean(base, k)
                isp = k not in ("p50", "cost_total")
                val = f"{m[0] * 100:.0f}%" if isp else f"{m[0]:.2f}" if k == "p50" else f"{m[0]:.3f}"
                rng_ = f"<div class='sub'>{m[1] * 100:.0f}~{m[2] * 100:.0f}%</div>" if isp and len(rs) > 1 else ""
                d = ""
                if v != vs[0] and mb:
                    dd = (m[0] - mb[0]) * (100 if isp else 1)
                    good = dd > 0 if isp else dd < 0
                    d = f"<div class='{'up' if good else 'down'}'>{'+' if dd > 0 else ''}{dd:.0f}{'%p' if isp else ''}</div>" if isp else f"<div class='sub'>{'+' if dd > 0 else ''}{dd:.2f}</div>"
                cells += f"<td class='{color(m[0]) if isp else ''}'>{val}{rng_}{d}</td>"
            note = rs[0]["note"]
            rows += f"<tr><td><b>{e(v)}</b> <small>{len(rs)}회 평균</small><div class='sub'>{e(note)}</div></td>{cells}</tr>"
        # 함정별 비교 (반복 평균)
        prev = vs[-2]  # 함정·문항 변화는 직전 버전 → 최신 버전
        ra, rb = _item_rates(groups[(task, prev)]), _item_rates(groups[(task, vs[-1])])
        bytrap = defaultdict(list)
        for i, g in G.items():
            if i in ra and i in rb:
                bytrap[g["trap"] or "-"].append((ra[i], rb[i]))
        trows = sorted(((t, len(x), sum(a for a, _ in x) / len(x), sum(b for _, b in x) / len(x)) for t, x in bytrap.items()), key=lambda z: z[3] - z[2])
        ttab = "".join(f"<tr><td>{e(TRAPS.get(t, t))}</td><td>{n}</td><td class='{color(a)}'>{a * 100:.0f}%</td><td class='{color(b)}'>{b * 100:.0f}%</td>"
                       f"<td class='{'up' if b > a else 'down' if b < a else ''}'>{'+' if b > a else ''}{(b - a) * 100:.0f}%p</td></tr>" for t, n, a, b in trows)
        fixed = [i for i in ra if i in rb and ra[i] < 0.5 <= rb[i]]
        broke = [i for i in ra if i in rb and ra[i] >= 0.5 > rb[i]]
        blocks.append(f"""<h3>{TASK_KO[task]}: {' → '.join(e(v) for v in vs)}</h3><p class='sub'>표의 변화(%p)는 {e(vs[0])} 대비.</p>
<div class='tbl'><table><tr><th>버전</th>{head}</tr>{rows}</table></div>
<div class='cols'><div><h4>함정별 변화 ({e(prev)} → {e(vs[-1])}, 반복 평균)</h4><div class='tbl'><table><tr><th>함정</th><th>건수</th><th>{e(prev)}</th><th>{e(vs[-1])}</th><th>변화</th></tr>{ttab}</table></div></div>
<div><h4>문항 단위 변화 ({e(prev)} → {e(vs[-1])})</h4><p>고쳐진 문항 <b class='up'>{len(fixed)}건</b> · 새로 틀린 문항 <b class='down'>{len(broke)}건</b></p>
<p class='sub'>고쳐짐: {', '.join(fixed) or '-'}</p><p class='sub'>새로 틀림: {', '.join(broke) or '-'}</p>
<p class='sub'>반복 실행이 있으면 문항별로 맞은 비율이 절반 이상이면 '맞음'으로 셌다.</p></div></div>""")
    if not blocks:
        return ""
    return "<section><h2>버전 비교</h2><p class='sub'>같은 dev 100건. 조회·채점은 결과가 흔들려서 같은 설정을 2번 돌려 평균과 범위(최저~최고)를 함께 적었다.</p>" + "".join(blocks) + "</section>"


def label(r: dict) -> str:
    """표에 쓰는 버전 이름. 실행 방식(API/헤드리스)과 effort가 다르면 다른 버전으로 센다."""
    v = r["variant"]
    if r["task"] == "single":
        v = f"{v} 한 번 호출"
    if r["run_id"].startswith("hl_"):
        v += " (헤드리스" + (", effort medium" if "_med" in r["run_id"] else "") + ")"
    return v


def main():
    all_runs = list(csv.DictReader(open(RES / "summary.csv", encoding="utf-8-sig")))
    runs = [r for r in all_runs if is_main_dev(r)]
    abl = [r for r in runs if r["task"] == "score"]  # 빼 보기 절은 v3·v2·v1g 헤드리스 실행을 쓴다
    runs = [r for r in runs if not r["run_id"].startswith(("hl_score_v2_dev", "hl_score_v1g_dev"))]  # 빼 보기 실행은 버전 비교에서 제외
    for r in runs:
        r["variant"] = label(r)
        if r["task"] == "single":  # 한 번 호출 버전은 3단계 연결과 같은 표에서 비교
            r["task"] = "pipe"
    latest = {}
    for r in runs:
        latest.setdefault((r["task"], r["variant"], r["split"]), r)  # 버전별 첫 실행을 대표로 표에 (반복은 비교 절에서 평균)
    groups = defaultdict(list)
    for r in runs:
        groups[(r["task"], r["variant"])].append(r)
    secs = [final_section(all_runs), ablation_section(abl), judge_section(), compare_section(groups)]
    for task in ("cls", "ext", "score", "pipe"):
        trs = [r for (t, *_), r in latest.items() if t == task]
        if not trs:
            continue
        head = "".join(f"<th>{lab}</th>" for _, lab in METRICS[task])
        body = "".join(f"<tr><td><b>{e(r['variant'])}</b> <small>{e(r['split'])} {e(r['n'])}건</small><div class='sub'>{e(r['note'])}</div></td>"
                       f"<td class='{color(r['accuracy'])}'><b>{pct(r['accuracy'])}</b></td>"
                       + "".join(f"<td class='{color(r[k])}'>{pct(r[k])}</td>" for k, _ in METRICS[task])
                       + f"<td>{e(r['p50'])}초</td><td>${float(r['cost_total']):.3f}</td></tr>" for r in trs)
        last = trs[-1]
        s = json.load(open(RES / f"{last['run_id']}_summary.json", encoding="utf-8"))
        conf = ""
        if s.get("confusion_primary"):
            conf += "<h4>분류 착각 (정답 → 예측)</h4>" + "".join(f"<span class='b'>{e(k)} ×{v}</span> " for k, v in s["confusion_primary"].items())
        if s.get("confusion_fact"):
            conf += "<h4>사실 확인 (정답 → 예측)</h4>" + "".join(f"<span class='b {'' if k.split(' → ')[0] == k.split(' → ')[1] else 'x'}'>{e(k)} ×{v}</span> " for k, v in sorted(s["confusion_fact"].items()))
            conf += "<h4>우선순위 (정답 → 예측)</h4>" + "".join(f"<span class='b {'' if k.split(' → ')[0] == k.split(' → ')[1] else 'x'}'>{e(k)} ×{v}</span> " for k, v in sorted(s["confusion_priority"].items()))
        secs.append(f"""<section><h2>{TASK_KO[task]}</h2>
<div class='tbl'><table><tr><th>버전</th><th>정답률</th>{head}<th>p50</th><th>비용</th></tr>{body}</table></div>
<p class='sub'>정답률 기준: {'대표 유형' if task == 'cls' else '네 칸 모두' if task == 'ext' else '사실 확인과 우선순위 둘 다' if task == 'score' else '대표 유형·사실 확인·우선순위 모두'}. 아래는 최신 버전({e(last['variant'])}) 기준.</p>
<div class='cols'><div><h4>함정별</h4>{bars(s['by_trap'], TRAPS)}</div><div><h4>비틀기 요인별</h4>{bars(s['by_mod'], MODS)}<h4>신고 유형별</h4>{bars(s['by_type'], {})}<h4>난이도별</h4>{bars(s['by_difficulty'], {})}</div></div>
{conf}<details><summary>오답 예시 보기</summary>{errors(last['run_id'], task)}</details></section>""")

    total = sum(float(r["cost_total"]) for r in all_runs if not r["run_id"].startswith("hl_"))
    total_hl = sum(float(r["cost_total"]) for r in all_runs if not r["run_id"].startswith(("cls_", "ext_", "score_", "pipe_")))
    doc = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>튜닝 결과</title><style>
:root{{--bg:#f6f7f4;--card:#fff;--ink:#1d2327;--sub:#5b6670;--line:#d9dcd6;--good:#0f7b72;--gs:#e3f2ef;--mid:#c8611b;--ms:#fbeee2;--bad:#b3261e;--bs:#fbe6e4;--code:#f0f1ec}}
@media (prefers-color-scheme: dark){{:root:not([data-theme="light"]){{--bg:#15191c;--card:#1d2327;--ink:#e7eaec;--sub:#a3adb5;--line:#3a434a;--good:#4fc1b5;--gs:#183531;--mid:#f0995a;--ms:#3a2a1d;--bad:#f08a80;--bs:#3d1f1c;--code:#252c31;color-scheme:dark}}}}
:root[data-theme="dark"]{{--bg:#15191c;--card:#1d2327;--ink:#e7eaec;--sub:#a3adb5;--line:#3a434a;--good:#4fc1b5;--gs:#183531;--mid:#f0995a;--ms:#3a2a1d;--bad:#f08a80;--bs:#3d1f1c;--code:#252c31;color-scheme:dark}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font-family:"Pretendard","Malgun Gothic",system-ui,sans-serif;font-size:15.5px;line-height:1.65}}
main{{max-width:1100px;margin:0 auto;padding:26px 16px 70px}}h1{{font-size:26px;margin:0 0 4px}}h2{{margin:0 0 8px}}h4{{margin:14px 0 6px}}.sub{{color:var(--sub);font-size:13.5px;margin:4px 0}}
section{{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:18px 20px;margin-bottom:18px;min-width:0}}
.tbl{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:14.5px}}th,td{{border:1px solid var(--line);padding:6px 9px;text-align:center}}th{{background:var(--code)}}td:first-child{{text-align:left}}
td.good{{background:var(--gs);color:var(--good)}}td.mid{{background:var(--ms);color:var(--mid)}}td.bad{{background:var(--bs);color:var(--bad)}}
.cols{{display:grid;grid-template-columns:1fr 1fr;gap:20px}}@media (max-width:760px){{.cols{{grid-template-columns:1fr}}}}
.bar{{display:grid;grid-template-columns:minmax(110px,1.3fr) 2fr 44px;gap:8px;align-items:center;font-size:13.5px;margin:3px 0}}.lab small{{color:var(--sub)}}
.track{{background:var(--code);border-radius:5px;height:12px;overflow:hidden}}.fill{{display:block;height:100%}}.fill.good{{background:var(--good)}}.fill.mid{{background:var(--mid)}}.fill.bad{{background:var(--bad)}}.num{{text-align:right}}
.up{{color:var(--good);font-weight:700}}.down{{color:var(--bad);font-weight:700}}h3{{margin:18px 0 6px}}
.b{{display:inline-block;border-radius:6px;padding:0 7px;font-size:12.5px;background:var(--code);margin:2px 0}}.b.x{{background:var(--bs);color:var(--bad)}}
details{{margin-top:12px}}summary{{cursor:pointer;font-weight:700}}.err{{border:1px solid var(--line);border-radius:10px;padding:10px 12px;margin:8px 0;font-size:14px}}
.say{{background:var(--bg);border-radius:8px;padding:6px 9px;margin:6px 0;font-size:13.5px}}.why{{color:var(--sub);font-size:13px;margin-top:3px}}
</style></head><body><main><h1>로스트아크 신고 · 태스크별 튜닝 결과</h1>
<p class="sub">튜닝 비교는 평가셋 dev 100건 기준이고, 맨 위 '최종 확인'만 test 200건과 추가 100건이다. API로 돌린 실행의 비용은 실제 청구액이고(합계 <b>${total:.2f}</b>), 2026-11-25부터 <b>(헤드리스)</b>라고 표시한 실행은 Claude Code 헤드리스 모드(claude -p, 구독 로그인)로 돌려 비용이 토큰 기준 추정치다(합계 약 ${total_hl:.2f}). 헤드리스는 호출마다 CLI 실행 시간이 붙어 p50이 2~3초 더 길다. 그래서 속도·비용은 같은 실행 방식끼리만 비교한다. 실험을 추가하면 <code>build_lostark_report.py</code>로 다시 만든다. 원본: <code>game_ops\\eval\\results\\</code></p>
{''.join(secs)}</main></body></html>"""
    OUT.write_text(doc, encoding="utf-8")
    print(OUT)


if __name__ == "__main__":
    main()
