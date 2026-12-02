# 코드 리뷰 요청: 로스트아크 신고 검토 LLM 서비스 + 평가 파이프라인

작성일: 2026-11-25
리뷰어: Codex
요청자: 이 프로젝트 작성자 (Claude Code와 함께 작성)

## 1. 이 프로젝트가 하는 일

로스트아크 유저 신고 1건을 받아 LLM이 다음 순서로 처리하고, 운영자가 먼저 볼 신고를 골라 주는 서비스입니다.

```
[코드] 접수 폼 → [LLM] ① 분류 → [코드] 유형 다름 비교
              → [LLM] ② 추출 → [코드] 형식 정리 (번호 대문자, 날짜 YYYY-MM-DD)
              → [LLM] ③ 조회·채점 ⇄ [코드] 읽기 전용 조회 도구 10개 (SQLite)
              → [LLM] ④ 자기 검증 (요약을 조회 결과와 대조해 고침)
              → [코드] 결과 화면 (제재 결정은 운영자가 함)
```

- 모델: `claude-haiku-5-5` 하나만 씁니다.
- 호출: Claude Code 헤드리스 모드(`claude -p`)로 합니다. anthropic SDK와 API 키는 쓰지 않습니다.
- 도구 호출: 직접 만든 stdio MCP 서버(`mcp_tool_server.py`)가 `store.run_tool`을 감싸서 제공합니다.
- 평가셋: 가상 신고 300건(dev 100 / test 200)과 가상 게임 DB입니다. 정답은 코드 규칙으로 계산합니다.
- 결과: dev 기준 전체 연결 96%, test 200건 1회 측정 91.5%입니다.

## 2. 리뷰 대상 파일

| 우선순위 | 파일 | 줄 수 | 역할 |
|---|---|---|---|
| ★★★ | `../claude_headless.py` | 190 | 공용 모듈. `claude -p` 실행, stream-json 파싱, `Result` 반환 |
| ★★★ | `../mcp_tool_server.py` | 93 | stdio MCP 서버 (JSON-RPC: initialize, tools/list, tools/call, ping) |
| ★★★ | `backend/tasks.py` | 188 | 분류·추출·채점·자기 검증·한 번 호출·`run_pipeline` |
| ★★★ | `backend/store.py` | 213 | 조회 도구 10개 (SQLite 읽기), 신고 저장 |
| ★★ | `backend/prompts.py` | 211 | 프롬프트 버전들, JSON 스키마, 도구 정의 |
| ★★ | `eval/run_lostark.py` | 220 | 평가 실행·채점·이어 하기·summary.csv 기록 |
| ★★ | `eval/judge_summaries.py` | 96 | 요약이 근거에 충실한지 LLM 심사 |
| ★ | `backend/main.py`, `backend/db.py` | 260 | 웹 서버, seed.json → SQLite 적재 |
| ★ | `eval_design/build_dataset.py`, `fix_t15.py`, `write_texts.py` | 922 | 평가셋·DB 생성, 함정 5건 수정, 신고 글 생성 |
| 참고 | `eval/build_lostark_report.py` | 212 | 결과 HTML 보고서 (리뷰 우선순위 낮음) |

경로는 `game_ops/` 기준입니다. `claude_headless.py`와 `mcp_tool_server.py`는 한 단계 위(`fde/`)에 있습니다.

## 3. 특히 봐 주면 좋은 점

### 3-1. 헤드리스 호출 (`claude_headless.py`)
- 하위 프로세스 실행이 안전한가: 타임아웃, 프로세스가 남는 경우, 임시 파일(시스템 프롬프트·스키마·MCP 설정) 정리.
- 환경 변수에서 `ANTHROPIC_API_KEY`를 빼서 구독 로그인을 쓰게 했습니다. 키가 로그나 결과에 새는 경로가 있는가.
- stream-json 파싱: 이벤트가 잘리거나 순서가 다를 때, `result` 이벤트가 없을 때의 동작.
- `stop_reason` 결정 규칙: `--json-schema`를 쓰면 마지막 stop_reason이 `tool_use`로 와서, result subtype이 success면 `end_turn`으로 바꿉니다. refusal과 max_tokens는 그대로 둡니다. 이 규칙에 빠진 경우가 있는가.
- Windows(cmd) + WSL 경로에서 인자 따옴표 문제.

### 3-2. MCP 서버 (`mcp_tool_server.py`)
- JSON-RPC 응답 형식이 MCP 스펙에 맞는가 (id 처리, notification, 오류 코드).
- 도구 실행 중 예외가 나면 서버가 죽지 않고 오류 결과를 돌려주는가.
- `final_tools`(submit_review, submit_all)는 입력 검증만 합니다. 필수 칸과 enum 검사가 충분한가.

