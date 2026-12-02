"""저장된 평가 결과(eval/results/<run_id>_items.csv)를 읽어 여러 실험을 한 표로 비교한다. API 호출 없음.

분류/정보 추출/스코어링 items CSV가 공통으로 가진 칼럼만 쓴다:
    run_id, id, correct(True/False), error, latency_sec, input_tokens, cache_read_tokens,
    cache_write_tokens, output_tokens

실행 예 (프로젝트 루트에서):
    .\\venv\\Scripts\\python.exe -X utf8 eval\\compare_runs.py exp0_baseline_llm_cls exp1b_llm_cls_v2_retry exp2_llm_cls_v3
    .\\venv\\Scripts\\python.exe -X utf8 eval\\compare_runs.py A B C --baseline B --markdown --csv out.csv

메모
- 같은 id가 여러 행이면 마지막 행만 쓴다(각 평가 스크립트의 집계 방식과 동일).
- accuracy 의 분모는 오류 문항을 포함한 전체 n. 지연은 오류 행 포함 전체 latency_sec.
- 비용은 토큰 x 단가의 추정치이며 단가는 common_metrics.PRICES 에서 바꾼다.
"""

import argparse
import csv
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from common_metrics import PRICES, cost_summary, latency_summary  # noqa: E402

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

CSV_COLS = [
    "run_id", "n", "n_error", "n_correct", "accuracy",
    "lat_mean", "lat_p50", "lat_p95", "lat_max",
    "input_tokens", "output_tokens", "cache_read", "cache_write",
    "total_cost_usd", "cost_per_1k_usd", "cost_per_correct_usd",
    "d_accuracy_pp", "lat_p50_ratio", "lat_p95_ratio", "cost_ratio", "baseline",
]


def load_rows(path: Path) -> list:
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if rows and "id" in rows[0]:
        last = {}
        for r in rows:
            last[r["id"]] = r  # 뒤의 행이 이김
        rows = list(last.values())
    return rows


def num(r: dict, k: str) -> float:
    try:
        return float(r.get(k) or 0)
    except ValueError:
        return 0.0


def analyze(run_id: str, rows: list, model: str) -> dict:
    n = len(rows)
    n_correct = sum(str(r.get("correct")) == "True" for r in rows)
    lats = [num(r, "latency_sec") for r in rows if (r.get("latency_sec") or "") != ""]
    ls = latency_summary(lats)
    cs = cost_summary(model, rows, n_correct)
    return {
        "run_id": run_id, "n": n, "n_error": sum(bool(r.get("error")) for r in rows),
        "n_correct": n_correct, "accuracy": n_correct / n if n else 0.0,
        "lat_mean": ls["mean"], "lat_p50": ls["p50"], "lat_p95": ls["p95"], "lat_max": ls["max"],
        "input_tokens": int(sum(num(r, "input_tokens") for r in rows)),
        "output_tokens": int(sum(num(r, "output_tokens") for r in rows)),
        "cache_read": int(sum(num(r, "cache_read_tokens") for r in rows)),
        "cache_write": int(sum(num(r, "cache_write_tokens") for r in rows)),
        **cs,
    }


def ratio(a: float, b: float):
    return a / b if b else None


def add_deltas(results: list, base: dict) -> None:
    for r in results:
        r["baseline"] = base["run_id"]
        r["d_accuracy_pp"] = (r["accuracy"] - base["accuracy"]) * 100
        r["lat_p50_ratio"] = ratio(r["lat_p50"], base["lat_p50"])
        r["lat_p95_ratio"] = ratio(r["lat_p95"], base["lat_p95"])
        r["cost_ratio"] = ratio(r["total_cost_usd"], base["total_cost_usd"])


def f(x, spec, none="-"):
    return none if x is None else format(x, spec)


def build_table(results: list) -> tuple:
    head = ["run_id", "n", "오류", "정확도", "Δ정확도(%p)", "지연 평균", "p50", "p95", "최대",
            "p50 배수", "p95 배수", "입력tok", "출력tok", "캐시읽기", "캐시쓰기",
            "총비용($)", "1,000건당($)", "정답당($)", "비용 배수"]
    body = []
    for r in results:
        body.append([
            r["run_id"], str(r["n"]), str(r["n_error"]), f"{r['accuracy']:.1%}",
            f"{r['d_accuracy_pp']:+.1f}", f(r["lat_mean"], ".2f"), f(r["lat_p50"], ".2f"),
            f(r["lat_p95"], ".2f"), f(r["lat_max"], ".2f"),
            f(r["lat_p50_ratio"], ".2f") + "x" if r["lat_p50_ratio"] is not None else "-",
            f(r["lat_p95_ratio"], ".2f") + "x" if r["lat_p95_ratio"] is not None else "-",
            f"{r['input_tokens']:,}", f"{r['output_tokens']:,}", f"{r['cache_read']:,}", f"{r['cache_write']:,}",
            f(r["total_cost_usd"], ".4f"), f(r["cost_per_1k_usd"], ".4f"), f(r["cost_per_correct_usd"], ".6f"),
            f(r["cost_ratio"], ".2f") + "x" if r["cost_ratio"] is not None else "-",
        ])
    return head, body


