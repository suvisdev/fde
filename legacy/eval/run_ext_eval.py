"""IT 문의 정보 추출(llm_extract_v2 / llm_extract) 평가 스크립트.

평가 데이터(eval/ext_eval.jsonl)를 읽어 대상 모듈의 SYSTEM_PROMPT/MODEL 그대로 Claude를 호출하고,
응답에서 자산번호·OS·증상을 파싱해 채점한다. 문항이 끝날 때마다 결과 CSV에 즉시 append 하고,
요약/태그별/오답 CSV를 계속 갱신한다. 구조(append+fsync, resume, 요약 upsert, 원자적 교체, 거절 재시도,
dry-run, 숨은 --fail-after)는 run_cls_eval.py 와 같다.

실행 예 (프로젝트 루트에서):
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_ext_eval.py --note "v2 baseline"
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_ext_eval.py --module llm_extract --note "v1 baseline"
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_ext_eval.py --judge                     # 증상 LLM 판정 포함
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_ext_eval.py --run-id ext_20260101_120000  # 이어서 실행
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_ext_eval.py --dry-run                   # API 호출 없이 검증
    .\\venv\\Scripts\\python.exe -X utf8 eval\\run_ext_eval.py --selftest                  # 파서 단위 테스트

채점 규칙 (문항 단위)
- asset_ok   : 정답 null → 예측도 null 이면 정답. 값이 있으면 대문자·영숫자만 남겨(NB-20231 = nb 20231) 완전 일치.
- os_ok      : 정답 null → 예측도 null 이면 정답. 값이 있으면 os_norm()으로 정규화한 뒤 한쪽이 다른 쪽을 포함하면 일치.
- asset_halluc: 정답 null 인데 값을 냄, 또는 정답과 다른 값을 냄.   os_halluc: 정답 null 인데 OS를 냄.
- kw_cov     : 증상 구절(없으면 추출 결과 전체)에 symptom_keywords 가 들어 있는 비율. 'a|b' 는 대안. 공백·대소문자 무시.
- symptom_ok : kw_cov == 1.0     correct: asset_ok and os_ok and symptom_ok (공용 비교 도구가 읽는 칼럼)
- 오류(API 실패)나 파싱 실패(parse_ok=False) 문항은 모든 필드 오답.
요약 비율의 분모: *_acc, *_halluc_rate, symptom_kw_acc, strict_acc 는 전체 완료 문항(오류 포함),
*_present 는 정답 값이 있는 문항, *_absent 는 정답이 null 인 문항.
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
from dotenv import load_dotenv  # noqa: E402

sys.path.insert(0, str(HERE))
from common_metrics import cost_summary, cost_usd, latency_summary  # noqa: E402

load_dotenv(ROOT / ".env")

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

PRICE_MODEL = "claude-haiku-5-5"  # common_metrics.PRICES 의 키. 비용 계산에 쓴다.
JUDGE_MODEL = "claude-haiku-5-5"  # CLAUDE.md: 개발 중에는 Haiku 5.5만 사용

# 평가 대상 모듈(--module)의 MODEL/SYSTEM_PROMPT. main()에서 채운다.
MODULE = "llm_extract_v2"
MODEL = None
SYSTEM_PROMPT = None
MAX_TOKENS = {"llm_extract": 2000, "llm_extract_v2": 4000}  # 각 모듈의 호출 코드와 같은 값
MARKER = "## 추출 결과"
EMPTY_LABEL = "빈 값"
MAX_RETRIES = 2
REFUSAL_RETRIES = 0  # --refusal-retries: refusal(모델 거절) 응답을 다시 시도할 횟수. 0이면 재시도 없이 오류로 기록

ITEM_COLS = [
    "run_id", "timestamp", "id", "difficulty", "tags", "question", "category",
    "gold_asset_id", "gold_os", "pred_asset_id", "pred_os", "pred_symptom",
    "asset_ok", "os_ok", "asset_halluc", "os_halluc", "kw_cov", "symptom_ok", "judge_score",
    "correct", "parse_ok", "error", "latency_sec", "input_tokens", "cache_read_tokens",
    "cache_write_tokens", "output_tokens", "stop_reason", "refusals",
    "judge_input_tokens", "judge_output_tokens", "judge_cost_usd", "raw_output",
]
SUMMARY_COLS = [
    "run_id", "started_at", "updated_at", "status", "model", "module", "note", "n_total", "n_done",
    "error_count", "strict_acc", "asset_acc", "asset_acc_present", "asset_acc_absent",
    "os_acc", "os_acc_present", "os_acc_absent", "asset_halluc_rate", "os_halluc_rate",
    "symptom_kw_acc", "judge_avg", "lat_mean", "lat_p50", "lat_p95", "lat_max",
    "total_input_tokens", "total_cache_read_tokens", "total_cache_write_tokens", "total_output_tokens",
    "total_cost_usd", "avg_cost_usd", "cost_per_1k_usd", "cost_per_correct_usd", "judge_cost_usd",
]
TAG_COLS = ["tag", "n", "strict_acc", "asset_acc", "os_acc"]
ERR_COLS = ["id", "question", "gold_asset_id", "gold_os", "pred_asset_id", "pred_os",
            "wrong_fields", "gold_symptom", "pred_symptom", "kw_cov", "error"]


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- 파서
ASSET_MARK = re.compile(r"자산\s*(?:번호|ID|코드)|asset[\s_-]*(?:id|번호)?", re.I)
OS_MARK = re.compile(r"운영\s*체제|(?<![A-Za-z])OS(?![A-Za-z])", re.I)
SYM_MARK = re.compile(r"증상|요청\s*(?:내용|사항)|symptom", re.I)
# 자산번호: 영문 2~4자 + 구분자 + 숫자가 하나 이상 들어간 영숫자 묶음(PR-3F-02 같은 다단 허용).
# 데이터의 자산번호는 모두 2자지만, 모델이 티켓번호(INC-20231)를 자산번호로 냈을 때 파싱 실패가 아니라 오답(환각)으로 잡기 위해 4자까지 받는다.
# 앞에 영숫자가 붙어 있으면 제외(INC 의 NC-..., Wi-Fi 같은 단어 오인 방지). 숫자 필수라 Wi-Fi, USB-C 는 걸리지 않는다.
ASSET_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2,4}-(?=[A-Za-z0-9]*\d)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
# 자산번호 구절 안에서만 허용하는 공백 변형(TB 3307). 숫자로 시작해야 한다.
ASSET_RE_LOOSE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2,4}(?:-|\s)(?=\d)[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*")
OS_RE = re.compile(
    r"Windows\s*Server\s*\d{4}(?:\s*R2)?|윈도우\s*서버\s*\d{4}"
    r"|Windows\s*\d+(?:\s*(?:Pro|Home|Enterprise|Education))?(?:\s*\d{2}H\d)?"
    r"|윈도우\s*\d+(?:\s*(?:Pro|Home|Enterprise|프로|홈))?(?:\s*\d{2}H\d)?|Windows|윈도우|윈도"
    r"|macOS(?:\s*(?:Sequoia|Sonoma|Ventura|Monterey|Big\s*Sur|Catalina|Tahoe))?(?:\s*\d+(?:\.\d+)*)?"
    r"|맥\s*OS(?:\s*[가-힣A-Za-z]+)?|Mac\s*OS(?:\s*X)?"
    r"|Ubuntu(?:\s*\d+\.\d+(?:\s*LTS)?)?|우분투(?:\s*\d+\.\d+)?|CentOS(?:\s*\d+)?|센트OS(?:\s*\d+)?"
    r"|Rocky\s*Linux(?:\s*\d+)?|RHEL\s*\d*|Red\s*Hat(?:\s*Enterprise\s*Linux)?(?:\s*\d+)?|Debian(?:\s*\d+)?|Linux|리눅스"
    r"|Android(?:\s*\d+)?|안드로이드(?:\s*\d+)?|iPadOS(?:\s*\d+)?|iOS(?:\s*\d+(?:\.\d+)*)?|Chrome\s*OS|크롬\s*OS",
    re.I,
)
# "값이 없다"는 표현. 값 후보보다 앞에 나오면 null 로 본다("운영체제는 문의에 없음 (맥북이라 macOS일 수도…)" → null).
NEG_RE = re.compile(
    r"없음|없습니다|없어|없고|없으며|없다|없는|없이|명시되지|명시돼\s*있지|명시되어\s*있지|명시가\s*없|언급되지|언급이\s*없|언급하지"
    r"|나와\s*있지|나타나\s*있지|알\s*수\s*없|확인되지|확인할\s*수\s*없|제공되지|기재되지|포함되지|적혀\s*있지|모름|모르|모른|몰라|몰랐|미상|불명|않았|않습니다|않음"
    r"|해당\s*없|단서\s*없|\bN/?A\b|\bnone\b|\bnull\b|not\s+(?:mentioned|provided|specified)|unknown",
    re.I,
)
# 구절 끝: 문장 끝(소수점 22.04 는 제외), 줄바꿈
END_RE = re.compile(r"[.。!?](?=\s|$)|\n")
OS_SENTENCE = re.compile(r"^\s*(?:정보)?\s*(?:는|은|도|:|：)?\s*[:：]?\s*[\"'*`]*\s*(.+?)[\"'*`]*\s*(?:입니다|이고|이며|이에요|예요|이다|으로|로\s|,|\(|$)")


def extraction_section(text: str) -> str:
    """v2: 마지막 '## 추출 결과' 뒤. 마커가 없거나 v1 이면 전체."""
    if MODULE == "llm_extract_v2" and MARKER in text:
        return text.rsplit(MARKER, 1)[1]
    return text


def _clause(text: str, start: int, stop_marks) -> str:
    """start 부터 문장 끝/줄바꿈/다른 항목 마커 직전까지."""
    rest = text[start:]
    cut = len(rest)
    m = END_RE.search(rest)
    if m:
        cut = m.start()
    for mark in stop_marks:
        mm = mark.search(rest[:cut])
        if mm and mm.start() > 0:
            cut = mm.start()
    return rest[:cut]


def _decide(clause: str, value_re):
    """구절에서 (결정 여부, 값). 부정 표현이 값보다 먼저 나오면 null."""
    neg = NEG_RE.search(clause)
    val = value_re.search(clause)
    if val and (not neg or val.start() < neg.start()):
        return True, val.group(0)
    if neg:
        return True, None
    return False, None


def parse_asset(sec: str):
    """반환 (parsed, asset_id 또는 None)."""
    for m in ASSET_MARK.finditer(sec):
        cl = _clause(sec, m.end(), (OS_MARK, SYM_MARK))
        ok, val = _decide(cl, ASSET_RE_LOOSE)
        if not ok:  # "자산 ID와 OS 정보가 없습니다"처럼 두 항목을 한 문장으로 말한 경우: 문장 끝까지 본다
            ok, val = _decide(_clause(sec, m.end(), ()), ASSET_RE_LOOSE)
        if ok:
            return True, (re.sub(r"\s+", "-", val.strip()).upper() if val else None)
    m = ASSET_RE.search(sec)  # 마커 없이 패턴만 있는 응답
    if m:
        return True, m.group(0).upper()
    return False, None


def parse_os(sec: str):
    """반환 (parsed, os 또는 None)."""
    for m in OS_MARK.finditer(sec):
        cl = _clause(sec, m.end(), (ASSET_MARK, SYM_MARK))
        ok, val = _decide(cl, OS_RE)
        if not ok:  # "OS와 자산번호는 문의에 없습니다" 같은 경우: 문장 끝까지 본다
            ok, val = _decide(_clause(sec, m.end(), ()), OS_RE)
        if ok:
            return True, (re.sub(r"\s+", " ", val).strip() if val else None)
        s = OS_SENTENCE.match(cl)  # 후보 목록에 없는 OS 이름("운영체제는 FreeBSD 13입니다")
        if s and re.search(r"[A-Za-z0-9가-힣]{2,}", s.group(1)) and not SYM_MARK.search(s.group(1)):
            return True, s.group(1).strip()
    m = OS_RE.search(sec)  # 마커 없이 OS 이름만 있는 응답
    if m:
        return True, re.sub(r"\s+", " ", m.group(0)).strip()
    return False, None


def parse_symptom(sec: str) -> str:
    m = SYM_MARK.search(sec)
    if not m:
        return ""
    rest = sec[m.end():]
    para = re.split(r"\n\s*\n|\n(?=#)", rest, maxsplit=1)[0]
    return para.strip(" \t\r\n:：*-은는")


def parse_response(text: str, stop_reason: str = "") -> dict:
    """응답 텍스트 → dict(parse_ok, asset_id, os, symptom, section)."""
    sec = extraction_section(text)
    a_ok, asset = parse_asset(sec)
    o_ok, os_ = parse_os(sec)
    ok = a_ok and o_ok and stop_reason != "max_tokens"
    return dict(parse_ok=ok, asset_id=asset, os=os_, symptom=parse_symptom(sec), section=sec.strip())


# ---------------------------------------------------------------- 채점
def canon_asset(s) -> str:
    return re.sub(r"[^A-Z0-9]", "", (s or "").upper())


OS_ALIASES = [("윈도우", "windows"), ("윈도", "windows"), ("우분투", "ubuntu"), ("맥os", "macos"), ("macosx", "macos"),
              ("안드로이드", "android"), ("센트os", "centos"), ("리눅스", "linux"), ("크롬os", "chromeos"),
              ("서버", "server")]


def os_norm(s) -> str:
    """공백 제거 + 소문자 + 한글 표기를 영문으로(윈도우 11 = Windows 11)."""
    x = re.sub(r"\s+", "", (s or "")).lower()
    for k, v in OS_ALIASES:
        x = x.replace(k, v)
    return x


def os_match(gold, pred) -> bool:
    """OS 일치 규칙: 정규화 후 한쪽이 다른 쪽을 포함하면 일치.
    예) 정답 'Windows 11' / 예측 'Windows 11 23H2' → 일치, 정답 '윈도우 11' / 예측 'Windows 11' → 일치.
    한계: 예측이 버전 없이 'Windows' 만 내도 정답 'Windows 10' 과 일치로 본다(포함 관계이므로). 'Windows 1' 같은 잘린 값은 실제로 나오지 않는다고 가정."""
    g, p = os_norm(gold), os_norm(pred)
    return bool(g) and bool(p) and (g in p or p in g)


def kw_coverage(text: str, keywords) -> float:
    if not keywords:
        return 1.0
    t = re.sub(r"\s+", "", text or "").lower()
    hit = sum(any(re.sub(r"\s+", "", alt).lower() in t for alt in k.split("|")) for k in keywords)
    return hit / len(keywords)


def score(item: dict, parsed: dict, error: str) -> dict:
    gold_a, gold_o = item["answer"]["asset_id"], item["answer"]["os"]
    if error or not parsed or not parsed["parse_ok"]:
        pa = parsed["asset_id"] if parsed else None
        po = parsed["os"] if parsed else None
        return dict(asset_ok=False, os_ok=False, asset_halluc=False, os_halluc=False,
                    kw_cov=0.0, symptom_ok=False, correct=False, pa=pa, po=po)
    pa, po = parsed["asset_id"], parsed["os"]
    asset_ok = (pa is None) if not gold_a else (canon_asset(pa) == canon_asset(gold_a))
    os_ok = (po is None) if not gold_o else (po is not None and os_match(gold_o, po))
    asset_halluc = pa is not None and (not gold_a or canon_asset(pa) != canon_asset(gold_a))
    os_halluc = (not gold_o) and po is not None
    sym_text = parsed["symptom"] or parsed["section"]
    cov = kw_coverage(sym_text, item.get("symptom_keywords", []))
    sym_ok = cov >= 1.0
    return dict(asset_ok=asset_ok, os_ok=os_ok, asset_halluc=asset_halluc, os_halluc=os_halluc,
                kw_cov=round(cov, 4), symptom_ok=sym_ok, correct=asset_ok and os_ok and sym_ok, pa=pa, po=po)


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
    for _ in range(5):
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


# ---------------------------------------------------------------- 모델 호출
def user_message(item: dict) -> str:
    """각 모듈의 호출 코드와 같은 사용자 메시지. v1(llm_extract.main)은 문의 원문만, v2(extract)는 분류 결과 + 문의."""
    if MODULE == "llm_extract":
        return item["question"]
    label = "" if item["category"] == EMPTY_LABEL else item["category"]
    return f"**선행 분류 결과**: {label or '(빈 값)'}\n**문의**: {item['question']}"


def _create_with_retries(client, *, model, max_tokens, system, content, refusal_retries):
    """반환: dict(text, stop, usage, latency, error, refusals). run_cls_eval.call_model 과 같은 재시도 규칙."""
    usage = Counter()
    latency = 0.0
    last_err = ""
    refusals = 0
    for attempt in range(MAX_RETRIES + refusal_retries + 1):
        if attempt:
            time.sleep(min(2 ** attempt, 8))  # 2s, 4s, 8s
        t0 = time.perf_counter()
        r = headless.call(system, content, effort=None)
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
            if refusals <= refusal_retries:
                continue  # 거절은 비결정적이라 같은 요청을 다시 보낸다
            return dict(text="", stop=stop, usage=usage, latency=latency, error="refusal", refusals=refusals)
        text = r.text
        if not text.strip():
            last_err = "빈 응답"
            continue
        return dict(text=text, stop=stop, usage=usage, latency=latency, error="", refusals=refusals)
    return dict(text="", stop="", usage=usage, latency=latency, error=last_err or "알 수 없는 오류", refusals=refusals)


def call_model(client, item: dict) -> dict:
    return _create_with_retries(client, model=MODEL, max_tokens=MAX_TOKENS[MODULE], system=SYSTEM_PROMPT,
                                content=user_message(item), refusal_retries=REFUSAL_RETRIES)


JUDGE_SYSTEM = """너는 IT 헬프데스크 정보 추출 결과를 채점하는 평가자다.
사용자 문의, 참조 요약, 예측 증상을 보고 예측 증상이 참조 요약과 의미상 같은지 판정한다.
- 2점: 핵심 증상/요청이 같다(표현이 달라도 됨)
- 1점: 일부만 맞거나 중요한 세부가 빠졌거나 없는 내용이 추가됐다
- 0점: 다르거나 비어 있다
반드시 JSON 한 줄로만 답한다: {"score": 0 또는 1 또는 2, "reason": "한 줄 이유"}"""


def call_judge(client, item: dict, pred_symptom: str) -> dict:
    """반환: dict(score 또는 None, reason, in, out, cost)."""
    content = (f"문의: {item['question']}\n참조 요약: {item['answer']['symptom']}\n"
               f"예측 증상: {pred_symptom or '(비어 있음)'}")
    r = _create_with_retries(client, model=JUDGE_MODEL, max_tokens=300, system=JUDGE_SYSTEM,
                             content=content, refusal_retries=0)
    u = r["usage"]
    cost = cost_usd(PRICE_MODEL, u["input"], u["output"], u["cache_read"], u["cache_write"])
    sc, reason = None, r["error"]
    m = re.search(r"\{.*?\}", r["text"], re.S)
    if m:
        try:
            obj = json.loads(m.group(0))
            if int(obj.get("score")) in (0, 1, 2):
                sc, reason = int(obj["score"]), str(obj.get("reason", ""))
        except (ValueError, TypeError):
            pass
    return dict(score=sc, reason=reason, inp=u["input"] + u["cache_read"] + u["cache_write"], out=u["output"], cost=cost)


# ---------------------------------------------------------------- dry-run
def dry_response(item: dict) -> str:
    """정답에서 가끔 일부러 틀린 더미 응답. 실제와 같은 형식이라 파서를 그대로 통과한다."""
    rng = random.Random(zlib.crc32(item["id"].encode()))
    time.sleep(rng.uniform(0.005, 0.03))
    gold = item["answer"]
    a, o, s = gold["asset_id"], gold["os"], gold["symptom"]
    if rng.random() < 0.10:
        a = None if a else "NB-99999"  # 누락 또는 환각
    if rng.random() < 0.10:
        o = "Windows 10" if not o else None
    if rng.random() < 0.10:
        s = "요청 내용 확인이 필요한 문의"  # 키워드 누락
    if rng.random() < 0.03:
        return "[dry-run 더미 응답]\n응답을 만들지 못했습니다."  # 파싱 실패 경로 검증용
    unknown = "OS 모름" in item.get("tags", [])
    if MODULE == "llm_extract":
        a_txt = f"asset_id는 {a}" if a else "asset_id는 문의에 없습니다"
        o_txt = f"os는 {o}" if o else "os 정보는 문의에 없습니다"
        return f"[dry-run 더미 응답]\n이 문의에서 {a_txt}. {o_txt}. 증상은 {s}입니다."
    style = rng.randrange(3)
    a_txt = a or "문의에 없음"
    o_txt = o or ("문의에 없음이며, 사용자가 OS를 모른다고 했습니다" if unknown else "문의에 없음")
    head = ("[dry-run 더미 응답]\n## 1. 분류 확인\n(생략)\n\n## 2. 항목별 단서 탐색\n"
            "- asset_id: (생략)\n- os: (생략)\n- 증상: (생략)\n\n## 3. 검증\n(생략)\n\n" + MARKER + "\n")
    if style == 0:
        body = f"자산번호는 {a_txt}이고, 운영체제는 {o_txt}입니다. 증상은 {s}입니다."
    elif style == 1:
        body = f"자산번호는 {a_txt}입니다. 운영체제{'는' if o else '도'} {o_txt}입니다. 증상은 {s}입니다."
    else:
        body = f"- 자산번호: {a_txt}\n- 운영체제: {o_txt}\n- 증상: {s}"
    return head + body + "\n"


# ---------------------------------------------------------------- 문항 평가
def evaluate_one(client, item: dict, run_id: str, dry: bool, judge: bool) -> dict:
    gold = item["answer"]
    row = {
        "run_id": run_id, "id": item["id"], "difficulty": item.get("difficulty", ""),
        "tags": "|".join(item.get("tags", [])), "question": item["question"], "category": item["category"],
        "gold_asset_id": gold["asset_id"] or "", "gold_os": gold["os"] or "",
        "pred_asset_id": "", "pred_os": "", "pred_symptom": "", "judge_score": "",
        "parse_ok": False, "error": "", "latency_sec": 0.0, "input_tokens": 0, "cache_read_tokens": 0,
        "cache_write_tokens": 0, "output_tokens": 0, "stop_reason": "", "refusals": 0,
        "judge_input_tokens": "", "judge_output_tokens": "", "judge_cost_usd": "", "raw_output": "",
    }
    if dry:
        t0 = time.perf_counter()
        text = dry_response(item)
        row.update(raw_output=text, stop_reason="dry_run", latency_sec=round(time.perf_counter() - t0, 3))
    else:
        r = call_model(client, item)
        u = r["usage"]
        row.update(raw_output=r["text"], stop_reason=r["stop"], latency_sec=round(r["latency"], 2),
                   input_tokens=u["input"], cache_read_tokens=u["cache_read"],
                   cache_write_tokens=u["cache_write"], output_tokens=u["output"], error=r["error"],
                   refusals=r.get("refusals", 0))
    parsed = None if row["error"] else parse_response(row["raw_output"], row["stop_reason"])
    sc = score(item, parsed, row["error"])
    pred_symptom = (parsed["symptom"] or "") if parsed else ""
    row.update(pred_asset_id=sc["pa"] or "", pred_os=sc["po"] or "", pred_symptom=pred_symptom,
               asset_ok=sc["asset_ok"], os_ok=sc["os_ok"], asset_halluc=sc["asset_halluc"],
               os_halluc=sc["os_halluc"], kw_cov=sc["kw_cov"], symptom_ok=sc["symptom_ok"],
               correct=sc["correct"], parse_ok=bool(parsed and parsed["parse_ok"]))
    if judge and not row["error"]:
        target = pred_symptom or (parsed["section"] if parsed else "")
        if dry:  # API 없이 칼럼 형식만 검증
            js = 2 if sc["symptom_ok"] else (1 if sc["kw_cov"] > 0 else 0)
            row.update(judge_score=js, judge_input_tokens=0, judge_output_tokens=0, judge_cost_usd=0.0)
        else:
            j = call_judge(client, item, target)
            row.update(judge_score="" if j["score"] is None else j["score"], judge_input_tokens=j["inp"],
                       judge_output_tokens=j["out"], judge_cost_usd=round(j["cost"], 8))
    row["timestamp"] = now()
    return row


# ---------------------------------------------------------------- 메트릭
def is_true(v) -> bool:
    return v is True or str(v) == "True"


def ratio(rows, key):
    return (sum(is_true(r[key]) for r in rows) / len(rows)) if rows else None


def compute_metrics(rows: list) -> dict:
    n = len(rows)
    correct = sum(is_true(r["correct"]) for r in rows)
    a_pres = [r for r in rows if r["gold_asset_id"]]
    a_abs = [r for r in rows if not r["gold_asset_id"]]
    o_pres = [r for r in rows if r["gold_os"]]
    o_abs = [r for r in rows if not r["gold_os"]]
    js = [float(r["judge_score"]) for r in rows if str(r.get("judge_score", "")).strip() != ""]
    jc = [float(r["judge_cost_usd"]) for r in rows if str(r.get("judge_cost_usd", "")).strip() != ""]
    diff = {d: ratio([r for r in rows if r["difficulty"] == d], "correct") for d in ("easy", "medium", "hard")}
    tags = defaultdict(list)
    for r in rows:
        for t in filter(None, r["tags"].split("|")):
            tags[t].append(r)
    s = lambda k: sum(int(float(r[k] or 0)) for r in rows)
    # 속도: 오류 행 포함 전체 latency_sec / 비용: 과제 호출 토큰 합 x 단가(판정 비용은 judge_cost 로 따로)
    lat_all = [float(r["latency_sec"]) for r in rows if r["latency_sec"] not in ("", None)]
    return dict(
        n=n, correct=correct, strict=correct / n if n else 0.0,
        asset=ratio(rows, "asset_ok"), asset_pres=ratio(a_pres, "asset_ok"), asset_abs=ratio(a_abs, "asset_ok"),
        os=ratio(rows, "os_ok"), os_pres=ratio(o_pres, "os_ok"), os_abs=ratio(o_abs, "os_ok"),
        asset_halluc=ratio(rows, "asset_halluc"), os_halluc=ratio(rows, "os_halluc"),
        sym=ratio(rows, "symptom_ok"), judge_avg=(sum(js) / len(js)) if js else None,
        judge_cost=sum(jc) if jc else None, n_judged=len(js),
        n_pres=(len(a_pres), len(a_abs), len(o_pres), len(o_abs)),
        errors=sum(1 for r in rows if r["error"]), parse_fail=sum(1 for r in rows if not r["error"] and not is_true(r["parse_ok"])),
        diff=diff, tags=tags, lat=latency_summary(lat_all), cost=cost_summary(PRICE_MODEL, rows, correct),
        tok_in=s("input_tokens"), tok_cr=s("cache_read_tokens"), tok_cw=s("cache_write_tokens"), tok_out=s("output_tokens"),
    )


def wrong_fields(r: dict) -> str:
    if r["error"]:
        return "error"
    out = [] if is_true(r["parse_ok"]) else ["parse"]
    out += [f for f, k in (("asset", "asset_ok"), ("os", "os_ok"), ("symptom", "symptom_ok")) if not is_true(r[k])]
    return "|".join(out)


def fmt(x, nd=4):
    return "" if x is None else round(x, nd)


class Reporter:
    def __init__(self, out_dir: Path, run_id: str, model: str, module: str, note: str, n_total: int, gold: dict):
        self.out_dir, self.run_id, self.model, self.module, self.note, self.n_total = out_dir, run_id, model, module, note, n_total
        self.gold = gold  # id -> 평가 데이터 항목 (오답 CSV 의 참조 요약용)
        self.items_path = out_dir / f"{run_id}_items.csv"
        self.summary_path = out_dir / "ext_summary.csv"
        self.tag_path = out_dir / f"{run_id}_by_tag.csv"
        self.err_path = out_dir / f"{run_id}_errors.csv"
        prev = next((r for r in read_csv(self.summary_path) if r["run_id"] == run_id), None)
        self.started_at = prev["started_at"] if prev else now()

    def refresh(self, status: str) -> dict:
        """items CSV 전체를 다시 읽어 요약/태그별/오답 CSV를 갱신한다."""
        rows = list(load_items(self.items_path).values())
        m = compute_metrics(rows)
        row = {
            "run_id": self.run_id, "started_at": self.started_at, "updated_at": now(), "status": status,
            "model": self.model, "module": self.module, "note": self.note, "n_total": self.n_total, "n_done": m["n"],
            "error_count": m["errors"], "strict_acc": fmt(m["strict"]),
            "asset_acc": fmt(m["asset"]), "asset_acc_present": fmt(m["asset_pres"]), "asset_acc_absent": fmt(m["asset_abs"]),
            "os_acc": fmt(m["os"]), "os_acc_present": fmt(m["os_pres"]), "os_acc_absent": fmt(m["os_abs"]),
            "asset_halluc_rate": fmt(m["asset_halluc"]), "os_halluc_rate": fmt(m["os_halluc"]),
            "symptom_kw_acc": fmt(m["sym"]), "judge_avg": fmt(m["judge_avg"]),
            "lat_mean": fmt(m["lat"]["mean"], 3), "lat_p50": fmt(m["lat"]["p50"], 3),
            "lat_p95": fmt(m["lat"]["p95"], 3), "lat_max": fmt(m["lat"]["max"], 3),
            "total_input_tokens": m["tok_in"], "total_cache_read_tokens": m["tok_cr"],
            "total_cache_write_tokens": m["tok_cw"], "total_output_tokens": m["tok_out"],
            "total_cost_usd": fmt(m["cost"]["total_cost_usd"], 6), "avg_cost_usd": fmt(m["cost"]["avg_cost_usd"], 6),
            "cost_per_1k_usd": fmt(m["cost"]["cost_per_1k_usd"], 4),
            "cost_per_correct_usd": fmt(m["cost"]["cost_per_correct_usd"], 6),
            "judge_cost_usd": fmt(m["judge_cost"], 6),
        }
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
        for r in merged:
            for c in SUMMARY_COLS:
                if r.get(c) is None:
                    r[c] = ""
        atomic_write_csv(self.summary_path, SUMMARY_COLS, merged)
        atomic_write_csv(self.tag_path, TAG_COLS, [
            {"tag": t, "n": len(rs), "strict_acc": fmt(ratio(rs, "correct")),
             "asset_acc": fmt(ratio(rs, "asset_ok")), "os_acc": fmt(ratio(rs, "os_ok"))}
            for t, rs in sorted(m["tags"].items(), key=lambda kv: (-len(kv[1]), kv[0]))])
        wrong = sorted((r for r in rows if not is_true(r["correct"])), key=lambda r: r["id"])
        atomic_write_csv(self.err_path, ERR_COLS, [
            {"id": r["id"], "question": r["question"], "gold_asset_id": r["gold_asset_id"], "gold_os": r["gold_os"],
             "pred_asset_id": r["pred_asset_id"], "pred_os": r["pred_os"], "wrong_fields": wrong_fields(r),
             "gold_symptom": self.gold.get(r["id"], {}).get("answer", {}).get("symptom", ""),
             "pred_symptom": r["pred_symptom"], "kw_cov": r["kw_cov"], "error": r["error"]}
            for r in wrong])
        return m


# ---------------------------------------------------------------- 콘솔 요약
def pct(x):
    return "-" if x is None else f"{x:.1%}"


def print_report(m: dict, rows: list, rep: Reporter, status: str) -> None:
    print("\n" + "=" * 60)
    print(f"정보 추출 평가 요약 ({status})  run_id={rep.run_id}  모델={rep.model}  모듈={rep.module}")
    print("=" * 60)
    print(f"완료 문항: {m['n']}/{rep.n_total}   오류: {m['errors']}   파싱 실패: {m['parse_fail']}")
    print(f"전체 strict 정확도(자산번호·OS·증상 모두 맞음): {pct(m['strict'])} ({m['correct']}/{m['n']})")
    ap, aa, op, oa = m["n_pres"]
    print(f"[자산번호] 정확도 {pct(m['asset'])}   값 있는 문항 {pct(m['asset_pres'])} (n={ap})   "
          f"없는 문항(없다고 답함) {pct(m['asset_abs'])} (n={aa})")
    print(f"[OS]       정확도 {pct(m['os'])}   값 있는 문항 {pct(m['os_pres'])} (n={op})   "
          f"없는 문항(없다고 답함) {pct(m['os_abs'])} (n={oa})")
    print(f"[환각률]   자산번호 {pct(m['asset_halluc'])}   OS {pct(m['os_halluc'])}   (분모: 전체 완료 문항)")
    print(f"[증상]     키워드 정확도 {pct(m['sym'])}"
          + (f"   LLM 판정 평균 {m['judge_avg']:.2f}/2 (n={m['n_judged']})" if m["judge_avg"] is not None else ""))
    print("[난이도별 strict] " + "  ".join(f"{d} {pct(v)}" for d, v in m["diff"].items()))
    L, C = m["lat"], m["cost"]
    print(f"[속도] 평균 {L['mean']:.2f}s / p50 {L['p50']:.2f}s / p95 {L['p95']:.2f}s / 최대 {L['max']:.2f}s")
    print(f"[토큰] 입력/캐시읽기/캐시쓰기/출력: {m['tok_in']}/{m['tok_cr']}/{m['tok_cw']}/{m['tok_out']}")
    print(f"[비용] 총 ${C['total_cost_usd']:.4f}, 요청당 ${C['avg_cost_usd']:.6f}, "
          f"1,000건당 ${C['cost_per_1k_usd']:.4f}, 정답당 ${C['cost_per_correct_usd']:.6f}"
          f"  (토큰x단가 추정, 모델 {PRICE_MODEL}{', dry-run은 0' if rep.model == 'dry-run' else ''})")
    if m["judge_cost"] is not None:
        print(f"[판정 비용] ${m['judge_cost']:.4f} (과제 비용과 별도)")
    wrong = sorted((r for r in rows if not is_true(r["correct"])), key=lambda r: r["id"])
    print(f"\n[틀린 문항] {len(wrong)}개  (틀린 필드 / 정답 자산번호,OS -> 예측)")
    for r in wrong:
        print(f"  {r['id']}  [{wrong_fields(r)}]  {r['gold_asset_id'] or '-'},{r['gold_os'] or '-'} -> "
              f"{r['pred_asset_id'] or '-'},{r['pred_os'] or '-'}  {r['question'][:36]}")
    print("\n[결과 파일]")
    for p in (rep.items_path, rep.summary_path, rep.tag_path, rep.err_path):
        print(f"  {p}")


# ---------------------------------------------------------------- 파서 단위 테스트
def selftest() -> int:
    global MODULE
    v2_head = "## 1. 분류 확인\n...\n## 2. 항목별 단서 탐색\n- asset_id: \"NB-11111\"\n- os: \"Windows 7\"\n## 3. 검증\n...\n\n## 추출 결과\n"
    cases = [  # (모듈, 응답, 기대 parse_ok, asset, os, 증상에 포함될 문자열)
        ("llm_extract_v2", v2_head + "자산번호는 DT-10882이고, 운영체제는 Windows 10입니다. 증상은 부팅 후 약 10분이 지나면 화면이 파랗게 변하며 재부팅되는 현상입니다.",
         True, "DT-10882", "Windows 10", "재부팅"),
        ("llm_extract_v2", v2_head + "자산번호는 문의에 없음입니다. 운영체제도 문의에 없음입니다. 증상은 파워포인트에서 슬라이드 번호를 넣는 방법을 알고 싶다는 요청입니다.",
         True, None, None, "슬라이드"),
        ("llm_extract_v2", v2_head + "자산번호는 NB-40127입니다. 운영체제는 문의에 없음이며, 사용자가 OS를 모른다고 했습니다. 증상은 노트북이 자꾸 꺼지는 현상입니다.",
         True, "NB-40127", None, "꺼지"),
        ("llm_extract_v2", v2_head + "자산번호는 SV-0217이고, 운영체제는 Ubuntu 22.04입니다. 증상은 컨테이너가 바로 종료되는 현상입니다.",
         True, "SV-0217", "Ubuntu 22.04", "종료"),
        ("llm_extract_v2", v2_head + "자산번호는 문의에 없음입니다(INC-30412는 티켓 번호입니다). 운영체제는 문의에 없음입니다(맥북이지만 macOS로 추측하지 않음). 증상은 와이파이가 끊기는 현상입니다.",
         True, None, None, "와이파이"),
        ("llm_extract_v2", v2_head + "- 자산번호: PR-3F-07\n- 운영체제: 문의에 없음\n- 증상: 용지 걸림 표시가 계속 뜸",
         True, "PR-3F-07", None, "용지"),
        ("llm_extract_v2", v2_head + "자산번호는 nb-27719(NB-27719)이고, 운영체제는 Windows 11 Pro입니다. 증상은 블루투스 마우스 연결 불가입니다.",
         True, "NB-27719", "Windows 11 Pro", "블루투스"),
        ("llm_extract_v2", v2_head + "자산번호는 TB 3307입니다. 운영체제는 명시되지 않았습니다. 증상은 태블릿 충전이 되지 않는 현상입니다.",
         True, "TB-3307", None, "충전"),
        ("llm_extract_v2", v2_head + "자산번호는 문의에 없음입니다. 운영체제는 윈도우11입니다. 증상은 와이파이는 잡히지만 인터넷이 안 되는 현상입니다.",
         True, None, "윈도우11", "인터넷"),
        ("llm_extract_v2", v2_head + "**자산번호**는 MB-1129, **운영체제**는 macOS Sonoma 14.5입니다. 증상은 외장 모니터 인식 불가입니다.",
         True, "MB-1129", "macOS Sonoma 14.5", "모니터"),
        ("llm_extract_v2", "## 추출 결과\n자산번호는 SV-0395이며 운영체제는 Windows Server 2019입니다. 요청 내용은 원격 데스크톱 접속 권한 신청입니다.",
         True, "SV-0395", "Windows Server 2019", "원격"),
        ("llm_extract_v2", "응답을 만들지 못했습니다.", False, None, None, ""),
        ("llm_extract", "이 문의에서 추출한 정보는 다음과 같습니다.\n- **asset_id**: NB-20231\n- **os**: Windows 11\n- **증상**: 업데이트 이후 Wi-Fi가 계속 끊김",
         True, "NB-20231", "Windows 11", "Wi-Fi"),
        ("llm_extract", "asset_id는 문의에 없습니다. OS도 언급되지 않았습니다. 증상은 회의실 TV 연결이 어제부터 안 되는 것입니다.",
         True, None, None, "TV"),
        ("llm_extract", "자산번호는 언급되지 않았고, 운영체제 정보도 없습니다. 증상: 엑셀이 자꾸 멈춤 (엑셀은 프로그램이며 OS가 아닙니다)",
         True, None, None, "엑셀"),
        ("llm_extract", "노트북 NB-30915가 느리다는 문의입니다. 운영체제는 사용자가 모른다고 했습니다.",
         True, "NB-30915", None, ""),
        # 실제 v1 응답(smoke_ext_v1 ext-005): 두 항목을 한 문장으로 '없다'고 말함
        ("llm_extract", "문의에는 **자산 ID(asset_id)와 OS 정보가 없습니다.** 요청 내용은 Teams 회의 녹화 권한을 열어 달라는 것입니다.",
         True, None, None, "녹화"),
        # 실제 v1 응답(smoke_ext_v1 ext-003): 뒤쪽 안내문에 Windows/macOS 가 나와도 첫 판단(없음)을 따른다
        ("llm_extract", "- **자산 번호(asset_id)**: 문의에 없습니다.\n- **운영체제(OS)**: 문의에 없습니다. 사용자께서 모르신다고 하셨습니다.\n"
         "- **증상**: 프린터 드라이버 설치 방법을 알고 싶어 하십니다.\n\n**먼저 OS 확인 방법**\n- **Windows**: 설정 > 시스템 > 정보 (예: Windows 11)",
         True, None, None, "드라이버"),
        ("llm_extract", "- **자산 ID:** DT-70081\n- **OS:** 문의에 언급되지 않았습니다.\n- **증상:** 회계 프로그램 설치 권한 요청",
         True, "DT-70081", None, "회계"),
    ]
    fails = 0
    for i, (mod, text, ok, asset, os_, sym) in enumerate(cases, 1):
        MODULE = mod
        p = parse_response(text)
        good = p["parse_ok"] == ok and (not ok or (p["asset_id"] == asset and p["os"] == os_ and sym in (p["symptom"] or p["section"])))
        fails += not good
        print(f"[{'OK' if good else 'NG'}] {i:02d} {mod:<15} asset={p['asset_id']} os={p['os']} parse_ok={p['parse_ok']} symptom={p['symptom'][:30]!r}")
        if not good:
            print(f"      기대: parse_ok={ok} asset={asset} os={os_} 증상⊃{sym!r}")
    # 채점 규칙
    item = {"answer": {"asset_id": "NB-20231", "os": "Windows 11", "symptom": ""}, "symptom_keywords": ["Wi-Fi|와이파이", "끊"]}
    base = dict(parse_ok=True, symptom="와이파이가 자꾸 끊김", section="")
    checks = [
        (score(item, {**base, "asset_id": "NB-20231", "os": "Windows 11 23H2"}, "")["correct"], True),
        (score(item, {**base, "asset_id": "nb 20231", "os": "윈도우 11"}, "")["correct"], True),
        (score(item, {**base, "asset_id": "NB-20232", "os": "Windows 11"}, "")["asset_halluc"], True),
        (score(item, {**base, "asset_id": "NB-20231", "os": "Windows 10"}, "")["os_ok"], False),
        (score(item, {**base, "asset_id": "NB-20231", "os": "Windows 11", "symptom": "와이파이 문제"}, "")["kw_cov"], 0.5),
        (score({**item, "answer": {"asset_id": None, "os": None, "symptom": ""}}, {**base, "asset_id": None, "os": "macOS"}, "")["os_halluc"], True),
        (score(item, {**base, "asset_id": "NB-20231", "os": "Windows 11"}, "refusal")["correct"], False),
    ]
    for j, (got, exp) in enumerate(checks, 1):
        good = got == exp
        fails += not good
        print(f"[{'OK' if good else 'NG'}] 채점 {j}: {got} (기대 {exp})")
    print(f"\nselftest: {len(cases) + len(checks) - fails}/{len(cases) + len(checks)} 통과")
    return 0 if fails == 0 else 1


# ---------------------------------------------------------------- 메인
def parse_args():
    ap = argparse.ArgumentParser(description="IT 문의 정보 추출(llm_extract_v2/llm_extract) 평가: 결과를 CSV에 계속 갱신하며 저장한다.")
    ap.add_argument("--data", default=str(HERE / "ext_eval.jsonl"), help="평가 데이터 JSONL (기본: eval/ext_eval.jsonl)")
    ap.add_argument("--out-dir", default=str(HERE / "results"), help="결과 저장 폴더 (기본: eval/results)")
    ap.add_argument("--run-id", default=None,
                    help="실행 ID (기본: ext_YYYYMMDD_HHMMSS). 이미 있는 ID를 주면 이어서 실행(완료된 문항은 건너뜀)")
    ap.add_argument("--workers", type=int, default=4, help="병렬 호출 수 (기본 4)")
    ap.add_argument("--limit", type=int, default=None, help="앞에서 N개만 평가")
    ap.add_argument("--ids", default=None, help="쉼표로 구분한 특정 id만 평가 (예: ext-001,ext-002)")
    ap.add_argument("--only-hard", action="store_true", help="difficulty가 hard인 문항만 평가")
    ap.add_argument("--dry-run", action="store_true", help="API 호출 없이 더미 응답으로 파이프라인만 검증 (run-id에 dryrun_ext_ 접두사)")
    ap.add_argument("--module", default="llm_extract_v2", choices=["llm_extract", "llm_extract_v2"],
                    help="평가할 추출기 모듈 (llm_extract=베이스라인 v1, llm_extract_v2=분류 결과 활용 v2, 기본 llm_extract_v2)")
    ap.add_argument("--refusal-retries", type=int, default=0,
                    help="모델 거절(refusal) 시 같은 요청을 다시 보낼 횟수 (기본 0=재시도 안 함)")
    ap.add_argument("--judge", action="store_true",
                    help=f"증상 요약을 LLM({JUDGE_MODEL})으로 0~2점 판정 (기본 꺼짐, 판정 비용은 judge_* 칼럼에 따로 기록)")
    ap.add_argument("--note", default="", help="요약 CSV에 남길 실험 메모 (예: 'v2 baseline')")
    ap.add_argument("--selftest", action="store_true", help="파서·채점 단위 테스트만 실행하고 종료 (API 호출 없음)")
    ap.add_argument("--fail-after", type=int, default=None, help=argparse.SUPPRESS)  # 검증용 숨은 옵션
    return ap.parse_args()


def main() -> int:
    global MODULE, MODEL, SYSTEM_PROMPT, REFUSAL_RETRIES
    args = parse_args()
    if args.selftest:
        return selftest()
    MODULE = args.module
    REFUSAL_RETRIES = max(0, args.refusal_retries)
    mod = importlib.import_module(MODULE)
    MODEL, SYSTEM_PROMPT = mod.MODEL, mod.SYSTEM_PROMPT
    opts = (f" refusal-retries={REFUSAL_RETRIES}" if REFUSAL_RETRIES else "") + (" judge" if args.judge else "")
    args.note = f"[{MODULE}{opts}] {args.note}".strip()
    data_path = Path(args.data)
    items = [json.loads(l) for l in data_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    gold = {i["id"]: i for i in items}
    if args.ids:
        wanted = [s.strip() for s in args.ids.split(",") if s.strip()]
        missing = set(wanted) - set(gold)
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
    run_id = args.run_id or (f"dryrun_ext_{ts}" if args.dry_run else f"ext_{ts}")
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    client = None
    if not args.dry_run:
        client = None  # 헤드리스 모드(claude -p): API 키 없이 로그인된 Claude Code로 호출

    model = "dry-run" if args.dry_run else MODEL
    writer = ItemWriter(out_dir / f"{run_id}_items.csv")
    rep = Reporter(out_dir, run_id, model, MODULE, args.note, len(items), gold)
    # 이미 성공적으로 끝난 id는 건너뛴다(오류로 끝난 문항은 다시 시도하며, 집계에는 마지막 행이 쓰인다)
    prior = load_items(rep.items_path)
    done_ids = {i for i, r in prior.items() if not r["error"]}
    todo = [i for i in items if i["id"] not in done_ids]
    print(f"run_id={run_id}  모듈={MODULE}  대상 {len(items)}개 중 이미 완료 {len(items) - len(todo)}개, 실행 {len(todo)}개"
          f"{'  [dry-run]' if args.dry_run else ''}{'  [judge]' if args.judge else ''}")

    status = "running"
    rep.refresh(status)
    n_run = 0
    base = len(items) - len(todo)
    ex = ThreadPoolExecutor(max_workers=max(1, args.workers))
    try:
        futs = {ex.submit(evaluate_one, client, it, run_id, args.dry_run, args.judge): it for it in todo}
        for fut in as_completed(futs):
            row = fut.result()
            writer.append(row)
            n_run += 1
            ox = lambda v: "O" if is_true(v) else "X"
            if row["error"]:
                detail = f"오류({row['error'][:40]})"
            else:
                detail = (f"자산 {row['gold_asset_id'] or '-'}->{row['pred_asset_id'] or '-'}{ox(row['asset_ok'])} "
                          f"OS {row['gold_os'] or '-'}->{row['pred_os'] or '-'}{ox(row['os_ok'])} "
                          f"kw {row['kw_cov']:.2f}{'' if row['parse_ok'] else ' 파싱실패'}")
                if row["judge_score"] != "":
                    detail += f" judge={row['judge_score']}"
            print(f"[{base + n_run}/{len(items)}] {row['id']} {detail} => {ox(row['correct'])} {row['latency_sec']}s", flush=True)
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
