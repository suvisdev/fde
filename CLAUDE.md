# CLAUDE.md

## LLM API 사용 규칙

- 개발 시 Claude API 호출은 전부 **Claude Haiku 5.5 (`claude-haiku-5-5`)** 모델만 사용한다.
- 다른 모델(Opus, Sonnet, Fable 등)은 사용자가 명시적으로 요청하기 전에는 쓰지 않는다.
- 모델 호출은 **Anthropic API**(`.env`의 `CLAUDE_API_KEY`)로 한다 (2026-11-28 다시 API로, 사용자가 키 연결). 공용 모듈 `claude_headless.py`의 `call()`이 API로 부르고(구조화 출력·도구 루프 포함), 반환 모양은 예전과 같아 호출 코드는 그대로 쓴다.
- 예전 헤드리스 방식(`claude -p`)은 `call_headless()`로 남아 있고, 환경변수 `CLAUDE_BACKEND=headless`면 `call()`이 그쪽으로 간다. 헤드리스 시절 기록(비용은 구독 추정치, 지연에 CLI 2~4초 포함)과 API 기록의 속도·비용은 직접 비교하지 않는다.

## 개발 환경

- Python 가상환경은 `venv/`를 사용한다. 실행은 `venv\Scripts\python.exe <파일>.py`.

## 폴더 구조 (2026-11-27 정리)

- 프로젝트마다 `backend/`(파이썬 코드·데이터·결과)와 `frontend/`(HTML 화면)로 나눈다.
  - `bug_triage/backend/` (run_v1.py, prompts, eval_design, runs, data, analysis) · `bug_triage/frontend/` (review_page, study) · 문서(DESIGN.md, 실험기록.md, daily/)는 `bug_triage/` 바로 아래.
  - `it_chat/backend/` · `it_chat/frontend/` (chat.html, login.html — 서버가 `/static`으로 내보냄).
  - `game_ops/`는 원래부터 backend/frontend로 나뉘어 있고 손대지 않는다.
- `claude_headless.py`, `mcp_tool_server.py`, `.env`, `.headless_cwd/`는 fde 루트에 둔다 (game_ops·bug_triage·legacy가 루트에서 import한다).
- 옛 실습 파일(llm_*.py, eval/, game_lab/, aion_lab/)은 `legacy/`, 예전 버전은 `archive/`.

## 상태 파일 관리 규칙 (하네스)

세션마다 사용자가 "STATE 읽어줘/갱신해줘"라고 하지 않아도 에이전트가 스스로 읽고 갱신한다.

@SPEC.md
@STATE.md

| 파일 | 내용 | 로드 | 갱신 |
|---|---|---|---|
| `SPEC.md` | 목표·완료 기준 | 매 세션 자동 (위 `@`) | 목표가 바뀔 때만 |
| `STATE.md` | 지금 상태·기다리는 결정·다음 할 일 | 매 세션 자동 (위 `@`) | **단계를 마칠 때마다 통째로 덮어쓰기** |
| `HISTORY.md` | 완료 이력 (최신이 위) | 가져오지 않음 (필요할 때만 Read) | 작업이 끝날 때 **맨 위에 추가** |

- 작업을 시작할 때 STATE의 "사용자 결정을 기다리는 것"부터 확인한다.
- 단계를 마치거나 사용자 결정이 나오면 STATE를 덮어쓰고, 끝낸 일은 HISTORY 맨 위에 한 줄씩 추가한다.
- STATE는 짧게 유지한다 (자세한 설계는 `bug_triage/DESIGN.md`, 실험 숫자는 `bug_triage/실험기록.md`).
- CLAUDE.md는 지침이다. 반드시 지켜야 하는 동작은 Hook으로 보강한다: `.claude/hooks/state_check.py`(Stop)가 작업 파일이 STATE.md보다 최근에 바뀌었으면 끝내기 전에 STATE 갱신을 요구한다.

## 데일리 로그 (취몽)

- 등록은 `mcp__chwijung__submit_daily_log`. 한 번 올리면 MCP로는 수정할 수 없다 (다시 올리면 중복).
- 취몽 화면은 마크다운 표를 그리지 못한다 → 표 대신 `- 항목: A값 / B값` 목록으로 쓴다.
  `.claude/hooks/daily_log_check.py`(PreToolUse)가 표가 든 제출을 막는다.
- 과제 category는 `mini`. 초안은 `bug_triage/daily/<날짜>.json`.
