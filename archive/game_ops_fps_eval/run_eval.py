"""게임 신고 서비스 태스크별 평가 스크립트.

서비스와 같은 함수(tasks.classify / extract / score / run_pipeline)를 그대로 호출해 채점한다.
추출·스코어링은 기본이 '단독 평가'다: 앞 단계 결과 대신 정답을 입력으로 준다(앞 단계 오류를 빼고 그 태스크만 본다).
--task pipe 는 앞 단계 실제 출력을 넘기는 '연결 평가'다.

실행 예 (game_ops 폴더에서):
    ..\\venv\\Scripts\\python.exe -X utf8 eval\\run_eval.py --task cls --variant v1 --run-id cls_v1 --note "베이스라인: 지시문만"
    ..\\venv\\Scripts\\python.exe -X utf8 eval\\run_eval.py --task score --history-mode full --run-id score_ctx_full
결과: eval/results/<run_id>_items.csv (문항별, 즉시 저장), <task>_summary.csv (실험 1줄), <run_id>_confusion.csv/.html, <run_id>_errors.csv
같은 --run-id로 다시 실행하면 끝난 문항은 건너뛴다(이어서 실행). 오류 행은 다시 실행한다.
"""

import argparse
import csv
import html
import json
import os
import sys
import threading
import time
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
sys.path.insert(0, str(HERE.parent.parent / "eval"))
import prompts  # noqa: E402
import tasks  # noqa: E402
from common_metrics import cost_summary, latency_summary  # noqa: E402

RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)
csv.field_size_limit(10**9)

COMMON = ["run_id", "timestamp", "id", "difficulty", "tags", "text", "correct", "error", "latency_sec",
          "input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens", "refusals"]
TASK_COLS = {
    "cls": ["gold_primary", "pred_primary", "gold_labels", "pred_labels", "labels_exact"],
    "ext": ["gold_game_id", "pred_game_id", "gold_target", "pred_target", "game_id_ok", "target_ok",
            "game_id_halluc", "target_halluc", "time_ok", "evidence_ok"],
    "score": ["gold_priority", "pred_priority", "rule_priority", "self_consistent", "gold_fact", "pred_fact", "fact_ok",
              "gold_repeat", "pred_repeat", "repeat_ok", "gold_level", "pred_level", "level_ok",
              "gold_E", "pred_E", "E_exact", "E_within1", "tool_calls"],
}
TASK_COLS["pipe"] = ["gold_primary", "pred_primary", "game_id_ok", "target_ok"] + TASK_COLS["score"]
CONF_LABELS = {"cls": prompts.PRIMARY, "score": prompts.PRIORITIES, "pipe": prompts.PRIORITIES}
_lock = threading.Lock()


# ---------------------------------------------------------------- 채점
def _b(x: bool) -> int:
    return int(bool(x))


def grade_cls(g: dict, r: dict) -> dict:
    return {"gold_primary": g["primary"], "pred_primary": r["primary"], "gold_labels": "|".join(sorted(g["labels"])),
            "pred_labels": "|".join(sorted(r["labels"])), "labels_exact": _b(set(g["labels"]) == set(r["labels"])),
            "correct": _b(g["primary"] == r["primary"])}


def grade_ext(g: dict, r: dict) -> dict:
    gid_ok = g["game_id"] == r["game_id"]
    tgt_ok = (g["target"] or "").lower() == (r["target"] or "").lower()
    strong = lambda ev: 2 if set(ev) & {"스크린샷", "영상", "리플레이", "거래 내역"} else 1 if set(ev) & {"채팅 로그", "목격자"} else 0
    row = {
        "gold_game_id": g["game_id"], "pred_game_id": r["game_id"], "gold_target": g["target"], "pred_target": r["target"],
        "game_id_ok": _b(gid_ok), "target_ok": _b(tgt_ok),
        # 환각: 정답에 없는 값을 냈거나, 정답과 다른 값을 냄 (없다고 답한 건 환각이 아니라 '놓침')
        "game_id_halluc": _b(r["game_id"] is not None and not gid_ok),
        "target_halluc": _b(r["target"] is not None and not tgt_ok),
        "time_ok": _b(g["has_time"] == (r.get("occurred_at") is not None)),
        "evidence_ok": _b(strong(g["evidence"]) == strong(r.get("evidence") or [])),
    }
    row["correct"] = _b(gid_ok and tgt_ok)  # 문항 정답 = 조회에 쓰이는 두 필드가 모두 맞음
    return row


