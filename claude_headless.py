"""Claude 모델 호출 공용 모듈. call()은 기본으로 **Anthropic API(.env의 CLAUDE_API_KEY)** 를 쓴다 (2026-11-28 다시 API로).

- 모델은 CLAUDE.md 규칙대로 claude-haiku-5-5 고정.
- schema → 구조화 출력(output_config.format json_schema), effort → output_config.effort.
- tools + tool_runner → 이 파일 안에서 도구 루프를 돈다 (도구 함수는 같은 프로세스에서 실행, final_tools는 입력 검사만).
- 비용(cost_usd)은 usage × Haiku 5.5 단가로 계산한 값 (API 청구 기준).
- 예전 헤드리스 방식(claude -p, 구독 로그인)은 call_headless()로 남겨 둠. 환경변수 CLAUDE_BACKEND=headless면 call()이 그쪽으로 감.
- 반환 Result 모양은 두 방식이 같다 → 호출하는 코드는 바꿀 필요 없음.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

MODEL = "claude-haiku-5-5"  # CLAUDE.md: 개발 시 Claude 호출은 Haiku 5.5만
ROOT = Path(__file__).resolve().parent
WORK_DIR = ROOT / ".headless_cwd"  # 빈 폴더: 프로젝트 설정·CLAUDE.md를 읽지 않게


class HeadlessError(Exception):
    pass


@dataclass
class Result:
    text: str = ""                      # 마지막 답변 텍스트
    structured: dict | None = None      # --json-schema 결과
    stop_reason: str = ""               # end_turn / refusal / max_tokens / error ...
    usage: dict = field(default_factory=lambda: {"input": 0, "cache_read": 0, "cache_write": 0, "output": 0})
    cost_usd: float = 0.0               # Claude Code 추정 비용
    latency: float = 0.0                # 초 (CLI 실행 포함)
    num_turns: int = 0
    tool_calls: list = field(default_factory=list)   # [{"name", "input", "id", "result"}]
    error: str | None = None


def _exe() -> str:
    exe = shutil.which("claude")
    if not exe:
        raise HeadlessError("claude 실행 파일을 찾지 못했다. Claude Code가 설치·로그인되어 있는지 확인할 것.")
    return exe


def _env() -> dict:
    env = dict(os.environ)
    # API 키가 환경에 있으면 Claude Code가 그 키로 과금한다 → 구독 로그인을 쓰도록 뺀다.
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
        env.pop(k, None)
    env["PYTHONUTF8"] = "1"
    return env


def _usage(u: dict | None) -> dict:
    u = u or {}
    return {"input": u.get("input_tokens") or 0, "cache_read": u.get("cache_read_input_tokens") or 0,
            "cache_write": u.get("cache_creation_input_tokens") or 0, "output": u.get("output_tokens") or 0}


TOOL_SERVER = "tools"  # MCP 서버 이름 → 도구 이름은 mcp__tools__<name>
_PREFIX = f"mcp__{TOOL_SERVER}__"


def call_headless(system: str, user: str, *, schema: dict | None = None, effort: str | None = "low",
         tools: list[dict] | None = None, tool_runner: tuple[str, str] | None = None,
         final_tools: list[str] | None = None, max_turns: int | None = None, timeout: float = 600) -> Result:
    """한 번의 헤드리스 실행.

    tools: Anthropic 형식 도구 정의 목록. 주면 MCP 서버(mcp_tool_server.py)로 붙이고 Claude Code가 도구 루프를 돈다.
    tool_runner: (도구를 실행할 .py 경로, 함수 이름). 함수는 (name, input) -> dict.
    final_tools: 결과 제출용 도구 이름(실행 없이 입력 검사만). 예: ["submit_review"]
    반환 Result.tool_calls의 name에는 mcp 접두어를 뗀 원래 도구 이름이 들어간다.
    """
    WORK_DIR.mkdir(exist_ok=True)
    tmp = []
    mcp_config = allowed_tools = None
    try:
        if tools:
            spec = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False)
            json.dump({"tools": tools, "module": tool_runner[0] if tool_runner else None,
                       "func": tool_runner[1] if tool_runner else "run_tool", "final_tools": final_tools or []},
                      spec, ensure_ascii=False)
            spec.close()
            tmp.append(spec.name)
            # 도구 서버(별도 프로세스)에 넘길 설정: GAME_* 환경변수 (예: GAME_TODAY 기준일, GAME_DB_PATH)
            tool_env = {k: v for k, v in os.environ.items() if k.startswith("GAME_")}
            mcp_config = {"mcpServers": {TOOL_SERVER: {"command": sys.executable,
                                                       "args": ["-X", "utf8", str(ROOT / "mcp_tool_server.py"), spec.name],
                                                       "env": tool_env}}}
            allowed_tools = [_PREFIX + t["name"] for t in tools]
        sp = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False)
        sp.write(system)
        sp.close()
        tmp.append(sp.name)
        cmd = [_exe(), "-p", "--model", MODEL, "--output-format", "stream-json", "--verbose",
               "--system-prompt-file", sp.name, "--setting-sources", "local", "--strict-mcp-config",
               "--no-session-persistence", "--disable-slash-commands", "--tools", ""]
        if effort:
            cmd += ["--effort", effort]
        if schema is not None:
            cmd += ["--json-schema", json.dumps(schema, ensure_ascii=False)]
        if mcp_config is not None:
            mc = tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False)
            json.dump(mcp_config, mc, ensure_ascii=False)
            mc.close()
            tmp.append(mc.name)
            cmd += ["--mcp-config", mc.name]
        if allowed_tools:
            cmd += ["--allowedTools", ",".join(allowed_tools)]
        if max_turns:
            cmd += ["--max-turns", str(max_turns)]

        t0 = time.time()
        try:
            proc = subprocess.run(cmd, input=user, capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", cwd=WORK_DIR, env=_env(), timeout=timeout)
        except subprocess.TimeoutExpired:
            return Result(error=f"timeout {timeout}s", stop_reason="error", latency=time.time() - t0)
        res = Result(latency=round(time.time() - t0, 3))
        by_id = {}
        final = None
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            t = ev.get("type")
            if t == "assistant":
                for b in ev.get("message", {}).get("content", []):
                    if b.get("type") == "tool_use" and b.get("name") != "StructuredOutput":
                        rec = {"name": b["name"].removeprefix(_PREFIX), "input": b.get("input", {}), "id": b.get("id"), "result": None,
                               "is_error": None}
                        by_id[b.get("id")] = rec
                        res.tool_calls.append(rec)
                    elif b.get("type") == "text":
                        res.text = b.get("text", "")
                sr = ev.get("message", {}).get("stop_reason")
                if sr:
                    res.stop_reason = sr
            elif t == "user":
                content = ev.get("message", {}).get("content", [])
                for b in content if isinstance(content, list) else []:
                    if b.get("type") == "tool_result" and b.get("tool_use_id") in by_id:
                        c = b.get("content")
                        if isinstance(c, list):
                            c = "".join(x.get("text", "") for x in c if isinstance(x, dict))
                        by_id[b["tool_use_id"]]["result"] = c
                        by_id[b["tool_use_id"]]["is_error"] = bool(b.get("is_error"))  # MCP가 거절한 호출 (예: 제출 형식 오류)
            elif t == "result":
                final = ev
        if final is None:
            res.error = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[-800:]
            res.stop_reason = res.stop_reason or "error"
            return res
        res.usage = _usage(final.get("usage"))
        res.cost_usd = float(final.get("total_cost_usd") or 0.0)
        res.num_turns = final.get("num_turns") or 0
        if final.get("result") and not res.text:
            res.text = final["result"]
        res.structured = final.get("structured_output")
        last = final.get("stop_reason") or res.stop_reason
        if last in ("refusal", "max_tokens"):
            res.stop_reason = last
        else:
            # 구조화 출력·도구 호출로 끝나도 실행 자체가 정상 종료면 end_turn으로 본다
            res.stop_reason = "end_turn" if final.get("subtype") == "success" else "error"
        if final.get("is_error") or final.get("subtype") != "success":
            res.error = f"{final.get('subtype')}: {str(final.get('result') or final.get('errors') or '')[:500]}"
        if schema is not None and res.structured is None and res.error is None:
            res.error = "structured_output 없음"
        return res
    finally:
        for p in tmp:
            try:
                os.unlink(p)
            except OSError:
                pass


# ---------- API 방식 (기본) ----------
PRICE = {"input": 0.10, "output": 0.50, "cache_read": 0.01, "cache_write": 0.125}  # Haiku 5.5, $/1M 토큰 (10만 토큰 이하 프롬프트)
MAX_TOKENS = 16000


def _client():
    global _CLIENT
    if _CLIENT is None:
        import anthropic
        from dotenv import load_dotenv
        load_dotenv(ROOT / ".env")
        key = os.environ.get("CLAUDE_API_KEY") or os.environ.get("ANTHROPIC_API_KEY")
        if not key:
            raise HeadlessError(".env에 CLAUDE_API_KEY가 없다.")
        _CLIENT = anthropic.Anthropic(api_key=key)
    return _CLIENT


_CLIENT = None


def _add_usage(total: dict, u) -> None:
    total["input"] += u.input_tokens or 0
    total["output"] += u.output_tokens or 0
    total["cache_read"] += getattr(u, "cache_read_input_tokens", 0) or 0
    total["cache_write"] += getattr(u, "cache_creation_input_tokens", 0) or 0


def call(system: str, user: str, *, schema: dict | None = None, effort: str | None = "low",
         tools: list[dict] | None = None, tool_runner: tuple[str, str] | None = None,
         final_tools: list[str] | None = None, max_turns: int | None = None, timeout: float = 600,
         model: str | None = None, on_text=None) -> Result:
    """한 번의 모델 호출 (도구가 있으면 도구 루프까지). 인자·반환은 call_headless와 같다.
    model: 기본은 Haiku 5.5. 다른 모델은 사용자가 명시적으로 허락한 곳에서만 넘긴다 (CLAUDE.md). 그때 cost_usd는 0 (Haiku 단가라 맞지 않음).
    on_text: 주면 스트리밍으로 받아 글자 조각이 올 때마다 on_text(조각)을 부른다 (반환은 같음)."""
    if os.environ.get("CLAUDE_BACKEND") == "headless":
        return call_headless(system, user, schema=schema, effort=effort, tools=tools, tool_runner=tool_runner,
                             final_tools=final_tools, max_turns=max_turns, timeout=timeout)
    import anthropic
    from mcp_tool_server import check_input, load_runner

    res = Result()
    t0 = time.time()
    kw = {"model": model or MODEL, "max_tokens": MAX_TOKENS, "system": system}
    oc = {}
    if effort:
        oc["effort"] = effort
    if schema is not None:
        oc["format"] = {"type": "json_schema", "schema": schema}
    if oc:
        kw["output_config"] = oc
    by_name = {t["name"]: t for t in tools or []}
    if tools:
        kw["tools"] = tools
    runner = load_runner(*tool_runner) if tools and tool_runner else None
    final = set(final_tools or [])
    messages = [{"role": "user", "content": user}]
    client = _client().with_options(timeout=timeout)
    try:
        for _ in range(max_turns or 20):
            if on_text:
                with client.messages.stream(messages=messages, **kw) as s:
                    for piece in s.text_stream:
                        on_text(piece)
                    msg = s.get_final_message()
            else:
                msg = client.messages.create(messages=messages, **kw)
            res.num_turns += 1
            _add_usage(res.usage, msg.usage)
            res.stop_reason = msg.stop_reason or ""
            texts = [b.text for b in msg.content if b.type == "text"]
            if texts:
                res.text = texts[-1]
            uses = [b for b in msg.content if b.type == "tool_use"]
            if msg.stop_reason != "tool_use" or not uses:
                break
            messages.append({"role": "assistant", "content": msg.content})
            results, submitted = [], False
            for b in uses:
                rec = {"name": b.name, "input": b.input, "id": b.id, "result": None, "is_error": False}
                if b.name not in by_name:
                    text, err = f"알 수 없는 도구: {b.name}", True
                elif b.name in final:
                    bad = check_input(by_name[b.name]["input_schema"], b.input)
                    text, err = (bad, True) if bad else ("제출 완료. 더 할 일 없이 끝낸다.", False)
                    submitted = submitted or not err
                else:
                    try:
                        text, err = json.dumps(runner(b.name, b.input), ensure_ascii=False, default=str), False
                    except Exception as e:  # 도구 오류는 모델에게 그대로 알린다
                        text, err = f"도구 실행 오류: {e}", True
                rec["result"], rec["is_error"] = text, err
                res.tool_calls.append(rec)
                results.append({"type": "tool_result", "tool_use_id": b.id, "content": text, "is_error": err})
            if submitted:  # 제출 도구가 통과하면 끝 (헤드리스 때와 같은 결과, 한 턴 아낌)
                res.stop_reason = "end_turn"
                break
            messages.append({"role": "user", "content": results})
        else:
            res.error = f"max_turns {max_turns or 20} 도달"
    except anthropic.APIError as e:
        res.error = f"{type(e).__name__}: {getattr(e, 'message', e)}"[:800]
        res.stop_reason = "error"
    res.latency = round(time.time() - t0, 3)
    res.cost_usd = round(sum(res.usage[k] * PRICE[k] for k in PRICE) / 1e6, 6) if (model or MODEL) == MODEL else 0.0
    if res.stop_reason == "tool_use":
        res.stop_reason = "end_turn"
    if schema is not None and res.error is None:
        if res.stop_reason in ("refusal", "max_tokens"):
            res.error = f"structured_output 없음 ({res.stop_reason})"
        else:
            try:
                res.structured = json.loads(res.text)
            except (json.JSONDecodeError, TypeError):
                res.error = "structured_output 파싱 실패"
    return res


if __name__ == "__main__":
    r = call("신고 분류기. 유형 하나만 고른다.", "로스트아크 신고: 같은 자리에서 하루 종일 자동 사냥하는 캐릭터가 있어요.",
             schema={"type": "object", "additionalProperties": False, "required": ["primary"],
                     "properties": {"primary": {"type": "string", "enum": ["작업장·매크로", "욕설·비매너", "기타"]}}})
    print(json.dumps(r.__dict__, ensure_ascii=False, indent=1))
