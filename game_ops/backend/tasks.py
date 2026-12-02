"""LLM 태스크 3개(분류 → 추출 → 조회+채점)와 이를 잇는 파이프라인. 로스트아크판.

- 입력은 접수 폼(dict): type(신고자가 고른 유형), related_id, target, target_unknown, occurred_at, evidence, detail(상세 내용).
- 태스크마다 함수 하나. 평가 스크립트가 같은 함수를 그대로 불러 쓴다(서비스와 평가가 같은 코드).
- 실험 변수는 인자로 받는다: variant(프롬프트 버전), effort.
- 분류·추출은 Structured Outputs(JSON Schema), 채점은 조회 도구 + strict 제출 도구로 결과를 받는다.
- "신고유형 다름"은 모델이 아니라 코드가 정한다: 분류 결과 대표 유형 ≠ 폼에서 고른 유형.
"""

import json
import re
import sys
import time
from datetime import date
from pathlib import Path

import prompts

FDE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(FDE))
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출

MODEL = headless.MODEL  # CLAUDE.md: 개발 시 Claude 호출은 Haiku 5.5만 사용
MAX_TOOL_ROUNDS = 8
STORE_PY = str(Path(__file__).resolve().parent / "store.py")


class TaskError(Exception):
    pass


def _add(a: dict, b: dict) -> None:
    for k in ("input", "cache_read", "cache_write", "output"):
        a[k] = a.get(k, 0) + b[k]


def _meta(r: "headless.Result", extra: dict | None = None) -> dict:
    return {"latency": r.latency, "usage": r.usage, "cost_usd_est": r.cost_usd, **(extra or {})}


def _check(r: "headless.Result", step: str) -> None:
    """refusal은 재시도하지 않는다 (같은 입력이면 대개 또 거절됨)."""
    if r.error or r.stop_reason != "end_turn":
        raise TaskError(f"{step} 실패: stop_reason={r.stop_reason} {r.error or ''}".strip())


def form_block(form: dict) -> str:
    """접수 폼을 모델 입력용 텍스트로. 비어 있는 칸은 '(비어 있음)'."""
    v = lambda x: x if x not in (None, "", []) else "(비어 있음)"
    return (f"<접수 폼>\n신고자 닉네임: {v(form.get('reporter'))}\n신고자가 고른 유형: {v(form.get('type'))}\n관련 번호: {v(form.get('related_id'))}\n"
            f"대상 닉네임: {'모름(체크)' if form.get('target_unknown') else v(form.get('target'))}\n"
            f"발생 시각: {v(form.get('occurred_at'))}\n증거: {v(', '.join(form.get('evidence') or []))}\n</접수 폼>\n"
            f"<상세 내용>\n{form.get('detail', '')}\n</상세 내용>")


# ====================================================================== 1. 분류
CLS_VARIANTS = {"v1": prompts.CLS_SYSTEM_V1, "v2": prompts.CLS_SYSTEM_V2}


def classify(form: dict, variant: str = "v1", effort: str = "low") -> dict:
    r = headless.call(CLS_VARIANTS[variant], form_block(form), schema=prompts.CLS_SCHEMA, effort=effort)
    _check(r, "분류")
    out = dict(r.structured)
    out["secondary"] = [s for s in dict.fromkeys(out["secondary"]) if s != out["primary"]]
    out["type_mismatch"] = bool(form.get("type")) and form.get("type") != out["primary"]
    return {"result": out, "meta": _meta(r)}


# ====================================================================== 2. 추출
EXT_VARIANTS = {"v1": prompts.EXT_SYSTEM_V1, "v2": prompts.EXT_SYSTEM_V2, "v3": prompts.EXT_SYSTEM_V3}
ID_RE = re.compile(r"^(RD|AU|ML|TR)-?(\d+)$")


def normalize_id(v: str | None) -> str | None:
    if not v:
        return None
    s = v.strip().upper().replace(" ", "").replace("_", "-")
    m = ID_RE.match(s)
    return f"{m.group(1)}-{m.group(2)}" if m else s