def grade_score(g: dict, r: dict, calls: list) -> dict:
    ge, pe = g["evidence_scores"], r["evidence_scores"]
    row = {
        "gold_priority": g["priority"], "pred_priority": r["priority"], "rule_priority": r["rule_priority"],
        "self_consistent": _b(r["priority"] == r["rule_priority"]),
        "gold_fact": g["fact_check"], "pred_fact": r["fact_check"], "fact_ok": _b(g["fact_check"] == r["fact_check"]),
        "gold_repeat": _b(g["repeat_offender"]), "pred_repeat": _b(r["repeat_offender"]),
        "repeat_ok": _b(g["repeat_offender"] == r["repeat_offender"]),
        "gold_level": g["evidence_level"], "pred_level": r["evidence_level"], "level_ok": _b(g["evidence_level"] == r["evidence_level"]),
        "gold_E": json.dumps(ge), "pred_E": json.dumps(pe),
        "E_exact": sum(ge[k] == pe[k] for k in ge) / 4, "E_within1": sum(abs(ge[k] - pe[k]) <= 1 for k in ge) / 4,
        "tool_calls": " > ".join(c["tool"] for c in calls),
    }
    row["correct"] = _b(g["priority"] == r["priority"])  # 문항 정답 = 검토 우선순위 일치
    return row


def gold_ext(g: dict, text: str) -> dict:
    # 단독 평가용: 정답 추출 결과(추출 단계를 정답으로 대체)
    return {"game_id": g["game_id"], "target": g["target"], "content": text,
            "occurred_at": "원문 참고" if g["has_time"] else None, "evidence": g["evidence"]}


def run_one(item: dict, a) -> dict:
    g, text = item["gold"], item["text"]
    if a.task == "cls":
        out = tasks.classify(text, a.variant, a.effort or "low")
        return {**grade_cls(g, out["result"]), "_meta": out["meta"], "_raw": out["result"]}
    if a.task == "ext":
        out = tasks.extract(text, g["primary"], a.variant, a.effort or "low")
        return {**grade_ext(g, out["result"]), "_meta": out["meta"], "_raw": out["result"]}
    if a.task == "score":
        cls = {"primary": g["primary"], "labels": g["labels"]}
        out = tasks.score(text, cls, gold_ext(g, text), a.variant, a.effort or "medium", a.history_mode)
        return {**grade_score(g, out["result"], out["meta"]["tool_calls"]), "_meta": out["meta"], "_raw": out["result"]}
    # pipe: 연결 평가
    out = tasks.run_pipeline(text, history_mode=a.history_mode) if not a.effort else tasks.run_pipeline(text, score_effort=a.effort, history_mode=a.history_mode)
    m = out["meta"]
    meta = {"latency": m["latency_total"], "usage": m["usage_total"],
            "refusals": sum(m[k]["refusals"] for k in ("classify", "extract", "score"))}
    ext = grade_ext(g, out["extraction"])
    row = {**grade_score(g, out["scoring"], m["score"]["tool_calls"]),
           "gold_primary": g["primary"], "pred_primary": out["classification"]["primary"],
           "game_id_ok": ext["game_id_ok"], "target_ok": ext["target_ok"]}
    return {**row, "_meta": meta, "_raw": {k: out[k] for k in ("classification", "extraction", "scoring")}}


# ---------------------------------------------------------------- 저장
def items_path(run_id: str) -> Path:
    return RESULTS / f"{run_id}_items.csv"


def cols(task: str) -> list:
    return COMMON + TASK_COLS[task] + ["raw_output"]


