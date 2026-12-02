"""Stop hook: 작업 파일이 STATE.md보다 최근에 바뀌었으면 끝내기 전에 STATE.md 갱신을 요구한다.

- 같은 멈춤에서 두 번 막지 않는다 (stop_hook_active면 통과) → 무한 반복 없음.
- 최근 6시간 안에 바뀐 파일만 본다 (오래된 변경으로 계속 막지 않게).
- 큰 데이터·결과 폴더는 건너뛴다.
"""
import json, os, sys, time
from pathlib import Path

ROOT = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path(__file__).resolve().parents[2])
WATCH = ["bug_triage", "advanced", "game_ops", "SPEC.md", "CLAUDE.md"]
SKIP_DIRS = {"data", "runs", "venv", "node_modules", "__pycache__", ".headless_cwd", "external_data", ".git", "daily"}
SKIP_SUFFIX = {".json", ".jsonl", ".gz", ".db", ".csv", ".log", ".pyc"}
WINDOW = 6 * 3600

try:
    inp = json.load(sys.stdin)
except Exception:
    inp = {}
if inp.get("stop_hook_active"):
    sys.exit(0)

state = ROOT / "STATE.md"
state_m = state.stat().st_mtime if state.exists() else 0
now = time.time()
changed = []
for w in WATCH:
    p = ROOT / w
    if p.is_file():
        files = [p]
    elif p.is_dir():
        files = []
        for d, dirs, fs in os.walk(p):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS and not x.startswith(".")]
            files += [Path(d) / f for f in fs]
    else:
        continue
    for f in files:
        if f.suffix in SKIP_SUFFIX:
            continue
        try:
            m = f.stat().st_mtime
        except OSError:
            continue
        if m > state_m and now - m < WINDOW:
            changed.append(f.relative_to(ROOT).as_posix())

if changed:
    sample = ", ".join(sorted(changed)[:5]) + (f" 외 {len(changed) - 5}개" if len(changed) > 5 else "")
    print(json.dumps({"decision": "block", "reason":
        f"작업 파일이 STATE.md보다 최근에 바뀌었다 ({sample}). CLAUDE.md '상태 파일 관리 규칙'대로 "
        "STATE.md를 지금 상태로 덮어쓰고, 끝낸 일이 있으면 HISTORY.md 맨 위에 추가한 뒤 끝내라. "
        "바뀐 게 상태와 무관하면 STATE.md의 '마지막 갱신' 날짜만 고쳐도 된다."}, ensure_ascii=False))
