"""대화 에이전트: 컨텍스트 구성 → Anthropic Messages API 호출(function calling 루프) → 상태 갱신.

Context Engineering 원칙
- 정적 prefix(system + tools)는 모든 요청에서 바이트 단위로 같다. cache_control로 캐시한다.
- 동적 suffix(사용자, 확정 상태, 조회 사실, 최근 대화, 현재 요청)만 user 메시지로 매번 새로 만든다.
- 원본 대화 이력은 서버(state)에 전부 보관하고, 모델에는 최근 RECENT_TURNS턴만 보낸다. (숏텀 메모리)
"""

import json
import os
import time
import uuid
from pathlib import Path

import anthropic
from dotenv import load_dotenv

import prompts
import store

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

MODEL = "claude-haiku-5-5"  # CLAUDE.md: 개발 시 API는 Haiku 5.5만 사용
MAX_ROUNDS = 5
MAX_TOKENS = 4000
EFFORT = "low"  # 채팅 응답 지연을 줄이기 위해 낮춤 (기본은 medium)
RECENT_TURNS = 3
CLIP = 600

client = anthropic.Anthropic(api_key=os.environ["CLAUDE_API_KEY"])

# 정적 prefix: 마지막 system 블록에 breakpoint를 둔다. tools는 system보다 앞이라 같이 캐시된다.
SYSTEM_BLOCKS = [{"type": "text", "text": prompts.STATIC_SYSTEM, "cache_control": {"type": "ephemeral"}}]


# ---------------------------------------------------------------- 점수 계산 (서버가 결정적으로 계산)
def sanitize_scores(raw: dict | None, category: str | None) -> dict:
    scores = {}
    for i in range(1, 8):
        v = (raw or {}).get(f"m{i}")
        scores[f"m{i}"] = v if v in (0, 1, 2) else None
    # 적용 범위 강제: 모델이 적용 대상이 아닌 지표에 점수를 넣어도 null로 만든다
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


def compute_total(scores: dict) -> dict:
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


# ---------------------------------------------------------------- 도구 구현 (user_id는 서버가 주입한다)
def tool_get_asset_status(user_id: str, inp: dict) -> dict:
    key = str(inp.get("asset_id", "")).strip().upper()
    a = store.user_assets(user_id).get(key)
    if a is None:
        return {"found": False, "asset_id": key, "message": "현재 사용자의 자산 목록에 없는 자산번호입니다."}
    return {"found": True, "asset_id": key, **{k: v for k, v in a.items() if k != "owner_id"}}


def tool_get_known_issues(user_id: str, inp: dict) -> dict:
    key = str(inp.get("asset_id", "")).strip().upper()
    a = store.user_assets(user_id).get(key)
    if a is None:
        return {"found": False, "asset_id": key, "message": "현재 사용자의 자산 목록에 없는 자산번호입니다."}
    issues = store.issues_for(key, a)
    return {"found": True, "asset_id": key, "issue_count": len(issues), "issues": issues}


def tool_save_case_state(user_id: str, state: dict, inp: dict) -> dict:
    c = store.new_confirmed() if inp.get("new_topic") else state["confirmed"]
    for k in ("category", "asset_id", "os", "symptom"):
        v = inp.get(k)
        if v not in (None, ""):
            c[k] = v.strip().upper() if k == "asset_id" else v
    c["scores"] = sanitize_scores(inp.get("scores"), c["category"])
    c.update(compute_total(c["scores"]))
    c["missing_info"] = [str(x) for x in (inp.get("missing_info") or [])][:5]
    state["confirmed"] = c
    in_list = bool(c["asset_id"]) and c["asset_id"] in store.user_assets(user_id)
    return {
        "saved": True, "total_score": c["total"], "ratio": c["ratio"], "scored_metrics": c["scored_metrics"],
        "asset_in_my_list": in_list if c["asset_id"] else None,
    }


def run_tool(name: str, inp: dict, user_id: str, state: dict) -> dict:
    if name == "get_asset_status":
        return tool_get_asset_status(user_id, inp)
    if name == "get_known_issues":
        return tool_get_known_issues(user_id, inp)
    if name == "save_case_state":
        return tool_save_case_state(user_id, state, inp)
    return {"error": f"알 수 없는 도구: {name}"}


def summarize_call(name: str, inp: dict, res: dict) -> str:
    if name == "save_case_state":
        return f"분류 {inp.get('category') or '빈 값'} · 자산 {inp.get('asset_id') or '없음'} → 종합 {res.get('total_score')}점"
    if res.get("found") is False:
        return f"{inp.get('asset_id')} → 자산 목록에 없음"
    if name == "get_known_issues":
        return f"{inp.get('asset_id')} → 알려진 장애 {res.get('issue_count')}건"
    return f"{inp.get('asset_id')} → 상태 {res.get('status')}"


# ---------------------------------------------------------------- 동적 컨텍스트 (매 턴 새로 만드는 suffix)
def clip(s: str, n: int = CLIP) -> str:
    return s if len(s) <= n else s[:n] + "…"