def append_row(path: Path, task: str, row: dict) -> None:
    with _lock:
        new = not path.exists()
        with open(path, "a", encoding="utf-8-sig" if new else "utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols(task), extrasaction="ignore")
            if new:
                w.writeheader()
            w.writerow(row)
            f.flush()
            os.fsync(f.fileno())


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def latest_rows(path: Path) -> list[dict]:
    """같은 id가 여러 번 있으면(오류 후 재실행) 마지막 행만 쓴다."""
    by_id = {}
    for r in read_rows(path):
        by_id[r["id"]] = r
    return list(by_id.values())


def f1_scores(gold: list, pred: list, labels: list) -> dict:
    out = {}
    for lab in labels:
        tp = sum(g == lab and p == lab for g, p in zip(gold, pred))
        fp = sum(g != lab and p == lab for g, p in zip(gold, pred))
        fn = sum(g == lab and p != lab for g, p in zip(gold, pred))
        if tp + fp + fn == 0:
            continue
        pr = tp / (tp + fp) if tp + fp else 0.0
        rc = tp / (tp + fn) if tp + fn else 0.0
        out[lab] = 2 * pr * rc / (pr + rc) if pr + rc else 0.0
    return out


def mean(rows, k):
    xs = [float(r[k]) for r in rows if r.get(k) not in ("", None)]
    return round(sum(xs) / len(xs), 4) if xs else ""


def summarize(a, started: str, status: str, n_total: int) -> dict:
    rows = latest_rows(items_path(a.run_id))
    ok = [r for r in rows if not r["error"]]
    n_correct = sum(int(r["correct"] or 0) for r in ok)
    lat = latency_summary([float(r["latency_sec"] or 0) for r in rows])
    cost = cost_summary(tasks.MODEL, rows, n_correct)
    s = {
        "run_id": a.run_id, "started_at": started, "updated_at": datetime.now().isoformat(timespec="seconds"),
        "status": status, "task": a.task, "model": tasks.MODEL, "variant": a.variant, "effort": a.effort or "default",
        "history_mode": a.history_mode, "note": a.note, "n_total": n_total, "n_done": len(rows),
        "error_count": len(rows) - len(ok), "accuracy": round(n_correct / len(rows), 4) if rows else "",
    }
    if a.task in CONF_LABELS:
        gk, pk = ("gold_primary", "pred_primary") if a.task == "cls" else ("gold_priority", "pred_priority")
        f1 = f1_scores([r[gk] for r in ok], [r[pk] for r in ok], CONF_LABELS[a.task])
        s["macro_f1"] = round(sum(f1.values()) / len(f1), 4) if f1 else ""
        s.update({f"f1_{k}": round(v, 4) for k, v in f1.items()})
    for k in TASK_COLS[a.task]:
        if k.endswith(("_ok", "_exact", "_halluc", "_within1")) or k in ("self_consistent", "labels_exact"):
            s[k] = mean(ok, k)
    for diff in ("easy", "medium", "hard"):
        sub = [r for r in rows if r["difficulty"] == diff]
        s[f"acc_{diff}"] = round(sum(int(r["correct"] or 0) for r in sub) / len(sub), 4) if sub else ""
    s.update({f"lat_{k}": round(v, 3) for k, v in lat.items()})
    for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens"):
        s[f"total_{k}"] = sum(int(r[k] or 0) for r in rows)
    s.update({k: round(v, 6) for k, v in cost.items()})
    s["refusals"] = sum(int(r["refusals"] or 0) for r in rows)
    write_summary(a.task, s)
    write_extras(a, rows)
    return s


def write_summary(task: str, s: dict) -> None:
    path = RESULTS / f"{task}_summary.csv"
    rows = [r for r in read_rows(path) if r["run_id"] != s["run_id"]] + [s]
    keys = list(dict.fromkeys(k for r in rows for k in r))
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def write_extras(a, rows: list[dict]) -> None:
    errs = [r for r in rows if r["error"] or r["correct"] != "1"]
    with open(RESULTS / f"{a.run_id}_errors.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["id", "difficulty", "tags", "text", "error"] + TASK_COLS[a.task], extrasaction="ignore")
        w.writeheader()
        w.writerows(errs)
    if a.task not in CONF_LABELS:
        return
    labs = CONF_LABELS[a.task]
    gk, pk = ("gold_primary", "pred_primary") if a.task == "cls" else ("gold_priority", "pred_priority")
    cnt = Counter((r[gk], r[pk] if not r["error"] else "오류") for r in rows)
    cols_ = labs + ["오류"]
    with open(RESULTS / f"{a.run_id}_confusion.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["정답\\예측"] + cols_)
        for g in labs:
            w.writerow([g] + [cnt[(g, p)] for p in cols_])
    cells = "".join(
        "<tr><th>" + html.escape(g) + "</th>" + "".join(
            f'<td style="background:{"#d7efe0" if g == p and cnt[(g, p)] else "#f8dcdc" if cnt[(g, p)] else "#fff"}">{cnt[(g, p)]}</td>'
            for p in cols_) + "</tr>" for g in labs)
    (RESULTS / f"{a.run_id}_confusion.html").write_text(
        f"<!doctype html><meta charset='utf-8'><title>{a.run_id}</title><style>td,th{{border:1px solid #ccc;padding:6px 10px;text-align:center}}"
        f"table{{border-collapse:collapse;font-family:sans-serif}}</style><h3>{a.run_id} 혼동 행렬 (행=정답, 열=예측)</h3>"
        f"<table><tr><th></th>{''.join('<th>' + html.escape(c) + '</th>' for c in cols_)}</tr>{cells}</table>", encoding="utf-8")


# ---------------------------------------------------------------- 메인
def main() -> None:
    p = argparse.ArgumentParser(description="게임 신고 서비스 태스크별 평가")
    p.add_argument("--task", required=True, choices=["cls", "ext", "score", "pipe"], help="cls=분류, ext=추출, score=조회+스코어링(단독), pipe=전체 연결")
    p.add_argument("--variant", default="v2", help="프롬프트 버전 (cls: v1|v2|v2_zeroshot, ext: v1|v2|v3, score: v1|v2). pipe는 서비스 최종 구성 사용")
    p.add_argument("--effort", default=None, choices=[None, "low", "medium", "high", "max"], help="추론 강도 (기본: 분류·추출 low, 스코어링 medium)")
    p.add_argument("--history-mode", default="selected", choices=["selected", "full"], help="이력 조회 결과: selected=최근 90일 요약, full=전체 이력")
    p.add_argument("--data", default=str(HERE / "game_eval.jsonl"))
    p.add_argument("--run-id", default=None)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--limit", type=int, default=None)
    p.add_argument("--ids", default=None, help="쉼표로 구분한 문항 id")
    p.add_argument("--note", default="")
    a = p.parse_args()
    a.run_id = a.run_id or f"{a.task}_{datetime.now():%Y%m%d_%H%M%S}"

    items = [json.loads(l) for l in open(a.data, encoding="utf-8") if l.strip()]
    if a.ids:
        want = set(a.ids.split(","))
        items = [it for it in items if it["id"] in want]
    if a.limit:
        items = items[: a.limit]
    done = {r["id"] for r in latest_rows(items_path(a.run_id)) if not r["error"]}
    todo = [it for it in items if it["id"] not in done]
    started = datetime.now().isoformat(timespec="seconds")
    print(f"run_id={a.run_id} task={a.task} variant={a.variant} effort={a.effort or 'default'} history={a.history_mode} "
          f"전체 {len(items)} · 이미 끝남 {len(done)} · 실행 {len(todo)}")

    def work(it):
        base = {"run_id": a.run_id, "timestamp": datetime.now().isoformat(timespec="seconds"), "id": it["id"],
                "difficulty": it["difficulty"], "tags": "|".join(it["tags"]), "text": it["text"]}
        t0 = time.time()
        try:
            r = run_one(it, a)
            m = r.pop("_meta")
            u = m["usage"]
            row = {**base, **r, "error": "", "latency_sec": m["latency"], "input_tokens": u["input"],
                   "cache_read_tokens": u["cache_read"], "cache_write_tokens": u["cache_write"],
                   "output_tokens": u["output"], "refusals": m["refusals"],
                   "raw_output": json.dumps(r.pop("_raw"), ensure_ascii=False)}
        except Exception as e:
            traceback.print_exc()
            row = {**base, "correct": 0, "error": f"{type(e).__name__}: {e}"[:300], "latency_sec": round(time.time() - t0, 3)}
        append_row(items_path(a.run_id), a.task, row)
        return row

    status = "interrupted"
    try:
        with ThreadPoolExecutor(max_workers=a.workers) as ex:
            futs = [ex.submit(work, it) for it in todo]
            for i, f in enumerate(as_completed(futs), 1):
                row = f.result()
                mark = "O" if row.get("correct") == 1 else ("E" if row.get("error") else "X")
                print(f"[{i}/{len(todo)}] {row['id']} {mark} {row['latency_sec']}s {row.get('error', '')[:80]}")
                if i % 10 == 0:
                    summarize(a, started, "running", len(items))
        status = "finished"
    finally:
        s = summarize(a, started, status, len(items))

    print("\n" + "=" * 60)
    print(f"요약 ({status}) run_id={a.run_id}")
    for k, v in s.items():
        if k not in ("run_id", "started_at", "updated_at", "note"):
            print(f"  {k}: {v}")
    print(f"결과: {items_path(a.run_id)}\n요약: {RESULTS / (a.task + '_summary.csv')}")


if __name__ == "__main__":
    main()
