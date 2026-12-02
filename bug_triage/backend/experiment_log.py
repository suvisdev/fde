"""실험 기록: 돌릴 때마다 history.json에 한 줄 쌓고, 실험기록.md를 다시 만든다.
- 버전 비교표: 지표별 점수 + 직전 기록(같은 방식) 대비 변화
- 기록마다: 사용자가 적은 "바꾼 것과 이유" + 지시문이 실제로 어떻게 바뀌었는지(diff)"""
import difflib, json
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
HIST = HERE / "runs" / "history.json"
MD = HERE.parent / "실험기록.md"  # bug_triage/실험기록.md


def _avg_ext(s):
    v = [x for k, x in s["추출_칸별_일치율"].items() if x is not None]
    return round(sum(v) / len(v), 3) if v else None


def metrics(s):
    return {"전체(평균)": (s.get("전체") or {}).get("점수"), "분류": s["분류_정확도"], "분류 완전일치": s.get("분류_완전일치"), "추출(칸 평균)": _avg_ext(s), "완성도 정확": (s.get("정보_완성도") or {}).get("exact"), "우선순위 정확": s["우선순위"]["exact"],
            "우선순위 점수차": s["우선순위"]["mae_매긴것만"], "비용$": s["추정비용_usd"], "건당 초": s["건당_평균_시간초"]}


def append(version, mode, split, note, prompts, score, run_file):
    hist = json.loads(HIST.read_text(encoding="utf-8")) if HIST.exists() else []
    hist.append({"id": len(hist) + 1, "at": datetime.now().strftime("%Y-%m-%d %H:%M"), "version": version, "mode": mode,
                 "split": split, "note": note, "prompts": prompts, "metrics": metrics(score), "run_file": run_file,
                 "정답_종류": score.get("정답_종류")})
    HIST.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    render(hist)


def _fmt(v, prev, lower_better=False):
    if v is None:
        return "-"
    pct = isinstance(v, float) and v <= 1 and not lower_better
    s = f"{v * 100:.1f}%" if pct else f"{v}"
    if prev is None:
        return s
    d = v - prev
    if abs(d) < 1e-9:
        return s + " (=)"
    better = d < 0 if lower_better else d > 0
    arrow = "▲" if d > 0 else "▼"
    dv = f"{d * 100:+.1f}" if pct else f"{d:+.3g}"
    return f"{s} ({arrow}{dv}{' 좋아짐' if better else ' 나빠짐'})"


LOWER = {"우선순위 점수차", "비용$", "건당 초"}


def render(hist):
    lines = ["# 실험 기록", "", "돌릴 때마다 자동으로 쌓인다 (`experiment_log.py`). 괄호 안은 **같은 방식·같은 세트의 직전 기록** 대비 변화.", ""]
    cols = list(dict.fromkeys(k for h in hist for k in h["metrics"]))  # 나중에 생긴 지표도 표에
    lines += ["| # | 날짜 | 버전 | 방식 | 세트 | " + " | ".join(cols) + " | 바꾼 것 |", "|" + "---|" * (6 + len(cols))]
    prev_of = {}
    for h in hist:
        key = (h["mode"], h["split"])
        p = prev_of.get(key)
        cells = [_fmt(h["metrics"].get(c), p["metrics"].get(c) if p else None, c in LOWER) for c in cols]
        lines.append(f"| {h['id']} | {h['at']} | {h['version']} | {h['mode']} | {h['split']} | " + " | ".join(cells) + f" | {h['note'] or '-'} |")
        prev_of[key] = h
    lines += ["", "## 기록별 상세", ""]
    prev_of = {}
    for h in hist:
        key = (h["mode"], h["split"])
        p = prev_of.get(key)
        lines += [f"### #{h['id']} {h['version']} {h['mode']} {h['split']} ({h['at']})", "",
                  f"- 바꾼 것과 이유: {h['note'] or '-'}", f"- 정답 기준: {h.get('정답_종류') or '-'}", f"- 건별 결과: `{h['run_file']}`"]
        if p:
            diffs = []
            for t, txt in h["prompts"].items():
                d = list(difflib.unified_diff(p["prompts"].get(t, "").splitlines(), txt.splitlines(),
                                              f"#{p['id']} {t}", f"#{h['id']} {t}", lineterm="", n=1))
                if d:
                    diffs += d
            lines += (["- 지시문 변화 (직전 기록 대비):", "", "```diff", *diffs, "```"] if diffs else ["- 지시문 변화: 없음 (같은 지시문 재실행)"])
        else:
            lines.append("- 첫 기록 (비교 대상 없음)")
        lines.append("")
        prev_of[key] = h
    MD.write_text("\n".join(lines), encoding="utf-8")