def build_context(user_id: str, state: dict, message: str) -> str:
    u = store.get_user(user_id)
    assets = store.user_assets(user_id)
    asset_lines = "\n".join(f"- {aid} | {a['type']} | {a['model']} | {a['os']}" for aid, a in assets.items())

    c = state["confirmed"]
    has_state = any(c[k] for k in ("category", "asset_id", "os", "symptom"))
    confirmed = (
        json.dumps({k: c[k] for k in ("category", "asset_id", "os", "symptom", "scores", "total", "missing_info")}, ensure_ascii=False)
        if has_state else "없음"
    )
    fact = state["facts"].get(c["asset_id"]) if c.get("asset_id") else None
    facts = json.dumps({c["asset_id"]: fact}, ensure_ascii=False) if fact else "없음"

    recent = state["turns"][-RECENT_TURNS:]
    recent_txt = "\n".join(f"사용자: {clip(t['user'])}\n상담원: {clip(t['assistant'])}" for t in recent) or "없음"

    return (
        f"<사용자>\nid: {user_id}, 이름: {u['name']}, 소속: {u['team']}\n자산 목록:\n{asset_lines}\n</사용자>\n"
        f"<확정 상태>\n{confirmed}\n</확정 상태>\n"
        f"<조회 사실>\n{facts}\n</조회 사실>\n"
        f"<최근 대화>\n{recent_txt}\n</최근 대화>\n"
        f"<현재 요청>\n{message}\n</현재 요청>"
    )


# ---------------------------------------------------------------- 한 턴 처리
def usage_dict(u) -> dict:
    return {
        "input": u.input_tokens or 0,
        "cache_read": getattr(u, "cache_read_input_tokens", 0) or 0,
        "cache_write": getattr(u, "cache_creation_input_tokens", 0) or 0,
        "output": u.output_tokens or 0,
    }


def chat(user_id: str, message: str) -> dict:
    request_id = "req_" + uuid.uuid4().hex[:12]
    t_start = time.time()
    with store.user_lock(user_id):
        state = store.load_state(user_id)
        context = build_context(user_id, state, message)
        messages = [{"role": "user", "content": context}]
        rounds, totals = [], {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0}
        reply, error = None, None
        new_facts: dict = {}
        empty_retries = 0

        for rnd in range(1, MAX_ROUNDS + 1):
            t0 = time.time()
            try:
                resp = client.messages.create(
                    model=MODEL, max_tokens=MAX_TOKENS,
                    system=SYSTEM_BLOCKS, tools=prompts.TOOLS, messages=messages,
                    output_config={"effort": EFFORT},
                )
            except anthropic.APIError as e:
                error = f"{type(e).__name__}: {e}"
                break
            u = usage_dict(resp.usage)
            for k in totals:
                totals[k] += u[k]
            info = {"round": rnd, "stop_reason": resp.stop_reason, "elapsed": round(time.time() - t0, 2), "usage": u, "tool_calls": []}
            rounds.append(info)

            if resp.stop_reason == "refusal":
                reply = "죄송합니다. 이 요청은 처리할 수 없습니다."
                break
            if resp.stop_reason != "tool_use":
                text = "".join(b.text for b in resp.content if b.type == "text").strip()
                if not text and empty_retries < 2:  # 가끔 텍스트 없이 끝나는 응답이 온다. 같은 요청을 다시 보낸다
                    empty_retries += 1
                    info["note"] = "빈 응답이라 재시도"
                    continue
                reply = text
                break

            # thinking 블록을 포함한 assistant 응답을 그대로 이어 붙인다
            messages.append({"role": "assistant", "content": resp.content})
            results = []
            for b in resp.content:
                if b.type != "tool_use":
                    continue
                res = run_tool(b.name, b.input, user_id, state)
                if b.name == "get_asset_status" and res.get("found"):
                    new_facts.setdefault(res["asset_id"], {})["status"] = {
                        k: res[k] for k in ("type", "model", "os", "status", "location", "last_checked", "note")
                    }
                if b.name == "get_known_issues" and res.get("found"):
                    new_facts.setdefault(res["asset_id"], {})["issues"] = [
                        {k: i[k] for k in ("issue_id", "title", "severity", "status", "workaround")} for i in res["issues"]
                    ]
                call = {"name": b.name, "input": b.input, "summary": summarize_call(b.name, b.input, res)}
                if b.name == "save_case_state":
                    call["reasoning"] = b.input.get("reasoning")
                info["tool_calls"].append(call)
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": json.dumps(res, ensure_ascii=False)})
            messages.append({"role": "user", "content": results})
        else:
            error = f"도구 호출이 {MAX_ROUNDS}회를 넘어 중단했습니다."

        if not reply:
            error = error or "모델이 빈 응답을 돌려줬습니다."
            reply = "죄송합니다. 지금은 답변을 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요."

        elapsed = round(time.time() - t_start, 2)
        turn = {
            "request_id": request_id, "ts": store.now(), "user": message, "assistant": reply,
            "usage": totals, "elapsed": elapsed, "rounds": rounds, "error": error,
        }
        if error is None:
            state["facts"].update(new_facts)
            state["turns"].append(turn)
            store.save_state(user_id, state)
        store.append_log({
            "request_id": request_id, "user_id": user_id, "conversation_id": state["conversation_id"], "ts": turn["ts"],
            "message": message, "context_chars": len(context), "reply": reply, "usage": totals,
            "elapsed": elapsed, "rounds": rounds, "error": error,
        })
        return {"request_id": request_id, "reply": reply, "turn": turn, "confirmed": state["confirmed"], "error": error}
