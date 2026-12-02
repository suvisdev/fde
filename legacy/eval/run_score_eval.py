"""IT 문의 스코어링(정보 충분도 채점, llm_scoring_v2) 평가 스크립트.

평가 데이터(eval/score_eval.jsonl)를 읽어 llm_scoring_v2의 SYSTEM_PROMPT/MODEL 그대로 Claude를 호출한다.
사용자 메시지는 llm_scoring_v2.score()와 같은 형식(선행 분류 결과 / 정보 추출 결과 / 문의)이다.
문항이 끝날 때마다 결과 CSV에 즉시 append 하고, 요약/혼동행렬/지표별/태그별/오답 CSV를 계속 갱신한다.
구조(즉시 append+fsync, resume, 요약 upsert, 원자적 교체, --refusal-retries, dry-run, --fail-after)는
eval/run_cls_eval.py 를 읽고 그대로 복사해 왔다(import 하지 않음).

실행 예 (프로젝트 루트에서):
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_score_eval.py --note "v2 baseline"
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_score_eval.py --module llm_scoring --note "v1 baseline"
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_score_eval.py --run-id scr_20260101_120000   # 이어서 실행
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_score_eval.py --dry-run                      # API 호출 없이 검증
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_score_eval.py --selftest                     # 파서 단위 테스트

채점 기준
- correct = total_ok = 종합 점수(0/1/2) 정확 일치. 공용 비교 도구(compare_runs.py)가 이 칼럼을 읽는다.
- v2는 지표 M1~M7 줄을 7개 모두 찾아야 parse_ok. 못 찾으면 INVALID(오답)이다.
- v1(llm_scoring)은 지표별 점수가 없어 종합 점수만 평가한다(parse_ok = 종합 점수 추출 여부).
"""

import argparse
import csv
import importlib
import json
import os
import random
import re
import sys
import threading
import time
import zlib
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]  # fde 루트: claude_headless, .env
sys.path.insert(0, str(HERE.parent))  # legacy/: llm_*.py
sys.path.insert(0, str(ROOT))

import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출

sys.path.insert(0, str(HERE))
from common_metrics import cost_usd, cost_summary, latency_summary  # noqa: E402,F401

PRICE_MODEL = "claude-haiku-5-5"  # common_metrics.PRICES 의 키. 비용 계산에 쓴다.

# 평가 대상 모듈(--module)의 MODEL/SYSTEM_PROMPT. main()에서 채운다.
MODULE = "llm_scoring_v2"
MODEL = None
SYSTEM_PROMPT = None
MAX_TOKENS = {"llm_scoring_v2": 6000, "llm_scoring": 2000}  # 각 모듈의 원래 호출과 같게

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

METRICS = [f"m{i}" for i in range(1, 8)]
TOTALS = [0, 1, 2]
INVALID = "INVALID"
CONF_COLS = ["0", "1", "2", INVALID, "오류"]
EMPTY_CATEGORY = "빈 값"
MAX_RETRIES = 2
REFUSAL_RETRIES = 0  # --refusal-retries: refusal(모델 거절) 응답을 다시 시도할 횟수. 0이면 재시도 없이 오류로 기록

ITEM_COLS = [
    "run_id", "timestamp", "id", "difficulty", "tags", "question", "category", "gold_total", "pred_total",
    "gold_scores", "pred_scores", "m1_exact", "m2_exact", "m3_exact", "m4_exact", "m5_exact", "m6_exact",
    "m7_exact", "metrics_exact_all", "metrics_tolerant_ok", "null_match_all", "total_ok", "total_within1",
    "total_abs_err", "self_consistent", "correct", "parse_ok", "error", "latency_sec", "input_tokens",
    "cache_read_tokens", "cache_write_tokens", "output_tokens", "stop_reason", "refusals", "raw_output",
]
SUMMARY_COLS = [
    "run_id", "started_at", "updated_at", "status", "model", "module", "note", "n_total", "n_done",
    "error_count", "parse_fail_rate", "total_acc", "total_macro_f1", "f1_0", "f1_1", "f1_2",
    "total_within1_rate", "total_mae", "self_consistent_rate", "metrics_exact_all_rate", "metrics_tolerant_rate",
    "m1_acc", "m2_acc", "m3_acc", "m4_acc", "m5_acc", "m6_acc", "m7_acc", "null_match_rate",
    "lat_mean", "lat_p50", "lat_p95", "lat_max", "total_input_tokens", "total_cache_read_tokens",
    "total_cache_write_tokens", "total_output_tokens", "total_cost_usd", "avg_cost_usd", "cost_per_1k_usd",
    "cost_per_correct_usd",
]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 서버 규칙 (it_chat/agent.py 에서 복사)
def sanitize_scores(raw, category):
    """it_chat/agent.py 의 sanitize_scores 복사본. category 는 '장애/권한/사용법/기타' 또는 None(빈 값).
    평가에서는 쓰지 않지만(모델 출력 그대로 채점) 기준 규칙을 한곳에 두려고 함께 복사했다."""
    scores = {}
    for i in range(1, 8):
        v = (raw or {}).get(f"m{i}")
        scores[f"m{i}"] = v if v in (0, 1, 2) else None
    if category is None:
        for k in ("m3", "m4", "m5", "m6"):
            scores[k] = None
    if category != "장애":
        scores["m3"] = scores["m4"] = None
    if category not in ("장애", "권한"):
        scores["m5"] = None
    if category == "기타":
        scores["m6"] = None
    return scores


def compute_total(scores):
    """it_chat/agent.py 의 compute_total 복사본. R = S / (2n), M2가 0이면 0, R<0.3 → 0, R<0.75 → 1, 그 외 2."""
    vals = [v for v in scores.values() if v is not None]
    n = len(vals)
    if n == 0:
        return {"total": None, "ratio": None, "scored_metrics": 0}
    ratio = sum(vals) / (2 * n)
    if scores.get("m2") == 0:
        total = 0
    elif ratio < 0.3:
        total = 0
    elif ratio < 0.75:
        total = 1
    else:
        total = 2
    return {"total": total, "ratio": round(ratio, 3), "scored_metrics": n}