### 3-3. 조회 도구 보안 (`store.py`)
- 설계 의도: LLM은 도구와 인자만 고르고, SQL은 코드가 정합니다. 데이터를 바꾸는 도구는 없습니다.
- SQL 조건을 f-string으로 이어 붙이는 곳이 있습니다(`get_chat_logs` 등). 값은 `?` 바인딩입니다. 주입 위험이 남아 있는가.
- DB 연결이 실제로 읽기 전용인가. 도구 경로에서 쓰기가 가능한가.

### 3-4. 파이프라인 로직 (`tasks.py`)
- `score()`는 마지막 `submit_review` 호출을 결과로 씁니다. 여러 번 제출하거나 아예 안 했을 때의 처리.
- 자기 검증(`v3c`): 검증 호출이 실패하면 원래 요약을 유지하는가. 비용·시간 합산이 맞는가.
- 형식 정리(`normalize_id`, 날짜 검사)에 빠진 경우가 있는가.

### 3-5. 평가 신뢰성 (`run_lostark.py`, `judge_summaries.py`)
- 채점 기준이 정답 정의와 맞는가 (분류: 대표 + 함께 해당 + 유형 다름, 추출: 4칸, 채점: 사실 확인 + 우선순위).
- 이어 하기: 결과 파일에 이미 있는 문항(error 없음)은 건너뜁니다. 정답 데이터가 바뀐 뒤에도 옛 결과를 그대로 쓰는 문제가 있는가.
- 여러 스레드가 결과를 쓸 때 jsonl과 summary.csv가 깨질 수 있는가.
- **알려진 의심 지점:** `judge_summaries.py`는 저장된 도구 호출을 **현재 DB**에 다시 실행해 조회 결과를 복원합니다. 오늘 함정 5건을 고치면서 seed.json에 채팅 기록 4줄을 추가했습니다. 수정 전에 돌린 실행을 다시 심사하면 조회 결과가 실행 당시와 달라질 수 있습니다. 조회 결과를 실행 시점에 저장해야 하는지 의견을 주세요.
- dev(튜닝) / test(확인) 분리가 코드상 섞이는 곳이 있는가.

### 3-6. 평가셋 생성 (`build_dataset.py`, `fix_t15.py`)
- `build_dataset.py`는 난수 하나(`random.Random(20261124)`)를 전체에 공유합니다. 그래서 생성기 하나만 고쳐도 다른 문항이 다 바뀝니다. 이번에는 `fix_t15.py`로 5건만 직접 고쳤습니다. 더 나은 구조(문항별 난수 등)에 대한 의견.
- `fix_t15.py`를 다시 돌려도 결과가 같은가 (중복 채팅 기록이 생기지 않는가).

## 4. 이미 정한 것 (다시 제안하지 않아도 됨)

- API 키·anthropic SDK 방식으로 되돌리기, Haiku 외 모델 사용.
- temperature / top_p / top_k 설정.
- refusal 재시도.
- 코드 가드레일(실수 패턴별 검사 코드), 사람 확인 라우팅, 다수결: 검토 후 쓰지 않기로 했습니다.
- 행동 로그 같은 새 데이터 수집.
- 지연 시간 최적화: 헤드리스는 호출마다 CLI 실행 시간(2~4초)이 붙는 걸 알고 있습니다.

## 5. 실행 방법 (Windows, `fde` 폴더)

```bat
:: DB 다시 만들기
venv\Scripts\python.exe -X utf8 game_ops\backend\db.py

:: 파이프라인 1건 시험
venv\Scripts\python.exe -X utf8 game_ops\backend\tasks.py

:: 평가 (dev, 최종 조합, 처음 5건만)
cd game_ops
..\venv\Scripts\python.exe -X utf8 eval\run_lostark.py --task pipe --cls-variant v2 --ext-variant v3 --score-variant v3c --split dev --limit 5 --run-id review_smoke
```

모델 호출에는 Claude Code 로그인이 필요합니다. 호출 없이 코드만 읽어도 리뷰는 충분합니다.
**test 셋으로 평가를 돌리지 말아 주세요.** test는 최종 확인용으로 한 번만 쓰기로 했습니다.

## 6. 답변 형식

찾은 문제마다 아래 형식으로 써 주세요. 심각한 것부터 정렬해 주세요.

```
[심각도: 높음 | 보통 | 낮음] 파일:줄
- 문제: 무엇이 잘못됐는가
- 재현: 어떤 입력·상황에서 어떤 잘못된 결과가 나오는가
- 수정 제안: 어떻게 고치면 되는가 (코드 조각이 있으면 좋음)
```

확실하지 않은 의심은 `[확인 필요]`로 따로 모아 주세요. 스타일만의 지적(이름, 줄 바꿈)은 맨 뒤에 짧게 써 주세요.
