"""IT 문의 분류(llm_cls_v2) 평가 스크립트.

평가 데이터(eval/cls_eval.jsonl)를 읽어 llm_cls_v2의 SYSTEM_PROMPT/MODEL 그대로 Claude를 호출하고,
문항이 끝날 때마다 결과 CSV에 즉시 append 하며, 요약/혼동행렬/태그별 정확도 CSV를 계속 갱신한다.

실행 예 (프로젝트 루트에서):
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_cls_eval.py --note "baseline v2 prompt"
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_cls_eval.py --only-hard
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_cls_eval.py --run-id cls_20260101_120000   # 이어서 실행
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_cls_eval.py --dry-run                      # API 호출 없이 검증
"""

import argparse
import csv
import json
import os
import random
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

import importlib  # noqa: E402
import re  # noqa: E402

from llm_extract_v2 import get_label  # noqa: E402

sys.path.insert(0, str(HERE))
from common_metrics import cost_summary, latency_summary  # noqa: E402

PRICE_MODEL = "claude-haiku-5-5"  # common_metrics.PRICES 의 키. 비용 계산에 쓴다.

# 평가 대상 모듈(--module)의 MODEL/SYSTEM_PROMPT. main()에서 채운다.
MODULE = "llm_cls_v2"
MODEL = None
SYSTEM_PROMPT = None
# llm_cls(v1)는 자연어 응답("이 문의는 권한에 해당합니다...")이라 별도 파서를 쓴다.
V1_PRIMARY = re.compile(r"(?:이\s*)?문의는\s*[\"'*`]*\s*(장애|권한|사용법|기타)")

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

CLASSES = ["장애", "권한", "사용법", "기타", "빈 값"]  # 정답/예측 5개 클래스
INVALID = "INVALID"
CONF_COLS = CLASSES + [INVALID, "오류"]
EMPTY_ANSWER = "빈 값"
MARKER = "## 최종 분류"
MAX_RETRIES = 2
REFUSAL_RETRIES = 0  # --refusal-retries: refusal(모델 거절) 응답을 다시 시도할 횟수. 0이면 재시도 없이 오류로 기록

ITEM_COLS = [
    "run_id", "timestamp", "id", "difficulty", "tags", "question", "answer", "predicted",
    "correct", "error", "latency_sec", "input_tokens", "cache_read_tokens",
    "cache_write_tokens", "output_tokens", "stop_reason", "raw_output", "refusals",
]
SUMMARY_COLS = [
    "run_id", "started_at", "updated_at", "status", "model", "note", "n_total", "n_done",
    "accuracy", "macro_f1", "f1_장애", "f1_권한", "f1_사용법", "f1_기타", "f1_빈값",
    "acc_easy", "acc_medium", "acc_hard", "error_count", "avg_latency_sec",
    "total_input_tokens", "total_cache_read_tokens", "total_cache_write_tokens",
    "total_output_tokens",
    "lat_mean", "lat_p50", "lat_p95", "lat_max",
    "total_cost_usd", "avg_cost_usd", "cost_per_1k_usd", "cost_per_correct_usd",
    # 보조 칼럼: F1 계산 근거(정밀도/재현율)
    "precision_장애", "precision_권한", "precision_사용법", "precision_기타", "precision_빈값",
    "recall_장애", "recall_권한", "recall_사용법", "recall_기타", "recall_빈값",
]
SHORT = {"장애": "장애", "권한": "권한", "사용법": "사용법", "기타": "기타", "빈 값": "빈값"}
F1_KEY = {"장애": "f1_장애", "권한": "f1_권한", "사용법": "f1_사용법", "기타": "f1_기타", "빈 값": "f1_빈값"}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 파일 입출력
def atomic_write_csv(path: Path, cols, rows) -> None:
    """임시 파일에 쓰고 os.replace 로 교체. 엑셀이 파일을 잡고 있으면 경고만 하고 넘어간다."""
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
        f.flush()
        os.fsync(f.fileno())
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.3)
    print(f"[경고] {path.name} 을(를) 갱신하지 못했습니다(다른 프로그램이 열고 있나요?). 다음 갱신 때 다시 시도합니다.",
          file=sys.stderr)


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


# ---------------------------------------------------------------- 분류 호출
def normalize_label(label: str) -> str:
    label = label.strip().strip("*`'\" .。").strip()
    if label == "":
        return EMPTY_ANSWER
    return label if label in CLASSES[:4] else INVALID


