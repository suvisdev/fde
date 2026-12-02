"""Claude Code 헤드리스 모드(claude -p)로 모델을 부르는 공용 모듈.

API 키(anthropic SDK) 대신 이 PC에 로그인된 Claude Code 계정으로 호출한다.
- 모델은 CLAUDE.md 규칙대로 claude-haiku-5-5 고정.
- Claude Code 기본 시스템 프롬프트·도구·설정·CLAUDE.md를 끄고, 우리가 준 system 프롬프트만 쓴다.
  (--system-prompt-file, --tools "", --setting-sources local + 빈 작업 폴더, --strict-mcp-config)
- JSON Schema 출력은 --json-schema, 도구 호출은 MCP 서버(--mcp-config)로 붙인다.
- 비용(cost_usd)은 Claude Code가 계산한 추정치다. 구독 로그인이라 실제 청구액이 아니다.
- 지연 시간에는 CLI 실행 시간이 포함된다.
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


def call(system: str, user: str, *, schema: dict | None = None, effort: str | None = "low",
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


if __name__ == "__main__":
    r = call("신고 분류기. 유형 하나만 고른다.", "로스트아크 신고: 같은 자리에서 하루 종일 자동 사냥하는 캐릭터가 있어요.",
             schema={"type": "object", "additionalProperties": False, "required": ["primary"],
                     "properties": {"primary": {"type": "string", "enum": ["작업장·매크로", "욕설·비매너", "기타"]}}})
    print(json.dumps(r.__dict__, ensure_ascii=False, indent=1))
