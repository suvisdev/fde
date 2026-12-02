"""로스트아크 신고 평가 스크립트 (태스크별 단독 평가 + 연결 평가).

서비스와 같은 함수(tasks.classify / extract / score)를 그대로 호출해 채점한다.
- cls  : 분류. 대표 유형, 함께 해당 유형, 신고유형 다름
- ext  : 추출 (단독: 분류 결과 대신 정답 대표 유형을 입력). 번호, 대상, 대상 모름, 날짜
- score: 조회+채점 (단독: 분류·추출 결과 대신 정답을 입력). 사실 확인, 우선순위
- pipe : 연결. 앞 단계 실제 출력을 다음 단계에 넘긴다

실행 예 (game_ops 폴더에서):
    ..\\venv\\Scripts\\python.exe -X utf8 eval\\run_lostark.py --task cls --variant v1 --split dev
    ..\\venv\\Scripts\\python.exe -X utf8 eval\\run_lostark.py --task score --variant v1 --split dev --run-id score_v1_dev
결과: eval/results/<run_id>.jsonl (문항별, 즉시 저장 → 같은 run_id로 다시 돌리면 이어서), <run_id>_summary.json, summary.csv (실험 1줄씩)
"""
import argparse
import hashlib
import csv
import json
import os
import sys
import threading
import time
import traceback
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
sys.path.insert(0, str(HERE.parent.parent / "eval"))
os.environ.setdefault("GAME_TODAY", "2026-11-23")  # 더미 DB 기준일로 고정 (store.EVAL_TODAY). 서비스는 오늘 날짜를 쓴다.
import tasks  # noqa: E402
from common_metrics import cost_summary, latency_summary  # noqa: E402

DATA = HERE.parent / "eval_design" / "lostark_eval.jsonl"
RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)
_lock = threading.Lock()


def gold_ext(it):
    g = it["gold"]
    return {"related_id": g["related_id"], "target": g["target"], "target_unknown": it["form"]["target_unknown"], "occurred_date": g["occurred_date"]}


def grade_cls(it, r):
    g = it["gold"]
    return {"primary_ok": r["primary"] == g["primary"], "secondary_ok": sorted(r["secondary"]) == sorted(g["secondary"]),
            "mismatch_ok": r["type_mismatch"] == g["type_mismatch"]}


def grade_ext(it, r):
    ge = gold_ext(it)
    return {f"{k}_ok": (r.get(k) or None) == (ge[k] or None) if k != "target_unknown" else bool(r[k]) == bool(ge[k]) for k in ge}


def grade_score(it, r):
    g = it["gold"]
    return {"fact_ok": r["fact_check"] == g["fact_check"], "priority_ok": r["priority"] == g["priority"]}


def config_key(args) -> str:
    """결과를 이어 붙여도 되는 실행 설정. 이 값이 다르면 옛 결과를 재사용하지 않는다."""
    return f"{args.task}|{args.variant}|c{args.cls_variant}|e{args.ext_variant}|s{args.score_variant}|{args.effort}"