def parse_prediction_v1(text: str) -> str:
    """llm_cls(v1) 자연어 응답 -> 예측값. 1) '이 문의는 <분류>' 패턴, 2) 없으면 본문에 처음 등장하는 분류명. 둘 다 없으면 INVALID.
    v1에는 빈 값 개념이 없어서 '빈 값'은 절대 나오지 않는다."""
    m = V1_PRIMARY.search(text)
    if m:
        return m.group(1)
    hits = sorted((text.find(c), c) for c in CLASSES[:4] if c in text)
    return hits[0][1] if hits else INVALID


def parse_prediction(text: str, stop_reason: str) -> str:
    """응답 텍스트 -> 예측값. v2는 마커가 없거나(잘림 포함) 4개 분류 외의 값이면 INVALID."""
    if stop_reason == "max_tokens":
        return INVALID
    if MODULE == "llm_cls":
        return parse_prediction_v1(text)
    if MARKER not in text:
        return INVALID
    return normalize_label(get_label(text))


def call_model(client, question: str):
    """실제 호출. 반환: dict(text, stop_reason, usage..., latency, error)."""
    usage = Counter()
    latency = 0.0
    last_err = ""
    refusals = 0  # 받은 refusal 응답 수
    for attempt in range(MAX_RETRIES + REFUSAL_RETRIES + 1):
        if attempt:
            time.sleep(min(2 ** attempt, 8))  # 2s, 4s, 8s
        t0 = time.perf_counter()
        r = headless.call(SYSTEM_PROMPT, question, effort=None)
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
                continue  # 거절은 비결정적이라 같은 요청을 다시 보낸다
            return dict(text="", stop=stop, usage=usage, latency=latency, error="refusal", refusals=refusals)
        text = r.text
        if not text.strip():
            last_err = "빈 응답"
            continue
        return dict(text=text, stop=stop, usage=usage, latency=latency, error="", refusals=refusals)
    return dict(text="", stop="", usage=usage, latency=latency, error=last_err or "알 수 없는 오류", refusals=refusals)


# ---------------------------------------------------------------- Gemini (모델 비교 실험용)
PROVIDER = "claude"  # --provider. gemini면 같은 SYSTEM_PROMPT로 Gemini REST API를 호출한다.
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_KEY = None
GEMINI_REFUSAL = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}