# ---------------------------------------------------------------- 파일 입출력 (run_cls_eval.py 와 같음)
def atomic_write_csv(path: Path, cols, rows) -> None:
    """임시 파일에 쓰고 os.replace 로 교체. 엑셀이 파일을 잡고 있으면 경고만 하고 넘어간다."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        f.flush()
        os.fsync(f.fileno())
    for _ in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.3)
    print(f"[경고] {path.name} 을(를) 갱신하지 못했습니다(다른 프로그램이 열고 있나요?). 다음 갱신 때 다시 시도합니다.",
          file=sys.stderr)


def atomic_write_text(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    for _ in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.3)
    print(f"[경고] {path.name} 갱신 실패", file=sys.stderr)


def read_csv(path: Path):
    if not path.exists():
        return []
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class ItemWriter:
    """문항 단위 CSV append. 스레드 안전."""

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        if not path.exists() or path.stat().st_size == 0:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerow(ITEM_COLS)

    def append(self, row: dict) -> None:
        with self.lock:
            with open(self.path, "a", encoding="utf-8", newline="") as f:
                csv.DictWriter(f, fieldnames=ITEM_COLS, extrasaction="ignore").writerow(row)
                f.flush()
                os.fsync(f.fileno())


def load_items(path: Path) -> dict:
    """id -> 마지막 행 (같은 id가 여러 번 있으면 뒤의 것이 이김)."""
    out = {}
    for r in read_csv(path):
        out[r["id"]] = r
    return out


# ---------------------------------------------------------------- 점수 문자열 <-> dict
def scores_to_str(scores) -> str:
    """{'m1':1,'m3':None,...} -> 'm1=1;m2=2;m3=;...'. scores 가 None 이면 빈 문자열."""
    if scores is None:
        return ""
    return ";".join(f"{k}={'' if scores.get(k) is None else scores[k]}" for k in METRICS)


def str_to_scores(s: str):
    """scores_to_str 의 역. 빈 문자열이면 None(파싱 실패/v1)."""
    if not s:
        return None
    out = {}
    for part in s.split(";"):
        k, _, v = part.partition("=")
        out[k.strip()] = int(v) if v.strip() != "" else None
    return out


# ---------------------------------------------------------------- 응답 파서
ARROW = r"(?:→|->|=>|⇒)"
# 예) "- M1 대상 식별 정보: (근거) → 점수 2", "- **M3 발생 시점·빈도**: ... → 점수 ", "→ **점수 1**"
METRIC_LINE = re.compile(rf"^[ \t>*\-•]*\**\s*M([1-7])(?![0-9]).*{ARROW}\s*\**\s*점수(?P<rest>.*)$", re.M)
TOTAL_LINE = re.compile(r"종합\s*점수\s*\**\s*[:：]\s*\**\s*(?P<rest>[^\n]*)")
EMPTY_WORDS = ("빈 값", "빈값", "없음", "해당 없음", "해당없음", "null", "none", "n/a", "-", "—", "")


def _score_value(rest: str):
    """'→ 점수' 뒤의 문자열 -> 0/1/2 또는 None(빈 값). 반환 (값, 인식여부)."""
    t = rest.strip().lstrip(":：").strip().strip("*`_ ").strip()
    m = re.match(r"^\(?\s*([0-2])\s*(?:점)?(?![0-9.])", t)
    if m:
        return int(m.group(1)), True
    t2 = t.strip("()[]（） .。").strip().lower()
    if t2 in EMPTY_WORDS or t2.startswith(("빈 값", "빈값", "(빈", "해당 없")):
        return None, True
    return None, False  # 숫자도 빈 값 표기도 아님 → 빈 값으로 취급하되 인식 실패로 표시


def section(text: str, heading: str) -> str:
    """'## <heading>' 다음부터 다음 '## ' 제목 전까지. 없으면 전체."""
    m = re.search(rf"^#+\s*{re.escape(heading)}.*$", text, re.M)
    if not m:
        return text
    nxt = re.search(r"^#{1,3}\s", text[m.end():], re.M)
    return text[m.end(): m.end() + nxt.start()] if nxt else text[m.end():]


def parse_v2(text: str):
    """v2 마크다운 응답 -> (scores dict 또는 None, total 또는 None, parse_ok).
    지표 줄은 '## 2. 지표별 채점' 구간에서 먼저 찾고(각 지표의 첫 줄), 7개가 안 되면 전체에서 다시 찾는다."""
    found = {}
    for body in (section(text, "2. 지표별 채점"), text):
        found = {}
        for m in METRIC_LINE.finditer(body):
            k = f"m{m.group(1)}"
            if k not in found:
                found[k] = _score_value(m.group("rest"))[0]
        if len(found) == 7:
            break
    total = None
    tm = list(TOTAL_LINE.finditer(section(text, "최종 결과"))) or list(TOTAL_LINE.finditer(text))
    if tm:
        mm = re.match(r"^\(?\s*([0-2])(?![0-9.])", tm[-1].group("rest").strip().strip("*`_ "))
        total = int(mm.group(1)) if mm else None
    ok = len(found) == 7
    return (found if ok else None), total, ok


# v1(llm_scoring)은 자유 형식 자연어. '0~2점' 같은 범위 표기를 지운 뒤 우선순위대로 찾는다.
V1_RANGE = re.compile(r"[0-2]\s*(?:점)?\s*[~\-–]\s*[0-2]\s*점?")
V1_PATTERNS = [
    # "종합 점수: 1점", "최종 점수: **1점**", "정보 완성도: 1/2", "판정: 1점", "점수: 1"
    # 실제 smoke 응답: "**판정: 1점 (부분 충족)**", "**점수: 2점 (충분)**", "**점수: 1점 / 2점**"
    re.compile(r"(?:(?:종합|최종|총|완성도|판정|평가|결과)\s*(?:점수|판정|평가|등급)?|점수)\s*\**\s*[:：]\s*\**\s*([0-2])\s*(?:점|/\s*2|\b|\*)"),
    # "**1점**", "**1 / 2점**"
    re.compile(r"\*\*\s*([0-2])\s*(?:점|/\s*2\s*점?)\s*\*\*"),
    # "1/2점", "1 / 2"
    re.compile(r"(?<![0-9])([0-2])\s*/\s*2(?![0-9])"),
    # "1점" 첫 등장
    re.compile(r"(?<![0-9.])([0-2])\s*점"),
]


def parse_v1(text: str):
    t = V1_RANGE.sub(" ", text)
    for pat in V1_PATTERNS:
        m = pat.search(t)
        if m:
            return int(m.group(1))
    return None


# ---------------------------------------------------------------- 모델 호출
def build_user_message(item: dict) -> str:
    if MODULE == "llm_scoring":
        return item["question"]  # v1은 문의만 보낸다
    label = "" if item["category"] == EMPTY_CATEGORY else item["category"]
    # llm_scoring_v2.score() 와 정확히 같은 형식
    return (
        f"**선행 분류 결과**: {label or '(빈 값)'}\n"
        f"**정보 추출 결과**: {item['extracted']}\n"
        f"**문의**: {item['question']}"
    )


def call_model(client, user_message: str):
    """실제 호출. 반환: dict(text, stop, usage, latency, error, refusals). run_cls_eval.py 와 같은 재시도 규칙."""
    usage = Counter()
    latency = 0.0
    last_err = ""
    refusals = 0
    for attempt in range(MAX_RETRIES + REFUSAL_RETRIES + 1):
        if attempt:
            time.sleep(min(2 ** attempt, 8))
        t0 = time.perf_counter()
        r = headless.call(SYSTEM_PROMPT, user_message, effort=None)
        latency += r.latency
        for k in ("input", "cache_read", "cache_write", "output"):
            usage[k] += r.usage[k]
        if r.error and r.stop_reason != "refusal":
            last_err = r.error
            continue
        stop = r.stop_reason or ""
        if stop == "refusal":
            refusals += 1
            last_err = "refusal"
            if refusals <= REFUSAL_RETRIES:
                continue
            return dict(text="", stop=stop, usage=usage, latency=latency, error="refusal", refusals=refusals)
        text = r.text
        if not text.strip():
            last_err = "빈 응답"
            continue
        return dict(text=text, stop=stop, usage=usage, latency=latency, error="", refusals=refusals)
    return dict(text="", stop="", usage=usage, latency=latency, error=last_err or "알 수 없는 오류", refusals=refusals)


METRIC_NAMES = {
    "m1": "대상 식별 정보", "m2": "문제·요청의 구체성", "m3": "발생 시점·빈도", "m4": "시도한 조치와 결과",
    "m5": "영향 범위·긴급도", "m6": "분류별 필수 정보", "m7": "표현 명확성",
}


def render_v2(scores: dict, total, drop=None) -> str:
    """v2 출력 형식의 마크다운(더미/테스트용). drop 에 지표 키를 주면 그 줄을 뺀다."""
    lines = []
    for k in METRICS:
        if k == drop:
            continue
        v = scores.get(k)
        lines.append(f"- {k.upper()} {METRIC_NAMES[k]}: (근거) → 점수" + ("" if v is None else f" {v}"))
    vals = [v for v in scores.values() if v is not None]
    return (
        "## 1. 입력 확인\n(더미)\n\n## 2. 지표별 채점\n" + "\n".join(lines) +
        f"\n\n## 3. 합산\nn = {len(vals)}, S = {sum(vals)}\n\n## 4. 검증\n(더미)\n\n"
        f"## 최종 결과\n종합 점수: {'' if total is None else total}\n보완이 필요한 항목: (더미)\n"
    )


def dry_predict(item: dict) -> str:
    """정답을 바탕으로 가끔 틀리게 만든 더미 응답(실제 형식). 파서를 그대로 통과시킨다."""
    rng = random.Random(zlib.crc32(item["id"].encode()))
    time.sleep(rng.uniform(0.005, 0.03))
    gold = dict(item["answer"]["scores"])
    if MODULE == "llm_scoring":
        t = item["answer"]["total"]
        r = rng.random()
        if r < 0.3:
            t = rng.choice([x for x in TOTALS if x != t])
        if r > 0.95:
            return "[dry-run 더미 응답] 정보가 부족해 판단하기 어렵습니다."
        return f"[dry-run 더미 응답]\n이 문의의 정보 완성도는 0~2점 중 **{t}점**입니다."
    pred = dict(gold)
    r = rng.random()
    if r < 0.35:  # 숫자 지표 하나를 ±1
        k = rng.choice([k for k in METRICS if pred[k] is not None])
        pred[k] = min(2, max(0, pred[k] + rng.choice([-1, 1])))
    elif r < 0.45:  # 적용 범위 밖 지표에 점수를 넣음(null vs 0 혼동)
        nulls = [k for k in METRICS if pred[k] is None]
        if nulls:
            pred[rng.choice(nulls)] = 0
    total = compute_total(pred)["total"]
    if rng.random() < 0.07:  # 자기 모순: 지표와 다른 종합 점수
        total = rng.choice([x for x in TOTALS if x != total])
    drop = rng.choice(METRICS) if rng.random() < 0.04 else None  # 지표 줄 누락 → INVALID
    return "[dry-run 더미 응답]\n\n" + render_v2(pred, total, drop)


# ---------------------------------------------------------------- 문항 채점
def score_row(item: dict, text: str, stop: str) -> dict:
    """응답 텍스트 -> 채점 칼럼들."""
    gold = item["answer"]["scores"]
    gold_total = item["answer"]["total"]
    amb = set(item.get("ambiguous", []))
    out = {k: "" for k in ITEM_COLS if k.endswith("_exact")}
    out.update(pred_scores="", pred_total="", metrics_exact_all="", metrics_tolerant_ok="", null_match_all="",
               self_consistent="", total_within1=False, total_abs_err="", total_ok=False, parse_ok=False)
    if stop == "max_tokens":  # 잘린 응답은 INVALID
        return out
    if MODULE == "llm_scoring":
        pt = parse_v1(text)
        out["parse_ok"] = pt is not None
    else:
        pred, pt, ok = parse_v2(text)
        out["parse_ok"] = ok
        if not ok:
            # 지표 7개를 못 찾으면 INVALID: 지표·종합 모두 오답 처리
            for k in METRICS:
                out[f"{k}_exact"] = False
            out.update(metrics_exact_all=False, metrics_tolerant_ok=False, null_match_all=False)
            return out
        out["pred_scores"] = scores_to_str(pred)
        exact, tol, nm = {}, {}, {}
        for k in METRICS:
            g, p = gold[k], pred[k]
            exact[k] = (g == p)
            w1 = (g is None and p is None) or (g is not None and p is not None and abs(g - p) <= 1)
            tol[k] = exact[k] or (k in amb and w1)
            nm[k] = (g is None) == (p is None)
            out[f"{k}_exact"] = exact[k]
        out["metrics_exact_all"] = all(exact.values())
        out["metrics_tolerant_ok"] = all(tol.values())
        out["null_match_all"] = all(nm.values())
        # 자기 일관성: 모델이 낸 지표 점수(적용 범위 보정 전 그대로)에 서버 규칙을 적용한 값 == 모델이 말한 종합 점수
        out["self_consistent"] = (pt is not None and compute_total(pred)["total"] == pt)
    if pt is not None:
        out["pred_total"] = pt
        out["total_ok"] = (pt == gold_total)
        out["total_abs_err"] = abs(pt - gold_total)
        out["total_within1"] = abs(pt - gold_total) <= 1
    return out


def evaluate_one(client, item: dict, run_id: str, dry: bool) -> dict:
    row = {
        "run_id": run_id, "id": item["id"], "difficulty": item.get("difficulty", ""),
        "tags": "|".join(item.get("tags", [])), "question": item["question"], "category": item["category"],
        "gold_total": item["answer"]["total"], "gold_scores": scores_to_str(item["answer"]["scores"]),
        "error": "", "latency_sec": 0.0, "input_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0,
        "output_tokens": 0, "stop_reason": "", "raw_output": "", "refusals": 0,
    }
    if dry:
        t0 = time.perf_counter()
        text = dry_predict(item)
        row.update(raw_output=text, stop_reason="dry_run", latency_sec=round(time.perf_counter() - t0, 3))
    else:
        r = call_model(client, build_user_message(item))
        u = r["usage"]
        row.update(raw_output=r["text"], stop_reason=r["stop"], latency_sec=round(r["latency"], 2),
                   input_tokens=u["input"], cache_read_tokens=u["cache_read"],
                   cache_write_tokens=u["cache_write"], output_tokens=u["output"], error=r["error"],
                   refusals=r.get("refusals", 0))
    if row["error"]:
        row.update(score_row(item, "", "error"))
        row["parse_ok"] = False
    else:
        row.update(score_row(item, row["raw_output"], row["stop_reason"]))
    row["correct"] = (row["error"] == "" and row["total_ok"] is True)
    row["timestamp"] = now()
    return row


# ---------------------------------------------------------------- 메트릭 (items CSV 행에서 다시 계산)
def is_true(v) -> bool:
    return v is True or str(v) == "True"


def to_int(v):
    return None if v in ("", None) else int(float(v))


def compute_metrics(rows: list, module: str) -> dict:
    n = len(rows)
    v2 = module != "llm_scoring"
    correct = sum(is_true(r["correct"]) for r in rows)
    gold_t = [to_int(r["gold_total"]) for r in rows]
    pred_t = [to_int(r["pred_total"]) if not r["error"] else None for r in rows]
    per = {}
    for c in TOTALS:
        tp = sum(1 for g, p in zip(gold_t, pred_t) if g == c and p == c)
        pn = sum(1 for p in pred_t if p == c)
        gn = sum(1 for g in gold_t if g == c)
        p_ = tp / pn if pn else 0.0
        r_ = tp / gn if gn else 0.0
        per[c] = dict(precision=p_, recall=r_, f1=(2 * p_ * r_ / (p_ + r_) if p_ + r_ else 0.0), support=gn)
    parsed = [(g, p) for g, p in zip(gold_t, pred_t) if p is not None]
    conf = {str(g): Counter() for g in TOTALS}
    for r, p in zip(rows, pred_t):
        col = "오류" if r["error"] else (str(p) if p is not None else INVALID)
        conf.setdefault(str(r["gold_total"]), Counter())[col] += 1
    # 지표별: gold/pred 점수 문자열에서 다시 계산(파싱 실패 행은 모두 불일치로 센다)
    bym = {k: dict(n=0, exact=0, within1=0, null_n=0, null_match=0) for k in METRICS}
    exact_all = tol_all = 0
    sc_n = sc_ok = 0
    for r in rows:
        g = str_to_scores(r["gold_scores"])
        p = str_to_scores(r["pred_scores"]) if not r["error"] else None
        for k in METRICS:
            d = bym[k]
            d["null_n"] += 1
            if p is not None and (g[k] is None) == (p[k] is None):
                d["null_match"] += 1
            if g[k] is None:
                continue
            d["n"] += 1
            if p is not None and p[k] is not None:
                d["exact"] += (p[k] == g[k])
                d["within1"] += abs(p[k] - g[k]) <= 1
        exact_all += is_true(r["metrics_exact_all"])
        tol_all += is_true(r["metrics_tolerant_ok"])
        if p is not None and r["pred_total"] != "":
            sc_n += 1
            sc_ok += is_true(r["self_consistent"])
    tags = defaultdict(lambda: [0, 0])
    for r in rows:
        for t in filter(None, r["tags"].split("|")):
            tags[t][0] += 1
            tags[t][1] += is_true(r["correct"])
    s = lambda k: sum(int(float(r[k] or 0)) for r in rows)  # noqa: E731
    lat_all = [float(r["latency_sec"]) for r in rows if r["latency_sec"] not in ("", None)]
    null_pairs = sum(d["null_n"] for d in bym.values())
    return dict(
        v2=v2, n=n, correct=correct, errors=sum(1 for r in rows if r["error"]),
        parse_fail=sum(1 for r in rows if not is_true(r["parse_ok"])),
        accuracy=correct / n if n else 0.0, per=per, macro_f1=sum(p["f1"] for p in per.values()) / 3,
        within1=(sum(1 for g, p in parsed if abs(g - p) <= 1) / n if n else 0.0),
        mae=(sum(abs(g - p) for g, p in parsed) / len(parsed) if parsed else None),
        self_consistent=(sc_ok / sc_n if (v2 and sc_n) else None),
        exact_all=(exact_all / n if (v2 and n) else None), tolerant=(tol_all / n if (v2 and n) else None),
        bym=bym, null_match=(sum(d["null_match"] for d in bym.values()) / null_pairs if (v2 and null_pairs) else None),
        conf=conf, tags=tags, lat=latency_summary(lat_all), cost=cost_summary(PRICE_MODEL, rows, correct),
        tok_in=s("input_tokens"), tok_cr=s("cache_read_tokens"), tok_cw=s("cache_write_tokens"),
        tok_out=s("output_tokens"),
    )


def metric_acc(m, k):
    d = m["bym"][k]
    return (d["exact"] / d["n"]) if (m["v2"] and d["n"]) else None


def conf_norm(m: dict, g: str, c: str) -> float:
    tot = sum(m["conf"][g].values())
    return m["conf"][g][c] / tot if tot else 0.0


def fmt(x, nd=4):
    return "" if x is None else round(x, nd)


def pct(x):
    return "-" if x is None else f"{x:.1%}"


class Reporter:
    def __init__(self, out_dir: Path, run_id: str, model: str, module: str, note: str, n_total: int):
        self.out_dir, self.run_id, self.model, self.module, self.note, self.n_total = (
            out_dir, run_id, model, module, note, n_total)
        self.items_path = out_dir / f"{run_id}_items.csv"
        self.summary_path = out_dir / "score_summary.csv"
        self.conf_path = out_dir / f"{run_id}_confusion.csv"
        self.conf_norm_path = out_dir / f"{run_id}_confusion_norm.csv"
        self.conf_html_path = out_dir / f"{run_id}_confusion.html"
        self.metric_path = out_dir / f"{run_id}_by_metric.csv"
        self.tag_path = out_dir / f"{run_id}_by_tag.csv"
        self.err_path = out_dir / f"{run_id}_errors.csv"
        prev = next((r for r in read_csv(self.summary_path) if r["run_id"] == run_id), None)
        self.started_at = prev["started_at"] if prev else now()

    def write_confusion_html(self, m: dict) -> None:
        head = "".join(f"<th>{c}</th>" for c in CONF_COLS)
        body = []
        for g in map(str, TOTALS):
            tot = sum(m["conf"][g].values())
            cells = []
            for c in CONF_COLS:
                n = m["conf"][g][c]
                ratio = conf_norm(m, g, c)
                diag = (g == c)
                rgb = "37,99,235" if diag else "220,38,38"
                alpha = 0.08 + 0.72 * ratio if n else 0
                fg = "#fff" if alpha > 0.5 else "#111"
                cells.append(f'<td style="background:rgba({rgb},{alpha:.2f});color:{fg}">'
                             f'<b>{n}</b><br><small>{ratio:.0%}</small></td>')
            body.append(f"<tr><th>{g}점 <small>(n={tot})</small></th>{''.join(cells)}</tr>")
        mae = "-" if m["mae"] is None else f"{m['mae']:.3f}"
        html = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><title>혼동 행렬 {self.run_id}</title>
<style>
body{{font-family:'Malgun Gothic',sans-serif;margin:24px}}
table{{border-collapse:collapse}} th,td{{border:1px solid #bbb;padding:8px 14px;text-align:center;min-width:64px}}
th{{background:#f3f4f6}} small{{font-weight:normal;opacity:.8}}
.legend span{{display:inline-block;padding:2px 10px;margin-right:8px;border:1px solid #bbb}}
</style></head><body>
<h2>혼동 행렬 (종합 점수 0/1/2)</h2>
<p>run_id: {self.run_id} / 모듈: {self.module} / 모델: {self.model} / 완료 {m["n"]}/{self.n_total} /
정확도 {m["accuracy"]:.1%} / macro F1 {m["macro_f1"]:.4f} / MAE {mae}</p>
<p class="legend"><span style="background:rgba(37,99,235,.5)">대각선(정답)</span><span style="background:rgba(220,38,38,.5)">비대각선(오답)</span> 칸: 개수, 아래는 행(정답) 기준 비율. INVALID=파싱 실패, 오류=API 오류</p>
<table><tr><th>정답＼예측</th>{head}</tr>
{''.join(body)}
</table>
</body></html>"""
        atomic_write_text(self.conf_html_path, html)

    def refresh(self, status: str) -> dict:
        """items CSV 전체를 다시 읽어 요약과 부가 산출물을 갱신한다."""
        rows = list(load_items(self.items_path).values())
        m = compute_metrics(rows, self.module)
        row = {
            "run_id": self.run_id, "started_at": self.started_at, "updated_at": now(), "status": status,
            "model": self.model, "module": self.module, "note": self.note, "n_total": self.n_total,
            "n_done": m["n"], "error_count": m["errors"],
            "parse_fail_rate": fmt(m["parse_fail"] / m["n"] if m["n"] else None),
            "total_acc": fmt(m["accuracy"]), "total_macro_f1": fmt(m["macro_f1"]),
            "f1_0": fmt(m["per"][0]["f1"]), "f1_1": fmt(m["per"][1]["f1"]), "f1_2": fmt(m["per"][2]["f1"]),
            "total_within1_rate": fmt(m["within1"]), "total_mae": fmt(m["mae"]),
            "self_consistent_rate": fmt(m["self_consistent"]), "metrics_exact_all_rate": fmt(m["exact_all"]),
            "metrics_tolerant_rate": fmt(m["tolerant"]), "null_match_rate": fmt(m["null_match"]),
            "lat_mean": fmt(m["lat"]["mean"], 3), "lat_p50": fmt(m["lat"]["p50"], 3),
            "lat_p95": fmt(m["lat"]["p95"], 3), "lat_max": fmt(m["lat"]["max"], 3),
            "total_input_tokens": m["tok_in"], "total_cache_read_tokens": m["tok_cr"],
            "total_cache_write_tokens": m["tok_cw"], "total_output_tokens": m["tok_out"],
            "total_cost_usd": fmt(m["cost"]["total_cost_usd"], 6), "avg_cost_usd": fmt(m["cost"]["avg_cost_usd"], 6),
            "cost_per_1k_usd": fmt(m["cost"]["cost_per_1k_usd"], 4),
            "cost_per_correct_usd": fmt(m["cost"]["cost_per_correct_usd"], 6),
        }
        for k in METRICS:
            row[f"{k}_acc"] = fmt(metric_acc(m, k))
        existing = read_csv(self.summary_path)
        merged, placed = [], False
        for r in existing:
            if r["run_id"] == self.run_id:
                merged.append(row)
                placed = True
            else:
                merged.append(r)
        if not placed:
            merged.append(row)
        for r in merged:
            for c in SUMMARY_COLS:
                if r.get(c) is None:
                    r[c] = ""
        atomic_write_csv(self.summary_path, SUMMARY_COLS, merged)
        key = "정답\\예측"
        atomic_write_csv(self.conf_path, [key] + CONF_COLS,
                         [{key: g, **{c: m["conf"][g][c] for c in CONF_COLS}} for g in map(str, TOTALS)])
        atomic_write_csv(self.conf_norm_path, [key] + CONF_COLS,
                         [{key: g, **{c: fmt(conf_norm(m, g, c)) for c in CONF_COLS}} for g in map(str, TOTALS)])
        self.write_confusion_html(m)
        mrows = []
        for k in METRICS:
            d = m["bym"][k]
            mrows.append({
                "metric": k, "name": METRIC_NAMES[k], "n": d["n"],
                "exact_acc": fmt(d["exact"] / d["n"] if (m["v2"] and d["n"]) else None),
                "within1": fmt(d["within1"] / d["n"] if (m["v2"] and d["n"]) else None),
                "null_match": fmt(d["null_match"] / d["null_n"] if (m["v2"] and d["null_n"]) else None),
            })
        atomic_write_csv(self.metric_path, ["metric", "name", "n", "exact_acc", "within1", "null_match"], mrows)
        atomic_write_csv(self.tag_path, ["tag", "n", "correct", "total_acc"],
                         [{"tag": t, "n": n, "correct": c, "total_acc": fmt(c / n)}
                          for t, (n, c) in sorted(m["tags"].items(), key=lambda kv: (-kv[1][0], kv[0]))])
        wrong = sorted((r for r in rows if not is_true(r["correct"])), key=lambda r: r["id"])
        atomic_write_csv(self.err_path, ["id", "category", "question", "gold_scores", "pred_scores", "gold_total",
                                         "pred_total", "parse_ok", "error"], wrong)
        return m


