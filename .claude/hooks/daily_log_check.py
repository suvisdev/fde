"""PreToolUse hook (mcp__chwijung__submit_daily_log): 취몽 화면이 그리지 못하는 형식을 막는다.

취몽 데일리 로그 화면은 마크다운 표를 그리지 못한다 (머리줄이 사라지고 한 줄로 붙음, 2026-11-26 확인).
MCP에는 수정 기능이 없어 한 번 올리면 웹에서 손으로 고쳐야 하므로, 올리기 전에 막는다.
"""
import json, re, sys

try:
    inp = json.load(sys.stdin)
except Exception:
    sys.exit(0)
args = inp.get("tool_input") or {}
problems = []
for field in ("content", "problems", "solution", "result"):
    text = args.get(field) or ""
    if any(re.match(r"^\s*\|.*\|\s*$", line) for line in text.splitlines()):
        problems.append(field)
if problems:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": (
            f"{', '.join(problems)}에 마크다운 표가 있다. 취몽 화면은 표를 그리지 못해 머리줄이 사라진다. "
            "표를 '- 항목: A값 / B값' 같은 목록으로 바꿔서 다시 호출하라.")}}, ensure_ascii=False))