def call_gemini(question: str):
    """Gemini generateContent 호출. call_model과 같은 dict를 돌려준다.
    sampling 파라미터(temperature 등)는 Claude 쪽과 같이 보내지 않고 기본값을 쓴다.
    토큰: 입력 = promptTokenCount - cachedContentTokenCount, 캐시 읽기 = cachedContentTokenCount,
          출력 = candidatesTokenCount + thoughtsTokenCount (thinking 토큰은 출력 단가로 과금)."""
    import urllib.error
    import urllib.request
    usage = Counter()
    latency = 0.0
    last_err = ""
    refusals = 0
    body = json.dumps({
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": question}]}],
        "generationConfig": {"maxOutputTokens": 4000},
    }).encode("utf-8")
    attempt = 0
    while attempt <= MAX_RETRIES + REFUSAL_RETRIES + 4:  # 429(분당 한도)는 조금 더 기다려 준다
        if attempt:
            print(f"  [gemini 재시도 {attempt}] {last_err[:120]}", file=sys.stderr, flush=True)
            time.sleep(min(2 ** attempt, 20))
        attempt += 1
        req = urllib.request.Request(GEMINI_URL.format(model=MODEL), data=body, method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": GEMINI_KEY})
        t0 = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as e:
            latency += time.perf_counter() - t0
            last_err = f"HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}"
            if e.code not in (408, 429) and e.code < 500:
                break
            continue
        except (urllib.error.URLError, TimeoutError) as e:
            latency += time.perf_counter() - t0
            last_err = f"{type(e).__name__}: {e}"
            continue
        latency += time.perf_counter() - t0
        um = data.get("usageMetadata", {})
        cached = um.get("cachedContentTokenCount", 0) or 0
        usage["input"] += (um.get("promptTokenCount", 0) or 0) - cached
        usage["cache_read"] += cached
        usage["output"] += (um.get("candidatesTokenCount", 0) or 0) + (um.get("thoughtsTokenCount", 0) or 0)
        cands = data.get("candidates") or []
        finish = (cands[0].get("finishReason") if cands else "") or ""
        blocked = (data.get("promptFeedback") or {}).get("blockReason")
        if blocked or finish in GEMINI_REFUSAL:
            refusals += 1
            last_err = "refusal"
            if refusals <= REFUSAL_RETRIES:
                continue
            return dict(text="", stop="refusal", usage=usage, latency=latency, error="refusal", refusals=refusals)
        stop = "max_tokens" if finish == "MAX_TOKENS" else ("end_turn" if finish == "STOP" else finish.lower())
        parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text.strip():
            last_err = f"빈 응답 (finishReason={finish})"
            continue
        return dict(text=text, stop=stop, usage=usage, latency=latency, error="", refusals=refusals)
    return dict(text="", stop="", usage=usage, latency=latency, error=last_err or "알 수 없는 오류", refusals=refusals)


def dry_predict(item: dict):
    rng = random.Random(zlib.crc32(item["id"].encode()))
    time.sleep(rng.uniform(0.005, 0.03))
    ans = item["answer"]
    pred = ans
    if rng.random() < 0.2:
        pred = rng.choice([c for c in CLASSES + [INVALID] if c != ans])
    shown = "" if pred in (EMPTY_ANSWER, INVALID) else pred
    text = f"[dry-run 더미 응답]\n\n{MARKER}\n{shown}\n"
    if pred == INVALID:
        text = f"[dry-run 더미 응답]\n\n{MARKER}\n모름\n"
    return pred, text


def evaluate_one(client, item: dict, run_id: str, dry: bool) -> dict:
    row = {
        "run_id": run_id, "id": item["id"], "difficulty": item.get("difficulty", ""),
        "tags": "|".join(item.get("tags", [])), "question": item["question"], "answer": item["answer"],
        "predicted": "", "correct": False, "error": "", "latency_sec": 0.0, "input_tokens": 0,
        "cache_read_tokens": 0, "cache_write_tokens": 0, "output_tokens": 0, "stop_reason": "",
        "raw_output": "", "refusals": 0,
    }
    if dry:
        t0 = time.perf_counter()
        pred, text = dry_predict(item)
        row.update(predicted=pred, raw_output=text, stop_reason="dry_run",
                   latency_sec=round(time.perf_counter() - t0, 3))
    else:
        r = call_gemini(item["question"]) if PROVIDER == "gemini" else call_model(client, item["question"])
        u = r["usage"]
        row.update(raw_output=r["text"], stop_reason=r["stop"], latency_sec=round(r["latency"], 2),
                   input_tokens=u["input"], cache_read_tokens=u["cache_read"],
                   cache_write_tokens=u["cache_write"], output_tokens=u["output"], error=r["error"],
                   refusals=r.get("refusals", 0))
        if not r["error"]:
            row["predicted"] = parse_prediction(r["text"], r["stop"])
    row["correct"] = (row["error"] == "" and row["predicted"] == row["answer"])
    row["timestamp"] = now()
    return row


# ---------------------------------------------------------------- 메트릭
def is_true(v) -> bool:
    return v is True or str(v) == "True"


def compute_metrics(rows: list) -> dict:
    n = len(rows)
    correct = sum(is_true(r["correct"]) for r in rows)
    per = {}
    for c in CLASSES:
        tp = sum(1 for r in rows if r["answer"] == c and r["predicted"] == c)
        pred_n = sum(1 for r in rows if r["predicted"] == c)
        gold_n = sum(1 for r in rows if r["answer"] == c)
        p = tp / pred_n if pred_n else 0.0
        rc = tp / gold_n if gold_n else 0.0
        f1 = 2 * p * rc / (p + rc) if (p + rc) else 0.0
        per[c] = dict(precision=p, recall=rc, f1=f1, support=gold_n)
    diff = {}
    for d in ("easy", "medium", "hard"):
        sub = [r for r in rows if r["difficulty"] == d]
        diff[d] = (sum(is_true(r["correct"]) for r in sub) / len(sub)) if sub else None
    conf = {g: Counter() for g in CLASSES}
    for r in rows:
        col = "오류" if r["error"] else (r["predicted"] if r["predicted"] in CLASSES + [INVALID] else INVALID)
        conf.setdefault(r["answer"], Counter())[col] += 1
    tags = defaultdict(lambda: [0, 0])
    for r in rows:
        for t in filter(None, r["tags"].split("|")):
            tags[t][0] += 1
            tags[t][1] += is_true(r["correct"])
    lat = [float(r["latency_sec"]) for r in rows if not r["error"] and r["latency_sec"] not in ("", None)]
    s = lambda k: sum(int(float(r[k] or 0)) for r in rows)
    # 속도: 오류 행 포함 전체 latency_sec / 비용: 토큰 합 x 단가 (dry-run 은 토큰이 0이라 자연히 0)
    lat_all = [float(r["latency_sec"]) for r in rows if r["latency_sec"] not in ("", None)]
    lats = latency_summary(lat_all)
    cost = cost_summary(PRICE_MODEL, rows, correct)
    return dict(
        lat=lats, cost=cost,
        n=n, correct=correct, accuracy=correct / n if n else 0.0,
        macro_f1=sum(p["f1"] for p in per.values()) / len(CLASSES), per=per, diff=diff, conf=conf, tags=tags,
        errors=sum(1 for r in rows if r["error"]), avg_latency=sum(lat) / len(lat) if lat else 0.0,
        tok_in=s("input_tokens"), tok_cr=s("cache_read_tokens"), tok_cw=s("cache_write_tokens"),
        tok_out=s("output_tokens"),
    )


def conf_norm(m: dict, g: str, c: str) -> float:
    tot = sum(m["conf"][g].values())
    return m["conf"][g][c] / tot if tot else 0.0


def top_confusions(m: dict, k: int):
    pairs = [(g, c, n) for g in CLASSES for c, n in m["conf"][g].items() if c != g and n > 0]
    return sorted(pairs, key=lambda x: (-x[2], x[0], x[1]))[:k]


def fmt(x, nd=4):
    return "" if x is None else round(x, nd)


class Reporter:
    def __init__(self, out_dir: Path, run_id: str, model: str, note: str, n_total: int):
        self.out_dir, self.run_id, self.model, self.note, self.n_total = out_dir, run_id, model, note, n_total
        self.items_path = out_dir / f"{run_id}_items.csv"
        self.summary_path = out_dir / "cls_summary.csv"
        self.conf_path = out_dir / f"{run_id}_confusion.csv"
        self.conf_norm_path = out_dir / f"{run_id}_confusion_norm.csv"
        self.conf_html_path = out_dir / f"{run_id}_confusion.html"
        self.tag_path = out_dir / f"{run_id}_by_tag.csv"
        prev = next((r for r in read_csv(self.summary_path) if r["run_id"] == run_id), None)
        self.started_at = prev["started_at"] if prev else now()

    def write_confusion_html(self, m: dict) -> None:
        pairs = top_confusions(m, 3)
        head = "".join(f"<th>{c}</th>" for c in CONF_COLS)
        body = []
        for g in CLASSES:
            tot = sum(m["conf"][g].values())
            cells = []
            for c in CONF_COLS:
                n = m["conf"][g][c]
                ratio = conf_norm(m, g, c)
                diag = (g == c)
                # 대각선은 파랑, 비대각선은 빨강. 비율에 비례해 진하게.
                rgb = "37,99,235" if diag else "220,38,38"
                alpha = 0.08 + 0.72 * ratio if n else 0
                fg = "#fff" if alpha > 0.5 else "#111"
                cells.append(f'<td class="{"ok" if diag else "ng"}" style="background:rgba({rgb},{alpha:.2f});color:{fg}">'
                             f'<b>{n}</b><br><small>{ratio:.0%}</small></td>')
            body.append(f"<tr><th>{g} <small>(n={tot})</small></th>{''.join(cells)}</tr>")
        if pairs:
            li = "".join(f"<li>{g} → {c}: {n}건</li>" for g, c, n in pairs)
        else:
            li = "<li>오답 없음</li>"
        html = f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8"><title>혼동 행렬 {self.run_id}</title>
<style>
body{{font-family:'Malgun Gothic',sans-serif;margin:24px}}
table{{border-collapse:collapse}} th,td{{border:1px solid #bbb;padding:8px 14px;text-align:center;min-width:64px}}
th{{background:#f3f4f6}} small{{font-weight:normal;opacity:.8}}
.legend span{{display:inline-block;padding:2px 10px;margin-right:8px;border:1px solid #bbb}}
</style></head><body>
<h2>혼동 행렬 (분류)</h2>
<p>run_id: {self.run_id} / 모델: {self.model} / 완료 {m["n"]}/{self.n_total} / 정확도 {m["accuracy"]:.1%} / macro F1 {m["macro_f1"]:.4f}</p>
<p class="legend"><span style="background:rgba(37,99,235,.5)">대각선(정답)</span><span style="background:rgba(220,38,38,.5)">비대각선(오답)</span> 칸: 개수, 아래는 행(정답) 기준 비율</p>
<table><tr><th>정답＼예측</th>{head}</tr>
{''.join(body)}
</table>
<h3>가장 많이 틀린 정답 → 예측 상위 3개</h3>
<ol>{li}</ol>
</body></html>"""
        tmp = self.conf_html_path.with_name(self.conf_html_path.name + ".tmp")
        tmp.write_text(html, encoding="utf-8")
        for _ in range(5):
            try:
                os.replace(tmp, self.conf_html_path)
                return
            except PermissionError:
                time.sleep(0.3)
        print(f"[경고] {self.conf_html_path.name} 갱신 실패", file=sys.stderr)

    def refresh(self, status: str) -> dict:
        """items CSV 전체를 다시 읽어 요약/혼동행렬/태그별 CSV를 갱신한다."""
        rows = list(load_items(self.items_path).values())
        m = compute_metrics(rows)
        row = {
            "run_id": self.run_id, "started_at": self.started_at, "updated_at": now(), "status": status,
            "model": self.model, "note": self.note, "n_total": self.n_total, "n_done": m["n"],
            "accuracy": fmt(m["accuracy"]), "macro_f1": fmt(m["macro_f1"]),
            "acc_easy": fmt(m["diff"]["easy"]), "acc_medium": fmt(m["diff"]["medium"]),
            "acc_hard": fmt(m["diff"]["hard"]), "error_count": m["errors"],
            "avg_latency_sec": fmt(m["avg_latency"], 2), "total_input_tokens": m["tok_in"],
            "total_cache_read_tokens": m["tok_cr"], "total_cache_write_tokens": m["tok_cw"],
            "total_output_tokens": m["tok_out"],
            "lat_mean": fmt(m["lat"]["mean"], 3), "lat_p50": fmt(m["lat"]["p50"], 3),
            "lat_p95": fmt(m["lat"]["p95"], 3), "lat_max": fmt(m["lat"]["max"], 3),
            "total_cost_usd": fmt(m["cost"]["total_cost_usd"], 6), "avg_cost_usd": fmt(m["cost"]["avg_cost_usd"], 6),
            "cost_per_1k_usd": fmt(m["cost"]["cost_per_1k_usd"], 4),
            "cost_per_correct_usd": fmt(m["cost"]["cost_per_correct_usd"], 6),
        }
        for c in CLASSES:
            row[F1_KEY[c]] = fmt(m["per"][c]["f1"])
            row[f"precision_{SHORT[c]}"] = fmt(m["per"][c]["precision"])
            row[f"recall_{SHORT[c]}"] = fmt(m["per"][c]["recall"])
        # upsert: 기존 위치 유지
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
        # 구버전 헤더(칼럼이 적은 파일)면 SUMMARY_COLS 로 재작성하며 없는 칼럼은 빈 문자열로 채운다.
        if existing and set(SUMMARY_COLS) - set(existing[0].keys()):
            print(f"[안내] {self.summary_path.name} 헤더를 새 칼럼 목록으로 마이그레이션합니다.", file=sys.stderr)
        for r in merged:
            for c in SUMMARY_COLS:
                if r.get(c) is None:
                    r[c] = ""
        atomic_write_csv(self.summary_path, SUMMARY_COLS, merged)
        atomic_write_csv(self.conf_path, ["정답\\예측"] + CONF_COLS,
                         [{"정답\\예측": g, **{c: m["conf"][g][c] for c in CONF_COLS}} for g in CLASSES])
        atomic_write_csv(self.conf_norm_path, ["정답\\예측"] + CONF_COLS,
                         [{"정답\\예측": g, **{c: fmt(conf_norm(m, g, c)) for c in CONF_COLS}} for g in CLASSES])
        self.write_confusion_html(m)
        atomic_write_csv(self.tag_path, ["tag", "n", "correct", "accuracy"],
                         [{"tag": t, "n": n, "correct": c, "accuracy": fmt(c / n)}
                          for t, (n, c) in sorted(m["tags"].items(), key=lambda kv: (-kv[1][0], kv[0]))])
        return m


# ---------------------------------------------------------------- 콘솔 요약
def print_report(m: dict, rows: list, rep: Reporter, status: str) -> None:
    print("\n" + "=" * 60)
    print(f"평가 요약 ({status})  run_id={rep.run_id}  모델={rep.model}")
    print("=" * 60)
    print(f"완료 문항: {m['n']}/{rep.n_total}   오류: {m['errors']}")
    print(f"전체 정확도: {m['accuracy']:.1%} ({m['correct']}/{m['n']})   macro F1: {m['macro_f1']:.4f}")
    print(f"평균 지연: {m['avg_latency']:.2f}s   토큰 입력/캐시읽기/캐시쓰기/출력: "
          f"{m['tok_in']}/{m['tok_cr']}/{m['tok_cw']}/{m['tok_out']}")
    L, C = m["lat"], m["cost"]
    print(f"[속도] 평균 {L['mean']:.2f}s / p50 {L['p50']:.2f}s / p95 {L['p95']:.2f}s / 최대 {L['max']:.2f}s")
    print(f"[비용] 총 ${C['total_cost_usd']:.4f}, 요청당 ${C['avg_cost_usd']:.6f}, "
          f"1,000건당 ${C['cost_per_1k_usd']:.4f}, 정답당 ${C['cost_per_correct_usd']:.6f}"
          f"  (토큰x단가 추정, 모델 {PRICE_MODEL}{', dry-run은 0' if rep.model == 'dry-run' else ''})")
    print("\n[클래스별 F1]  (보조: 정밀도 / 재현율, 정답 문항수)")
    for c in CLASSES:
        p = m["per"][c]
        print(f"  {c:<5} F1 {p['f1']:.3f}   (P {p['precision']:.3f} / R {p['recall']:.3f}, n={p['support']})")
    print("\n[난이도별 정확도]")
    for d, v in m["diff"].items():
        print(f"  {d:<7} {'-' if v is None else format(v, '.1%')}")
    print("\n[혼동 행렬] 행=정답, 열=예측")
    print("  " + f"{'':<6}" + "".join(f"{c:>8}" for c in CONF_COLS))
    for g in CLASSES:
        print("  " + f"{g:<6}" + "".join(f"{m['conf'][g][c]:>8}" for c in CONF_COLS))
    wrong = sorted((r for r in rows if not is_true(r["correct"])), key=lambda r: r["id"])
    print(f"\n[틀린 문항] {len(wrong)}개")
    for r in wrong:
        pred = r["predicted"] or ("오류" if r["error"] else "")
        print(f"  {r['id']}  {r['answer']} -> {pred}  {r['question'][:40]}")
    top = top_confusions(m, 3)
    if top:
        print("\n[가장 많이 틀린 정답->예측 상위 3]  " + ", ".join(f"{g}->{c} {n}건" for g, c, n in top))
    print("\n[결과 파일]")
    for p in (rep.items_path, rep.summary_path, rep.conf_path, rep.conf_norm_path, rep.conf_html_path, rep.tag_path):
        print(f"  {p}")


# ---------------------------------------------------------------- 메인
def parse_args():
    ap = argparse.ArgumentParser(description="IT 문의 분류(llm_cls_v2) 평가: 결과를 CSV에 계속 갱신하며 저장한다.")
    ap.add_argument("--data", default=str(HERE / "cls_eval.jsonl"), help="평가 데이터 JSONL (기본: eval/cls_eval.jsonl)")
    ap.add_argument("--out-dir", default=str(HERE / "results"), help="결과 저장 폴더 (기본: eval/results)")
    ap.add_argument("--run-id", default=None,
                    help="실행 ID (기본: cls_YYYYMMDD_HHMMSS). 이미 있는 ID를 주면 이어서 실행(완료된 문항은 건너뜀)")
    ap.add_argument("--workers", type=int, default=4, help="병렬 호출 수 (기본 4)")
    ap.add_argument("--limit", type=int, default=None, help="앞에서 N개만 평가")
    ap.add_argument("--ids", default=None, help="쉼표로 구분한 특정 id만 평가 (예: cls-001,cls-002)")
    ap.add_argument("--only-hard", action="store_true", help="difficulty가 hard인 문항만 평가")
    ap.add_argument("--dry-run", action="store_true", help="API 호출 없이 더미 예측으로 파이프라인만 검증 (run-id에 dryrun_ 접두사)")
    ap.add_argument("--module", default="llm_cls_v2", choices=["llm_cls", "llm_cls_v2", "llm_cls_v3"],
                    help="평가할 분류기 모듈 (llm_cls=베이스라인 v1, llm_cls_v2=고도화 v2, llm_cls_v3=빈 값 완화 v3, 기본 llm_cls_v2)")
    ap.add_argument("--refusal-retries", type=int, default=0,
                    help="모델 거절(refusal) 시 같은 요청을 다시 보낼 횟수 (기본 0=재시도 안 함)")
    ap.add_argument("--note", default="", help="요약 CSV에 남길 실험 메모 (예: 'baseline v2 prompt')")
    ap.add_argument("--provider", default="claude", choices=["claude", "gemini"],
                    help="호출할 API (기본 claude). gemini는 모델 비교 실험용: --module의 SYSTEM_PROMPT를 그대로 쓰고 모델만 바꾼다")
    ap.add_argument("--gemini-model", default="gemini-3.1-flash-lite", help="--provider gemini일 때 모델 ID")
    ap.add_argument("--fail-after", type=int, default=None, help=argparse.SUPPRESS)  # 검증용 숨은 옵션
    return ap.parse_args()


def main() -> int:
    global MODULE, MODEL, SYSTEM_PROMPT, REFUSAL_RETRIES, PROVIDER, PRICE_MODEL, GEMINI_KEY
    args = parse_args()
    MODULE = args.module
    REFUSAL_RETRIES = max(0, args.refusal_retries)
    mod = importlib.import_module(MODULE)
    MODEL, SYSTEM_PROMPT = mod.MODEL, mod.SYSTEM_PROMPT
    PROVIDER = args.provider
    if PROVIDER == "gemini":
        MODEL = PRICE_MODEL = args.gemini_model
    args.note = f"[{MODULE}{f' refusal-retries={REFUSAL_RETRIES}' if REFUSAL_RETRIES else ''}] {args.note}".strip()
    data_path = Path(args.data)
    items = [json.loads(l) for l in data_path.read_text(encoding="utf-8").splitlines() if l.strip()]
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
    run_id = args.run_id or (f"dryrun_{ts}" if args.dry_run else f"cls_{ts}")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    client = None
    if not args.dry_run and PROVIDER == "gemini":
        GEMINI_KEY = os.environ.get("GEMINI_API_KEY")
        if not GEMINI_KEY:
            print("[오류] .env에 GEMINI_API_KEY가 없습니다.", file=sys.stderr)
            return 2
    elif not args.dry_run:
        client = None  # 헤드리스 모드(claude -p): API 키 없이 로그인된 Claude Code로 호출

    model = "dry-run" if args.dry_run else MODEL
    writer = ItemWriter(out_dir / f"{run_id}_items.csv")
    rep = Reporter(out_dir, run_id, model, args.note, len(items))
    # 이미 성공적으로 끝난 id는 건너뛴다(오류로 끝난 문항은 다시 시도하며, 집계에는 마지막 행이 쓰인다)
    prior = load_items(rep.items_path)
    done_ids = {i for i, r in prior.items() if not r["error"]}
    todo = [i for i in items if i["id"] not in done_ids]
    print(f"run_id={run_id}  대상 {len(items)}개 중 이미 완료 {len(items) - len(todo)}개, 실행 {len(todo)}개"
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
            pred = row["predicted"] or (f"오류({row['error'][:40]})" if row["error"] else "")
            print(f"[{base + n_run}/{len(items)}] {row['id']} 정답={row['answer']} 예측={pred} {mark} {row['latency_sec']}s",
                  flush=True)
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
        if status == "running":  # 예기치 않은 예외로 빠져나온 경우
            status = "interrupted"
        m = rep.refresh(status)
    rows = list(load_items(rep.items_path).values())
    print_report(m, rows, rep, status)
    return 0 if status == "finished" else 130


if __name__ == "__main__":
    sys.exit(main())