# ---------------------------------------------------------------- 콘솔 요약
def print_report(m: dict, rows: list, rep: Reporter, status: str) -> None:
    print("\n" + "=" * 64)
    print(f"스코어링 평가 요약 ({status})  run_id={rep.run_id}  모듈={rep.module}  모델={rep.model}")
    print("=" * 64)
    print(f"완료 문항: {m['n']}/{rep.n_total}   오류: {m['errors']}   파싱 실패(INVALID 포함): {m['parse_fail']}")
    mae = "-" if m["mae"] is None else f"{m['mae']:.3f}"
    print(f"[종합 점수] 정확도 {m['accuracy']:.1%} ({m['correct']}/{m['n']})   macro F1 {m['macro_f1']:.4f}   "
          f"±1 이내 {m['within1']:.1%}   MAE {mae}")
    print("  " + "   ".join(f"{c}점 F1 {m['per'][c]['f1']:.3f} (n={m['per'][c]['support']})" for c in TOTALS))
    if m["v2"]:
        print("\n[지표별 정확도] (정답이 null이 아닌 문항 기준 / null 일치는 전체 문항 기준)")
        print(f"  {'지표':<22}{'n':>4}{'정확':>9}{'±1':>9}{'null일치':>10}")
        for k in METRICS:
            d = m["bym"][k]
            ex = d["exact"] / d["n"] if d["n"] else None
            w1 = d["within1"] / d["n"] if d["n"] else None
            nm = d["null_match"] / d["null_n"] if d["null_n"] else None
            print(f"  {k.upper() + ' ' + METRIC_NAMES[k]:<22}{d['n']:>4}{pct(ex):>9}{pct(w1):>9}{pct(nm):>10}")
        print(f"  지표 7개 모두 일치 {pct(m['exact_all'])}   모호 지표 ±1 허용 {pct(m['tolerant'])}   "
              f"null 일치율 {pct(m['null_match'])}   자기 일관성 {pct(m['self_consistent'])}")
    else:
        print("\n[지표별 정확도] v1(llm_scoring)은 지표별 점수가 없어 종합 점수만 평가합니다.")
    L, C = m["lat"], m["cost"]
    print(f"\n[속도] 평균 {L['mean']:.2f}s / p50 {L['p50']:.2f}s / p95 {L['p95']:.2f}s / 최대 {L['max']:.2f}s")
    print(f"[비용] 총 ${C['total_cost_usd']:.4f}, 요청당 ${C['avg_cost_usd']:.6f}, "
          f"1,000건당 ${C['cost_per_1k_usd']:.4f}, 정답당 ${C['cost_per_correct_usd']:.6f}"
          f"  (토큰x단가 추정, 모델 {PRICE_MODEL}{', dry-run은 0' if rep.model == 'dry-run' else ''})")
    print(f"  토큰 입력/캐시읽기/캐시쓰기/출력: {m['tok_in']}/{m['tok_cr']}/{m['tok_cw']}/{m['tok_out']}")
    print("\n[혼동 행렬] 행=정답 종합 점수, 열=예측")
    print("  " + f"{'':<6}" + "".join(f"{c:>9}" for c in CONF_COLS))
    for g in map(str, TOTALS):
        print("  " + f"{g + '점':<6}" + "".join(f"{m['conf'][g][c]:>9}" for c in CONF_COLS))
    wrong = sorted((r for r in rows if not is_true(r["correct"])), key=lambda r: r["id"])
    print(f"\n[틀린 문항] {len(wrong)}개 (종합 점수 기준)")
    for r in wrong:
        pred = r["pred_total"] if r["pred_total"] != "" else ("오류" if r["error"] else INVALID)
        print(f"  {r['id']}  [{r['category']}] {r['gold_total']} -> {pred}  {r['question'][:40]}")
    print("\n[결과 파일]")
    for p in (rep.items_path, rep.summary_path, rep.conf_path, rep.conf_norm_path, rep.conf_html_path,
              rep.metric_path, rep.tag_path, rep.err_path):
        print(f"  {p}")