def norm_date(v: str | None) -> str | None:
    """YYYY-MM-DD(뒤에 시각이 붙어도 됨)만 받고, 달력에 있는 날짜인지 확인한다. 예: 2026-02-31, 2026-11-16junk → None."""
    m = re.match(r"^(\d{4}-\d{2}-\d{2})(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?$", (v or "").strip())
    if not m:
        return None
    try:
        date.fromisoformat(m.group(1))
    except ValueError:
        return None
    return m.group(1)


def extract(form: dict, primary: str | None, variant: str = "v1", effort: str = "low", report_date: str | None = None) -> dict:
    """report_date: 웹 접수처럼 실제 접수일이 있으면 넘긴다. 없으면 평가셋 기준일(prompts.REPORT_DATE)을 쓴다."""
    user = f"<분류 결과>\n{primary or '알 수 없음'}\n</분류 결과>\n{form_block(form)}"
    system = EXT_VARIANTS[variant]
    if report_date:
        system = system.replace(f"신고 접수일은 {prompts.REPORT_DATE}이다", f"신고 접수일은 {report_date}이다")
    r = headless.call(system, user, schema=prompts.EXT_SCHEMA, effort=effort)
    _check(r, "추출")
    out = dict(r.structured)
    out["related_id"] = normalize_id(out.get("related_id"))
    out["target"] = (out.get("target") or "").strip() or None
    out["occurred_date"] = norm_date(out.get("occurred_date"))
    return {"result": out, "meta": _meta(r)}


# ====================================================================== 3. 조회 + 채점
SCORE_VARIANTS = {"v1": prompts.SCORE_SYSTEM_V1, "v2": prompts.SCORE_SYSTEM_V2, "v3": prompts.SCORE_SYSTEM_V3,
                  "v3c": prompts.SCORE_SYSTEM_V3,  # v3c = v3 + 자기 검증(요약)
                  "v1g": prompts.SCORE_SYSTEM_V1G}  # 빼 보기: v3에서 Rubric 제거


def _tool_loop(r, submit: str, step: str) -> tuple[dict, dict, list]:
    """도구 호출 기록에서 조회 결과(facts)와 제출 결과를 꺼낸다.
    제출은 MCP가 수락한 것(is_error 아님) 중 마지막 것만 쓴다. 호출이 비정상 종료했으면 결과를 쓰지 않는다."""
    calls, facts, out = [], {}, None
    for c in r.tool_calls:
        if c["name"] == submit:
            calls.append({"tool": submit, "accepted": not c.get("is_error")})
            if not c.get("is_error"):
                out = dict(c["input"])
            continue
        try:
            res = json.loads(c["result"]) if c["result"] else {}
        except (json.JSONDecodeError, TypeError):
            res = {"raw": c["result"]}
        calls.append({"tool": c["name"], "input": c["input"], "found": res.get("found") if isinstance(res, dict) else None})
        facts[f"{c['name']}:{json.dumps(c['input'], ensure_ascii=False)}"] = res
    if r.error:
        raise TaskError(f"{step} 실패: 호출 비정상 종료 (stop_reason={r.stop_reason} {r.error})")
    if out is None:
        raise TaskError(f"{step} 실패: 수락된 제출 없음 (stop_reason={r.stop_reason})")
    return out, facts, calls