def display_width(s: str) -> int:
    import unicodedata
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def pad(s: str, w: int, left: bool = False) -> str:
    gap = " " * max(0, w - display_width(s))
    return s + gap if left else gap + s


def print_plain(head: list, body: list) -> None:
    widths = [max(display_width(x) for x in col) for col in zip(head, *body)]
    line = lambda row: "  ".join(pad(c, w, left=(i == 0)) for i, (c, w) in enumerate(zip(row, widths)))
    print(line(head))
    print("  ".join("-" * w for w in widths))
    for row in body:
        print(line(row))


def print_markdown(head: list, body: list) -> None:
    print("| " + " | ".join(head) + " |")
    print("|" + "|".join([":--"] + ["--:"] * (len(head) - 1)) + "|")
    for row in body:
        print("| " + " | ".join(row) + " |")


def save_csv(path: Path, results: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=CSV_COLS, extrasaction="ignore")
        w.writeheader()
        for r in results:
            w.writerow({k: ("" if r.get(k) is None else (round(r[k], 6) if isinstance(r.get(k), float) else r[k]))
                        for k in CSV_COLS})


def main() -> int:
    ap = argparse.ArgumentParser(description="저장된 items CSV로 여러 실험의 정확도/속도/비용을 한 표로 비교한다.")
    ap.add_argument("run_ids", nargs="+", help="비교할 run_id 목록 (eval/results/<run_id>_items.csv)")
    ap.add_argument("--results-dir", default=str(HERE / "results"), help="결과 폴더 (기본: eval/results)")
    ap.add_argument("--model", default="claude-haiku-5-5", help="단가 계산에 쓸 모델명 (common_metrics.PRICES 의 키)")
    ap.add_argument("--csv", default=None, help="비교표 CSV 저장 경로 (기본: <results-dir>/comparison_<첫 run_id>.csv)")
    ap.add_argument("--baseline", default=None, help="변화량의 기준 run_id (기본: 첫 번째 run)")
    ap.add_argument("--markdown", action="store_true", help="마크다운 표로 출력")
    args = ap.parse_args()

    if args.model not in PRICES:
        print(f"[경고] 모델 '{args.model}' 의 단가가 common_metrics.PRICES 에 없어 비용이 0으로 계산됩니다.", file=sys.stderr)

    rdir = Path(args.results_dir)
    results, missing = [], []
    for rid in dict.fromkeys(args.run_ids):  # 중복 제거, 순서 유지
        p = rdir / f"{rid}_items.csv"
        if not p.exists():
            print(f"[오류] run_id '{rid}': {p} 파일이 없습니다. 건너뜁니다.", file=sys.stderr)
            missing.append(rid)
            continue
        rows = load_rows(p)
        if not rows:
            print(f"[오류] run_id '{rid}': 데이터 행이 없습니다. 건너뜁니다.", file=sys.stderr)
            missing.append(rid)
            continue
        results.append(analyze(rid, rows, args.model))
    if not results:
        print("[오류] 비교할 run 이 없습니다.", file=sys.stderr)
        return 2

    base_id = args.baseline or results[0]["run_id"]
    base = next((r for r in results if r["run_id"] == base_id), None)
    if base is None:
        print(f"[오류] --baseline '{base_id}' 을(를) 불러오지 못했습니다. 첫 번째 run '{results[0]['run_id']}' 을 기준으로 씁니다.",
              file=sys.stderr)
        base = results[0]
    add_deltas(results, base)

    head, body = build_table(results)
    print(f"기준 run: {base['run_id']}  /  단가 모델: {args.model}  (비용은 토큰 x 단가 추정)\n")
    (print_markdown if args.markdown else print_plain)(head, body)
    print("\n* 정확도 분모는 오류 문항 포함 전체 n. 지연은 오류 행 포함. 배수/변화량은 기준 run 대비.")

    out = Path(args.csv) if args.csv else rdir / f"comparison_{results[0]['run_id']}.csv"
    save_csv(out, results)
    print(f"CSV 저장: {out}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