def item_hash(it) -> str:
    """문항(폼 + 정답) 지문. 평가셋에서 문항 내용이 바뀌면 값이 달라진다."""
    return hashlib.sha1(json.dumps([it["form"], it["gold"]], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:12]


def run_one(it, args):
    form, g = it["form"], it["gold"]
    rec = {"id": it["id"], "split": it["split"], "difficulty": it["difficulty"], "kind": it["kind"], "trap": it["trap"], "mods": it["mods"],
           "error": None, "usage": {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}, "latency": 0.0,
           "form": form, "config": config_key(args), "item_hash": item_hash(it)}  # 실행 당시 모델이 본 폼 (평가셋이 나중에 바뀌어도 복원 가능)
    t0 = time.time()
    try:
        steps = []
        if args.task == "single":  # 한 번 호출 버전 (Chaining 비교)
            a = tasks.review_all(form, args.variant, args.effort)
            steps.append(a)
            rec["cls"], rec["ext"], rec["score"] = a["classification"], a["extraction"], a["scoring"]
            rec["tool_calls"] = a["meta"]["tool_calls"]; rec["facts"] = a["facts"]
            rec.update(grade_cls(it, rec["cls"])); rec.update(grade_ext(it, rec["ext"])); rec.update(grade_score(it, rec["score"]))
        if args.task in ("cls", "pipe"):
            c = tasks.classify(form, args.variant if args.task == "cls" else args.cls_variant)
            steps.append(c); rec["cls"] = c["result"]; rec.update(grade_cls(it, c["result"]))
        if args.task in ("ext", "pipe"):
            primary = rec["cls"]["primary"] if args.task == "pipe" else g["primary"]
            e = tasks.extract(form, primary, args.variant if args.task == "ext" else args.ext_variant)
            steps.append(e); rec["ext"] = e["result"]; rec.update(grade_ext(it, e["result"]))
        if args.task in ("score", "pipe"):
            cls_in = rec["cls"] if args.task == "pipe" else {"primary": g["primary"], "secondary": g["secondary"]}
            ext_in = rec["ext"] if args.task == "pipe" else gold_ext(it)
            s = tasks.score(form, cls_in, ext_in, args.variant if args.task == "score" else args.score_variant, args.effort)
            steps.append(s); rec["score"] = s["result"]; rec["tool_calls"] = s["meta"]["tool_calls"]; rec["facts"] = s["facts"]; rec.update(grade_score(it, s["result"]))
        for st in steps:
            for k in rec["usage"]:
                rec["usage"][k] += st["meta"]["usage"][k]
    except Exception as ex:
        rec["error"] = f"{type(ex).__name__}: {ex}"
        traceback.print_exc()
    rec["latency"] = round(time.time() - t0, 3)
    key = {"cls": ["primary_ok"], "ext": ["related_id_ok", "target_ok", "target_unknown_ok", "occurred_date_ok"],
           "score": ["fact_ok", "priority_ok"], "pipe": ["primary_ok", "fact_ok", "priority_ok"],
           "single": ["primary_ok", "fact_ok", "priority_ok"]}[args.task]
    rec["correct"] = rec["error"] is None and all(rec.get(k) for k in key)  # 핵심 판정 기준 (연결: 대표 유형·사실 확인·우선순위)
    if args.task in ("pipe", "single"):  # 9칸 완전 일치 (분류 3 + 추출 4 + 채점 2)
        rec["all_ok"] = rec["error"] is None and all(rec.get(k) for k in ALL_FIELDS)
    return rec


ALL_FIELDS = ["primary_ok", "secondary_ok", "mismatch_ok", "related_id_ok", "target_ok", "target_unknown_ok", "occurred_date_ok",
              "fact_ok", "priority_ok"]


def rate(rows, k):
    xs = [r for r in rows if k in r]
    return round(sum(bool(r[k]) for r in xs) / len(xs), 4) if xs else None


def summarize(rows, args):
    oks = {"cls": ["primary_ok", "secondary_ok", "mismatch_ok"], "ext": ["related_id_ok", "target_ok", "target_unknown_ok", "occurred_date_ok"],
           "score": ["fact_ok", "priority_ok"], "pipe": ["primary_ok", "secondary_ok", "mismatch_ok", "related_id_ok", "target_ok",
                                                         "target_unknown_ok", "occurred_date_ok", "fact_ok", "priority_ok"]}
    oks["single"] = oks["pipe"]
    oks = oks[args.task]
    with args.data.open(encoding="utf-8") as source:
        gold = {item["id"]: item for item in map(json.loads, source)}
    s = {"run_id": args.run_id, "task": args.task, "variant": args.variant, "split": args.split, "n": len(rows),
         "errors": sum(r["error"] is not None for r in rows), "accuracy": rate(rows, "correct"), "all_ok": rate(rows, "all_ok"), **{k: rate(rows, k) for k in oks}}
    for dim in ("difficulty", "kind", "trap"):
        grp = defaultdict(list)
        for r in rows:
            grp[r[dim] or "-"].append(r)
        s[f"by_{dim}"] = {k: {"n": len(v), "acc": rate(v, "correct")} for k, v in sorted(grp.items())}
    grp = defaultdict(list)
    for r in rows:
        for m in r["mods"] or ["(없음)"]:
            grp[m].append(r)
    s["by_mod"] = {k: {"n": len(v), "acc": rate(v, "correct")} for k, v in sorted(grp.items())}
    grp = defaultdict(list)
    for r in rows:
        grp[gold[r["id"]]["gold"]["primary"]].append(r)
    s["by_type"] = {k: {"n": len(v), "acc": rate(v, "correct")} for k, v in grp.items()}
    if "cls" in rows[0] or any("cls" in r for r in rows):
        s["confusion_primary"] = dict(Counter(f"{gold[r['id']]['gold']['primary']} → {r['cls']['primary']}" for r in rows
                                              if "cls" in r and r["cls"]["primary"] != gold[r["id"]]["gold"]["primary"]).most_common())
    if any("score" in r for r in rows):
        s["confusion_fact"] = dict(Counter(f"{gold[r['id']]['gold']['fact_check']} → {r['score']['fact_check']}" for r in rows if "score" in r))
        s["confusion_priority"] = dict(Counter(f"{gold[r['id']]['gold']['priority']} → {r['score']['priority']}" for r in rows if "score" in r))
        hi = [r for r in rows if "score" in r and gold[r["id"]]["gold"]["priority"] == "높음"]
        s["high_recall"] = round(sum(r["score"]["priority"] == "높음" for r in hi) / len(hi), 4) if hi else None
        s["avg_tool_calls"] = round(sum(len(r.get("tool_calls", [])) - 1 for r in rows if "score" in r) / max(1, sum("score" in r for r in rows)), 2)
    s["latency"] = latency_summary([r["latency"] for r in rows])
    s["cost"] = cost_summary(tasks.MODEL, [{"input_tokens": r["usage"]["input"], "cache_read_tokens": r["usage"]["cache_read"],
                                            "cache_write_tokens": r["usage"]["cache_write"], "output_tokens": r["usage"]["output"]} for r in rows],
                             sum(bool(r["correct"]) for r in rows))
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", required=True, choices=["cls", "ext", "score", "pipe", "single"])
    ap.add_argument("--variant", default="v1", help="단독 평가에서 그 태스크의 프롬프트 버전")
    ap.add_argument("--cls-variant", default="v1"); ap.add_argument("--ext-variant", default="v1"); ap.add_argument("--score-variant", default="v1")
    ap.add_argument("--effort", default="low", help="채점 단계 effort")
    ap.add_argument("--split", default="dev", choices=["dev", "test", "all"])
    ap.add_argument("--data", type=Path, default=DATA, help="평가 문항 JSONL 경로")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--run-id", default="")
    ap.add_argument("--note", default="")
    ap.add_argument("--regrade", action="store_true", help="API를 부르지 않고 저장된 예측을 현재 정답으로 다시 채점")
    args = ap.parse_args()
    if args.task == "pipe":
        args.variant = f"c{args.cls_variant}-e{args.ext_variant}-s{args.score_variant}"
    args.run_id = args.run_id or f"{args.task}_{args.variant}_{args.split}"

    with args.data.open(encoding="utf-8") as source:
        items = list(map(json.loads, source))
    items = [i for i in items if args.split == "all" or i["split"] == args.split]
    if args.limit:
        items = items[:args.limit]
    out = RESULTS / f"{args.run_id}.jsonl"
    done = {}
    if out.exists():
        for l in open(out, encoding="utf-8"):
            r = json.loads(l)
            if r["error"] is None:
                done[r["id"]] = r
    if not args.regrade:  # 설정이나 문항 내용이 바뀐 옛 결과는 섞지 않고 다시 돌린다 (지문이 없는 옛 형식도 다시 돌림)
        byid = {i["id"]: i for i in items}
        stale = [k for k, r in done.items() if k not in byid or r.get("config") != config_key(args) or r.get("item_hash") != item_hash(byid[k])]
        for k in stale:
            del done[k]
        if stale:
            print(f"설정·문항이 바뀐 옛 결과 {len(stale)}건은 재사용하지 않음")
    if args.regrade:
        byid = {i["id"]: i for i in items}
        for r in done.values():
            it = byid[r["id"]]
            r.update({k: it[k] for k in ("difficulty", "kind", "trap", "mods")})
            if "cls" in r: r.update(grade_cls(it, r["cls"]))
            if "ext" in r: r.update(grade_ext(it, r["ext"]))
            if "score" in r: r.update(grade_score(it, r["score"]))
            key = {"cls": ["primary_ok"], "ext": ["related_id_ok", "target_ok", "target_unknown_ok", "occurred_date_ok"],
                   "score": ["fact_ok", "priority_ok"], "pipe": ["primary_ok", "fact_ok", "priority_ok"],
                   "single": ["primary_ok", "fact_ok", "priority_ok"]}[args.task]
            r["correct"] = r["error"] is None and all(r.get(k) for k in key)
    todo = [] if args.regrade else [i for i in items if i["id"] not in done]
    print(f"run={args.run_id} items={len(items)} 이미 끝남={len(done)} 남음={len(todo)}")
    with open(out, "w", encoding="utf-8") as f:
        for r in done.values():
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    def work(it):
        r = run_one(it, args)
        with _lock, open(out, "a", encoding="utf-8") as f:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
        return r

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        list(ex.map(work, todo))
    rows = [json.loads(l) for l in open(out, encoding="utf-8")]
    rows = [r for r in rows if r["id"] in {i["id"] for i in items}]
    s = summarize(rows, args)
    s["note"], s["timestamp"] = args.note, datetime.now().isoformat(timespec="seconds")
    (RESULTS / f"{args.run_id}_summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
    flat = {k: s.get(k) for k in ("timestamp", "run_id", "task", "variant", "split", "n", "errors", "accuracy", "all_ok", "primary_ok", "secondary_ok",
                                  "mismatch_ok", "related_id_ok", "target_ok", "target_unknown_ok", "occurred_date_ok", "fact_ok", "priority_ok",
                                  "high_recall", "avg_tool_calls", "note")}
    flat |= {"p50": round(s["latency"]["p50"], 2), "p95": round(s["latency"]["p95"], 2), "cost_total": round(s["cost"]["total_cost_usd"], 4)}
    path = RESULTS / "summary.csv"
    if path.exists():  # 같은 run_id 줄은 새 결과로 바꾼다
        old = [r for r in csv.DictReader(open(path, encoding="utf-8-sig")) if r["run_id"] != args.run_id]
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(flat)); w.writeheader(); w.writerows({k: r.get(k, "") for k in flat} for r in old)
    new = not path.exists()
    with open(path, "a", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(flat))
        if new:
            w.writeheader()
        w.writerow(flat)
    print(json.dumps({k: v for k, v in s.items() if not k.startswith("by_kind")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