def score(form: dict, cls: dict, ext: dict, variant: str = "v1", effort: str = "low") -> dict:
    """조회 도구 10개 + submit_review를 MCP로 붙이고, 도구 루프는 Claude Code가 돈다."""
    user = (f"{form_block(form)}\n<분류 결과>\n{json.dumps({k: cls.get(k) for k in ('primary', 'secondary')}, ensure_ascii=False)}\n</분류 결과>\n"
            f"<추출 결과>\n{json.dumps(ext, ensure_ascii=False)}\n</추출 결과>")
    r = headless.call(SCORE_VARIANTS[variant], user, effort=effort, tools=prompts.SCORE_TOOLS,
                      tool_runner=(STORE_PY, "run_tool"), final_tools=["submit_review"], max_turns=MAX_TOOL_ROUNDS + 2)
    out, facts, calls = _tool_loop(r, "submit_review", "채점")
    meta = _meta(r, {"tool_calls": calls})
    if variant.endswith("c"):  # 자기 검증: 요약을 조회 결과와 대조해 바로잡는다 (판정은 그대로)
        vu = (f"{form_block(form)}\n<조회 결과>\n{json.dumps(facts, ensure_ascii=False)}\n</조회 결과>\n"
              f"<판정>\nfact_check={out.get('fact_check')}, priority={out.get('priority')}\n</판정>\n<요약>\n{out.get('fact_summary', '')}\n</요약>")
        v = headless.call(prompts.VERIFY_SYSTEM, vu, schema=prompts.VERIFY_SCHEMA, effort=effort)
        if not v.error and v.structured:
            out["summary_before"] = out.get("fact_summary", "")
            out["fact_summary"] = v.structured["revised_summary"]
            out["unsupported"] = v.structured["unsupported"]
        else:
            out["verify_error"] = v.error or v.stop_reason
        for k in meta["usage"]:
            meta["usage"][k] += v.usage[k]
        meta["latency"] = round(meta["latency"] + v.latency, 3)
        meta["cost_usd_est"] += v.cost_usd
    return {"result": out, "facts": facts, "meta": meta}


# ====================================================================== 한 번 호출 (Chaining 비교 실험용)
SINGLE_VARIANTS = {"s1": prompts.SINGLE_SYSTEM_V1}


def review_all(form: dict, variant: str = "s1", effort: str = "low") -> dict:
    """분류·추출·조회·채점을 한 번의 호출로. 결과 형식은 run_pipeline과 같게 나눠 돌려준다."""
    r = headless.call(SINGLE_VARIANTS[variant], form_block(form), effort=effort, tools=prompts.SINGLE_TOOLS,
                      tool_runner=(STORE_PY, "run_tool"), final_tools=["submit_all"], max_turns=MAX_TOOL_ROUNDS + 2)
    out, facts, calls = _tool_loop(r, "submit_all", "한 번 호출")
    # 3단계 버전과 같은 코드 후처리
    cls = {"primary": out["primary"], "secondary": [x for x in dict.fromkeys(out.get("secondary") or []) if x != out["primary"]]}
    cls["type_mismatch"] = bool(form.get("type")) and form.get("type") != cls["primary"]
    ext = {"related_id": normalize_id(out.get("related_id")), "target": (out.get("target") or "").strip() or None,
           "target_unknown": bool(out.get("target_unknown")), "occurred_date": norm_date(out.get("occurred_date"))}
    sc = {k: out.get(k) for k in ("fact_check", "priority", "fact_summary")}
    return {"classification": cls, "extraction": ext, "scoring": sc, "facts": facts, "meta": _meta(r, {"tool_calls": calls})}


# ====================================================================== 파이프라인 (Prompt Chaining)
def run_pipeline(form: dict, cls_variant="v2", ext_variant="v3", score_variant="v3c", score_effort="low",
                 report_date: str | None = None) -> dict:
    """기본값 = 최종 조합 (2026-11-25): 분류 v2(Constraints) · 추출 v3(Few-shot) · 채점 v3c(Rubric+Grounding+자기 검증)."""
    steps = {"classify": classify(form, cls_variant)}
    steps["extract"] = extract(form, steps["classify"]["result"]["primary"], ext_variant, report_date=report_date)
    steps["score"] = score(form, steps["classify"]["result"], steps["extract"]["result"], score_variant, score_effort)
    total = {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
    for st in steps.values():
        _add(total, st["meta"]["usage"])
    return {"classification": steps["classify"]["result"], "extraction": steps["extract"]["result"],
            "scoring": steps["score"]["result"], "facts": steps["score"]["facts"],
            "meta": {k: v["meta"] for k, v in steps.items()} | {
                "usage_total": total, "latency_total": round(sum(v["meta"]["latency"] for v in steps.values()), 3)}}


if __name__ == "__main__":
    sample = {"type": "고의 트롤", "related_id": "", "target": "", "target_unknown": False, "occurred_at": "", "evidence": [],
              "detail": "어제 저녁 카멘에서 누가 계속 일부러 죽었어요"}
    print(json.dumps(run_pipeline(sample), ensure_ascii=False, indent=1))
