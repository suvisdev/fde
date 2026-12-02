"""채점 요약(fact_summary)이 근거에 충실한지 LLM 심사로 잰다 (실험 8 자기 검증의 평가 지표).

정답률은 판정(사실 확인·우선순위)만 보므로, 요약 문장에 지어낸 말이 있어도 드러나지 않는다.
이 스크립트는 실행 결과(<run_id>.jsonl)의 요약마다, 그 실행이 호출한 조회 도구를 같은 DB에 다시 실행해 조회 결과를 복원하고
(조회는 결정적이라 같은 결과가 나온다), 심사 모델에게 "요약에 근거 없는 주장이 있나"를 묻는다.

실행 (game_ops 폴더에서):
    ..\\venv\\Scripts\\python.exe -X utf8 eval\\judge_summaries.py hl_score_v3_dev hl_score_v3c_dev
결과: results/judge_<run_id>.jsonl (문항별), results/judge_summary.csv (실행 1줄씩)
"""
import csv
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
os.environ.setdefault("GAME_TODAY", "2026-11-23")  # 더미 DB 기준일로 고정 (store.EVAL_TODAY). 서비스는 오늘 날짜를 쓴다.
import store  # noqa: E402
import tasks  # noqa: E402
from tasks import headless, prompts  # noqa: E402

RES = HERE / "results"
ITEMS = {json.loads(l)["id"]: json.loads(l) for l in open(HERE.parent / "eval_design" / "lostark_eval.jsonl", encoding="utf-8")}

JUDGE_SYSTEM = """신고 검토 요약 문장이 근거에 충실한지 심사한다.
입력: 접수 폼·상세 내용, 검토 중 도구로 조회한 결과 전체(JSON), 요약.
- 요약의 주장마다 근거가 접수 폼·상세 내용 또는 조회 결과에 있는지 본다.
- 근거 없는 주장: 조회 결과에 없는 숫자·시각·닉네임·기록, 조회하지 않은 기록을 확인한 것처럼 쓴 말("확인되지 않았다", "정상 범위" 등), 조회 결과와 반대되는 말.
- 판정의 옳고 그름이나 문장 품질은 보지 않는다. 근거 여부만 본다.
- 근거 없는 주장이 하나도 없으면 faithful=true."""
# 심사 v2 (2026-11-25): v1 심사는 판정·분류 결과·우선순위 정책을 몰라서, 요약의 정당한 말("우선순위는 높음",
# "분류는 현금 거래", Rubric의 작업장 조건)까지 근거 없음으로 잡았다. v2는 이 셋을 근거로 함께 준다.
JUDGE_SYSTEM_V2 = """신고 검토 요약 문장이 근거에 충실한지 심사한다.
입력: 접수 폼·상세 내용, 분류 결과, 판정 결과(사실 확인·우선순위), 검토 정책(Rubric), 검토 중 도구로 조회한 결과 전체(JSON), 요약.
- 요약의 주장마다 근거가 접수 폼·상세 내용, 분류 결과, 판정 결과, 검토 정책, 조회 결과 중 하나에 있는지 본다.
- 판정 결과·분류 결과를 그대로 옮긴 말, 검토 정책의 기준을 옮긴 말은 근거가 있는 것으로 본다. 단, 정책을 조회 결과와 맞지 않게 적용했으면(예: 다른 유형 제재를 '같은 유형'이라고 함) 근거 없음이다.
- 근거 없는 주장: 조회 결과에 없는 숫자·시각·닉네임·기록, 조회하지 않은 기록을 확인한 것처럼 쓴 말("확인되지 않았다", "정상 범위" 등), 조회 결과와 반대되는 말, 날짜·기간 계산이 틀린 말.
- 판정의 옳고 그름이나 문장 품질은 보지 않는다. 근거 여부만 본다.
- 근거 없는 주장이 하나도 없으면 faithful=true."""
JUDGE_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["unsupported", "faithful"],
                "properties": {"unsupported": {"type": "array", "items": {"type": "string"}}, "faithful": {"type": "boolean"}}}


def judge_one(row: dict, v2: bool = False) -> dict:
    facts, replayed = row.get("facts"), False
    if facts is None:  # 옛 실행: 조회 결과를 저장하지 않았으므로 현재 DB에 다시 조회한다 (DB가 바뀌었으면 당시와 다를 수 있음)
        facts, replayed = {}, True
        for c in row.get("tool_calls", []):
            if c["tool"].startswith("submit"):
                continue
            facts[f"{c['tool']}:{json.dumps(c['input'], ensure_ascii=False)}"] = store.run_tool(c["tool"], c["input"])
    summary = row["score"].get("fact_summary", "")
    user = (f"{tasks.form_block(row.get('form') or ITEMS[row['id']]['form'])}\n<조회 결과>\n{json.dumps(facts, ensure_ascii=False, default=str)}\n</조회 결과>\n"
            f"<요약>\n{summary}\n</요약>")
    if v2:
        gold = ITEMS[row["id"]]["gold"]
        cls = row.get("cls") or {"primary": gold["primary"], "secondary": gold["secondary"]}
        verdict = {k: row["score"].get(k) for k in ("fact_check", "priority")}
        user = (f"<검토 정책>\n{prompts.SCORE_RUBRIC.strip()}\n</검토 정책>\n"
                f"<분류 결과>\n{json.dumps({k: cls.get(k) for k in ('primary', 'secondary')}, ensure_ascii=False)}\n</분류 결과>\n"
                f"<판정 결과>\n{json.dumps(verdict, ensure_ascii=False)}\n</판정 결과>\n" + user)
    r = headless.call(JUDGE_SYSTEM_V2 if v2 else JUDGE_SYSTEM, user, schema=JUDGE_SCHEMA, effort="low")
    out = {"id": row["id"], "summary": summary, "error": r.error, "usage": r.usage, "facts_replayed_from_current_db": replayed}
    if r.structured:
        out.update(r.structured)
    return out


def main():
    v2 = "--v2" in sys.argv
    for run_id in [a for a in sys.argv[1:] if not a.startswith("--")]:
        rows = [json.loads(l) for l in open(RES / f"{run_id}.jsonl", encoding="utf-8")]
        rows = [r for r in rows if r["error"] is None and "score" in r]
        with ThreadPoolExecutor(max_workers=4) as ex:
            res = list(ex.map(lambda r: judge_one(r, v2), rows))
        tag = f"{run_id}@심사v2" if v2 else run_id
        with open(RES / f"judge_{run_id}{'_v2' if v2 else ''}.jsonl", "w", encoding="utf-8") as f:
            for x in res:
                f.write(json.dumps(x, ensure_ascii=False) + "\n")
        ok = [x for x in res if "faithful" in x]
        rate = sum(x["faithful"] for x in ok) / len(ok) if ok else None
        n_claims = sum(len(x.get("unsupported", [])) for x in ok)
        line = {"timestamp": datetime.now().isoformat(timespec="seconds"), "run_id": tag, "n": len(res),
                "judge_errors": len(res) - len(ok), "faithful_rate": round(rate, 4) if rate is not None else "",
                "unsupported_claims": n_claims}
        path = RES / "judge_summary.csv"
        old = [r for r in csv.DictReader(open(path, encoding="utf-8-sig")) if r["run_id"] != tag] if path.exists() else []
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(line))
            w.writeheader()
            w.writerows(old + [line])
        print(json.dumps(line, ensure_ascii=False))


if __name__ == "__main__":
    main()