# ---------------------------------------------------------------- 파서 단위 테스트
def selftest() -> int:
    global MODULE
    cases = 0

    def check(cond, msg):
        nonlocal cases
        cases += 1
        if not cond:
            raise AssertionError(msg)
        print(f"  OK {cases:>2}. {msg}")

    print("[selftest] 파서/채점 단위 테스트")
    full = {"m1": 1, "m2": 2, "m3": None, "m4": None, "m5": 0, "m6": 1, "m7": 2}
    s, t, ok = parse_v2(render_v2(full, 1))
    check(ok and s == full and t == 1, "기본 v2 형식: 숫자와 빈 값(점수 뒤 공백) 파싱")
    txt = ("## 2. 지표별 채점\n- **M1 대상 식별 정보**: \"NB-1\" → **점수 2**\n- M2 문제: x → 점수: 1점\n"
           "- M3 시점: 장애 아님 → 점수 (빈 값)\n- M4 조치: → 점수 빈 값\n- M5 영향: -> 점수 0\n"
           "- M6 필수: => 점수 2\n- M7 명확: → 점수 2 \n\n## 최종 결과\n**종합 점수: 2**\n")
    s, t, ok = parse_v2(txt)
    check(ok and s == {"m1": 2, "m2": 1, "m3": None, "m4": None, "m5": 0, "m6": 2, "m7": 2} and t == 2,
          "굵게 표시, '점수: 1점', '(빈 값)', '빈 값', '->', '=>' 변형")
    s, t, ok = parse_v2(render_v2(full, 1, drop="m4"))
    check(not ok and s is None, "지표 줄이 6개면 parse_ok=False")
    s, t, ok = parse_v2(render_v2(full, None))
    check(ok and t is None, "종합 점수가 비면 None")
    two = ("## 2. 지표별 채점\n" + "\n".join(f"- M{i} x: → 점수 1" for i in range(1, 8)) +
           "\n\n## 4. 검증\n- M1 대상 식별 정보: 재확인 → 점수 2\n\n## 최종 결과\n종합 점수: 1\n")
    s, t, ok = parse_v2(two)
    check(ok and s["m1"] == 1 and t == 1, "검증 단계에서 지표를 다시 언급해도 '2. 지표별 채점' 구간 값 사용")
    s, t, ok = parse_v2("## 3. 합산\n종합 점수: 0점이 아니라...\n## 최종 결과\n종합 점수: 2\n" +
                        "\n".join(f"- M{i} x → 점수 2" for i in range(1, 8)))
    check(ok and t == 2, "종합 점수는 '최종 결과' 구간의 값을 우선")
    check(compute_total({"m1": 2, "m2": 0, "m3": 2, "m4": 2, "m5": 2, "m6": 2, "m7": 2})["total"] == 0,
          "compute_total: M2=0이면 종합 0")
    check(compute_total({"m1": 1, "m2": 2, "m3": None, "m4": None, "m5": None, "m6": 1, "m7": 2})["total"] == 2,
          "compute_total: R=0.75 경계는 2점")
    check(compute_total({k: None for k in METRICS})["total"] is None, "compute_total: 판정 지표 0개면 None")
    check(parse_v1("정보 완성도를 0~2점으로 판정하면 **1점**입니다.") == 1, "v1: 범위 표기(0~2점) 무시 후 굵은 점수")
    check(parse_v1("## 판정 결과: 0점\n이유: ...") == 0, "v1: '판정 결과: 0점'")
    check(parse_v1("종합 점수: 2/2\n충분합니다.") == 2, "v1: '종합 점수: 2/2'")
    check(parse_v1("**점수: 1점 / 2점**\n누락 항목을 보완하면 2점 수준") == 1, "v1(실제 응답 형식): '**점수: 1점 / 2점**'")
    check(parse_v1("**판정: 0점 (부족)**\n보완하면 1점이 됩니다.") == 0, "v1(실제 응답 형식): '**판정: 0점 (부족)**'")
    check(parse_v1("점수를 매기기 어렵습니다.") is None, "v1: 점수 없으면 None")
    check(str_to_scores(scores_to_str(full)) == full and scores_to_str(None) == "", "점수 문자열 왕복 변환")
    MODULE = "llm_scoring_v2"
    item = {"id": "t", "answer": {"scores": full, "total": 1}, "ambiguous": ["m1"]}
    pred = dict(full, m1=2)
    r = score_row(item, render_v2(pred, compute_total(pred)["total"]), "end_turn")
    check(r["m1_exact"] is False and r["metrics_tolerant_ok"] is True and r["null_match_all"] is True,
          "채점: 모호 지표 ±1은 tolerant 통과, exact 실패")
    pred = dict(full, m3=0)
    r = score_row(item, render_v2(pred, 2), "end_turn")
    check(r["null_match_all"] is False and r["self_consistent"] is False and r["total_ok"] is False,
          "채점: null 자리에 0점 → null 불일치, 지표와 다른 종합 점수 → 자기 불일치")
    r = score_row(item, render_v2(full, 1), "max_tokens")
    check(r["parse_ok"] is False and r["total_ok"] is False, "채점: max_tokens로 잘린 응답은 INVALID")
    print(f"[selftest] {cases}개 모두 통과")
    return 0


