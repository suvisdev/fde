"""헤드리스 Claude Code에 우리 조회 도구를 붙이는 최소 MCP 서버 (stdio, JSON-RPC 한 줄씩).

claude_headless.call(tools=..., tool_runner=...)가 자동으로 띄운다. 직접 실행할 일은 없다.
    python mcp_tool_server.py <spec.json>
spec.json: {"tools": [Anthropic 도구 정의...], "module": "<.py 경로>", "func": "run_tool", "final_tools": ["submit_review"]}
- 일반 도구: module.func(name, input)을 불러 결과(dict)를 JSON 텍스트로 돌려준다.
- final_tools: 결과 제출용 도구. 실행할 것 없이 입력만 검사하고 "제출 완료"를 돌려준다.
  (제출 내용은 claude_headless가 tool_use 기록에서 읽는다.)
"""

import importlib.util
import json
import sys
import traceback
from pathlib import Path


def load_runner(module_path: str, func: str):
    p = Path(module_path).resolve()
    sys.path.insert(0, str(p.parent))
    spec = importlib.util.spec_from_file_location(p.stem, p)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return getattr(mod, func)


_TYPES = {"string": str, "boolean": bool, "array": list, "object": dict, "null": type(None)}


def check_input(schema: dict, inp, path: str = "입력") -> str | None:
    """제출 도구(final_tools) 입력 검사: 타입, 필수 칸, 추가 칸, enum, 배열 항목. 이 프로젝트 스키마에 쓰는 키워드만 다룬다."""
    types = schema.get("type")
    if types:
        types = types if isinstance(types, list) else [types]
        ok = any((t == "integer" and isinstance(inp, int) and not isinstance(inp, bool))
                 or (t == "number" and isinstance(inp, (int, float)) and not isinstance(inp, bool))
                 or (t in _TYPES and isinstance(inp, _TYPES[t]) and not (t != "boolean" and isinstance(inp, bool)))
                 for t in types)
        if not ok:
            return f"{path}의 형식은 {'/'.join(types)}여야 한다 (받은 값: {inp!r})"
    if "enum" in schema and inp not in schema["enum"]:
        return f"{path}는 {schema['enum']} 중 하나여야 한다 (받은 값: {inp})"
    if isinstance(inp, dict):
        for k in schema.get("required", []):
            if k not in inp:
                return f"필수 칸 누락: {k}"
        for k, v in inp.items():
            prop = schema.get("properties", {}).get(k)
            if prop is None:
                if schema.get("additionalProperties") is False:
                    return f"알 수 없는 칸: {k}"
                continue
            bad = check_input(prop, v, k)
            if bad:
                return bad
    if isinstance(inp, list) and "items" in schema:
        for i, v in enumerate(inp):
            bad = check_input(schema["items"], v, f"{path}[{i}]")
            if bad:
                return bad
    return None


def main():
    spec = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    tools = {t["name"]: t for t in spec["tools"]}
    final = set(spec.get("final_tools", []))
    runner = load_runner(spec["module"], spec.get("func", "run_tool")) if spec.get("module") else None
    stdin = sys.stdin.buffer
    out = sys.stdout.buffer

    def send(msg):
        out.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        out.flush()

    for raw in stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            continue
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:  # 알림(notifications/*)은 답하지 않는다
            continue
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": "fde-tools", "version": "1.0"}}})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": [
                {"name": t["name"], "description": t.get("description", ""), "inputSchema": t["input_schema"]}
                for t in tools.values()]}})
        elif method == "tools/call":
            name, inp = params.get("name"), params.get("arguments") or {}
            is_err = False
            if name not in tools:
                text, is_err = f"알 수 없는 도구: {name}", True
            elif name in final:
                bad = check_input(tools[name]["input_schema"], inp)
                text, is_err = (bad, True) if bad else ("제출 완료. 더 할 일 없이 끝낸다.", False)
            else:
                try:
                    text = json.dumps(runner(name, inp), ensure_ascii=False, default=str)
                except Exception as e:  # 도구 오류는 모델에게 그대로 알린다
                    text, is_err = f"도구 실행 오류: {e}\n{traceback.format_exc(limit=2)}", True
            send({"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}], "isError": is_err}})
        else:
            send({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}})


if __name__ == "__main__":
    main()