# ---------------------------------------------------------------- 메인
def parse_args():
    ap = argparse.ArgumentParser(description="IT 문의 스코어링(llm_scoring_v2) 평가: 결과를 CSV에 계속 갱신하며 저장한다.")
    ap.add_argument("--data", default=str(HERE / "score_eval.jsonl"), help="평가 데이터 JSONL (기본: eval/score_eval.jsonl)")
    ap.add_argument("--out-dir", default=str(HERE / "results"), help="결과 저장 폴더 (기본: eval/results)")
    ap.add_argument("--run-id", default=None,
                    help="실행 ID (기본: scr_YYYYMMDD_HHMMSS). 이미 있는 ID를 주면 이어서 실행(완료된 문항은 건너뜀)")
    ap.add_argument("--workers", type=int, default=4, help="병렬 호출 수 (기본 4)")
    ap.add_argument("--limit", type=int, default=None, help="앞에서 N개만 평가")
    ap.add_argument("--ids", default=None, help="쉼표로 구분한 특정 id만 평가 (예: scr-001,scr-002)")
    ap.add_argument("--only-hard", action="store_true", help="difficulty가 hard인 문항만 평가")
    ap.add_argument("--dry-run", action="store_true",
                    help="API 호출 없이 더미 응답(실제 출력 형식)으로 파이프라인만 검증 (run-id에 dryrun_scr_ 접두사)")
    ap.add_argument("--module", default="llm_scoring_v2", choices=["llm_scoring", "llm_scoring_v2"],
                    help="평가할 채점기 모듈 (llm_scoring=베이스라인 v1·종합 점수만 평가, llm_scoring_v2=루브릭 v2, 기본 llm_scoring_v2)")
    ap.add_argument("--refusal-retries", type=int, default=0,
                    help="모델 거절(refusal) 시 같은 요청을 다시 보낼 횟수 (기본 0=재시도 안 함)")
    ap.add_argument("--note", default="", help="요약 CSV에 남길 실험 메모 (예: 'v2 baseline')")
    ap.add_argument("--selftest", action="store_true", help="파서·채점 단위 테스트만 실행하고 끝냄 (API 호출 없음)")
    ap.add_argument("--fail-after", type=int, default=None, help=argparse.SUPPRESS)  # 검증용 숨은 옵션
    return ap.parse_args()


def main() -> int:
    global MODULE, MODEL, SYSTEM_PROMPT, REFUSAL_RETRIES
    args = parse_args()
    if args.selftest:
        return selftest()
    MODULE = args.module
    REFUSAL_RETRIES = max(0, args.refusal_retries)
    mod = importlib.import_module(MODULE)  # 모듈 import 시 .env 도 읽힌다(load_dotenv)
    MODEL, SYSTEM_PROMPT = mod.MODEL, mod.SYSTEM_PROMPT
    args.note = f"[{MODULE}{f' refusal-retries={REFUSAL_RETRIES}' if REFUSAL_RETRIES else ''}] {args.note}".strip()
    items = [json.loads(l) for l in Path(args.data).read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.ids:
        wanted = [s.strip() for s in args.ids.split(",") if s.strip()]
        missing = set(wanted) - {i["id"] for i in items}
        if missing:
            print(f"[오류] 데이터에 없는 id: {sorted(missing)}", file=sys.stderr)
            return 2
        items = [i for i in items if i["id"] in set(wanted)]
    if args.only_hard:
        items = [i for i in items if i.get("difficulty") == "hard"]
    if args.limit is not None:
        items = items[: args.limit]
    if not items:
        print("[오류] 평가할 문항이 없습니다.", file=sys.stderr)
        return 2

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_id = args.run_id or (f"dryrun_scr_{ts}" if args.dry_run else f"scr_{ts}")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    client = None
    if not args.dry_run:
        client = None  # 헤드리스 모드(claude -p): API 키 없이 로그인된 Claude Code로 호출

    model = "dry-run" if args.dry_run else MODEL
    writer = ItemWriter(out_dir / f"{run_id}_items.csv")
    rep = Reporter(out_dir, run_id, model, MODULE, args.note, len(items))
    # 이미 성공적으로 끝난 id는 건너뛴다(오류로 끝난 문항은 다시 시도하며, 집계에는 마지막 행이 쓰인다)
    prior = load_items(rep.items_path)
    done_ids = {i for i, r in prior.items() if not r["error"]}
    todo = [i for i in items if i["id"] not in done_ids]
    print(f"run_id={run_id}  모듈={MODULE}  대상 {len(items)}개 중 이미 완료 {len(items) - len(todo)}개, 실행 {len(todo)}개"
          f"{'  [dry-run]' if args.dry_run else ''}")

    status = "running"
    rep.refresh(status)
    n_run = 0
    base = len(items) - len(todo)
    ex = ThreadPoolExecutor(max_workers=max(1, args.workers))
    try:
        futs = {ex.submit(evaluate_one, client, it, run_id, args.dry_run): it for it in todo}
        for fut in as_completed(futs):
            row = fut.result()
            writer.append(row)
            n_run += 1
            mark = "O" if row["correct"] else "X"
            if row["error"]:
                pred = f"오류({row['error'][:40]})"
            elif row["pred_total"] == "":
                pred = INVALID
            else:
                pred = row["pred_total"]
            extra = f" 지표일치={'Y' if row['metrics_exact_all'] else 'N'}" if MODULE != "llm_scoring" and row["parse_ok"] else ""
            print(f"[{base + n_run}/{len(items)}] {row['id']} 정답={row['gold_total']} 예측={pred} {mark}{extra} "
                  f"{row['latency_sec']}s", flush=True)
            if n_run % 10 == 0:
                rep.refresh("running")
            if args.fail_after is not None and n_run >= args.fail_after:
                raise KeyboardInterrupt("--fail-after 시뮬레이션")
        status = "finished"
    except KeyboardInterrupt:
        status = "interrupted"
        print("\n[중단] 지금까지의 결과를 저장합니다. 같은 --run-id로 다시 실행하면 이어서 진행합니다.")
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
        if status == "running":
            status = "interrupted"
        m = rep.refresh(status)
    rows = list(load_items(rep.items_path).values())
    print_report(m, rows, rep, status)
    return 0 if status == "finished" else 130


if __name__ == "__main__":
    sys.exit(main())
