# 로스트아크 신고 검토 서비스 (1주차 과제: 게임 운영)

유저 신고 한 건을 LLM이 **분류 → 추출 → 조회·채점 → 요약 검증** 순서로 처리해서, 운영자가 먼저 볼 신고를 골라 주는 서비스입니다. LLM 결과는 참고용이고, 제재는 운영자가 결정합니다.

```
[코드] 접수 폼 → [LLM] ① 분류 → [코드] 유형 다름 비교
              → [LLM] ② 추출 → [코드] 형식 정리 (번호 대문자, 날짜 YYYY-MM-DD 검증)
              → [LLM] ③ 조회·채점 ⇄ [코드] 읽기 전용 조회 도구 10개 (SQLite)
              → [LLM] ④ 요약 검증 (요약을 조회 결과와 대조해 근거 없는 문장을 고침)
              → [코드] 결과 저장 → 운영자 검토 화면
```

## 실행

```powershell
cd game_ops\backend
..\..\venv\Scripts\python.exe -X utf8 main.py
# 신고 접수: http://127.0.0.1:8100        검토 화면: http://127.0.0.1:8100/review (운영자 로그인)
```

- **운영자 로그인**: 검토 화면과 운영자 API(목록·상세·보충 메모)는 HTTP Basic 로그인이 필요합니다. 아이디는 `REVIEW_USER`(기본 `operator`), 비밀번호는 `REVIEW_PASSWORD`입니다. 비밀번호를 정하지 않으면 서버가 시작할 때 임시 비밀번호를 만들어 콘솔에 한 번 찍습니다. 신고자 화면은 `/api/reports/{id}/status`로 진행 상태와 분류 결과만 봅니다.
- **재시작 복구**: 서버를 다시 켜면 '처리 중'으로 남은 신고를 다시 분석합니다. 분석 작업이 서버 프로세스 안에 있으므로 프로세스는 1개로 띄웁니다.
- **기준일**: 조회 도구의 "최근 90일" 계산은 오늘 날짜를 씁니다. 더미 DB로 시연할 때는 `$env:GAME_TODAY="2026-11-23"`을 정하면 평가와 같은 기준일이 됩니다. 평가 스크립트는 이 값을 자동으로 고정합니다.
- **기타 설정**: `HOST`, `PORT`, `ANALYZE_WORKERS`(동시 분석 수, 기본 4), `SUBMIT_LIMIT_PER_MIN`(IP당 1분 접수 수, 기본 10), `GAME_DB_PATH`(DB 파일 위치).
- **아직 남은 실무 과제**: ① 서비스용 LLM 호출(회사 API 계약. 지금은 개인 Claude Code 로그인), ② 실제 게임 DB 연결과 신고 저장소를 서버형 DB(Postgres 등)로 옮기기. 둘 다 `claude_headless.call()`과 `store.py` 한 곳씩만 바꾸면 됩니다.

- 모델: `claude-haiku-5-5` 하나만 씁니다. temperature / top_p / top_k는 보내지 않습니다.
- 호출: Claude Code 헤드리스 모드(`claude -p`)를 씁니다. 공용 모듈 `../claude_headless.py`의 `call()`을 쓰고, 조회 도구는 `../mcp_tool_server.py`(stdio MCP)로 붙입니다. API 키와 anthropic SDK는 쓰지 않습니다 (Claude Code 로그인 필요).
- 헤드리스 비용(`total_cost_usd`)은 구독 로그인 기준 추정치입니다. 지연 시간에는 CLI 실행 시간(호출당 약 2~4초)이 포함됩니다.

## 폴더 구조

```
game_ops/
├─ backend/
│  ├─ main.py        FastAPI: 접수, 목록, 상세, 보충 메모 후 재분석 (백그라운드 분석, 저장 잠금)
│  ├─ tasks.py       classify / extract / score(+요약 검증) / review_all(한 번 호출) / run_pipeline
│  ├─ prompts.py     유형·스키마·프롬프트 버전·도구 정의
│  ├─ store.py       조회 도구 10개(읽기 전용 연결) + 신고 저장
│  ├─ db.py          seed.json → game.db (SQLite)
│  └─ data/          seed.json(가상 게임 기록), game.db
├─ frontend/
│  ├─ index.html     신고 접수 (/)
│  └─ review.html    운영자 검토 (/review)
├─ eval_design/      평가셋·가상 DB 생성
│  ├─ build_dataset.py   문항 300건 + seed.json 생성 (정답은 코드 규칙으로 계산)
│  ├─ write_texts.py     Haiku로 신고 글 작성 → lostark_eval.jsonl
│  ├─ fix_t15.py         함정 T15 5건 수정 (2026-11-25)
│  ├─ lostark_codex_100.jsonl         보조 평가 100건 (판단 보류 점검, 정답 있음)
│  └─ lostark_blind_reports_100.jsonl 신고 원문 100건 (DB와 무관하게 작성, 정답 없음)
└─ eval/
   ├─ run_lostark.py          평가 실행·채점·이어 하기
   ├─ judge_summaries.py      요약 충실도 LLM 심사
   ├─ build_lostark_report.py 결과 보고서 생성 (Desktop/심화/1주차/03_실습_결과/튜닝_결과.html)
   └─ results/                실행별 jsonl, summary.json, summary.csv
```

## 태스크 설계

| 태스크 | 출력 | 정답 기준 |
|---|---|---|
| ① 분류 | `primary`(7개 유형 중 하나), `secondary`(함께 해당하는 유형), 코드가 `type_mismatch` 계산 | 글 기준. 대표 = 더 무거운 위반 (현금 > 사기 > 작업장 > 버그 > 트롤 > 욕설) |
| ② 추출 | `related_id`(RD-/AU-/ML-/TR-), `target`, `target_unknown`, `occurred_date` | 글에 있는 값만, 없으면 null |
| ③ 조회·채점 | `fact_check`(supported / contradicted / unverifiable), `priority`(높음 / 보통 / 낮음), `fact_summary` | Rubric (prompts.py `SCORE_RUBRIC`) |

유형: 욕설·비매너, 고의 트롤, 거래 사기, 작업장·매크로, 현금 거래, 버그 악용, 기타.

접수 폼에는 관련 번호 칸이 없습니다. 유저는 내부 기록 번호를 모르기 때문입니다. 글에 번호가 적혀 있으면 추출 단계가 찾아냅니다.

## 최종 조합과 결과

`tasks.run_pipeline` 기본값: **분류 v2 (Constraints) → 추출 v3 (Constraints + Few-shot) → 채점 v3c (Rubric + Grounding·판단 보류 + 요약 검증)**, 채점 effort low.

| 평가 | 핵심 3개 (대표 유형·사실 확인·우선순위) | 9개 필드 전부 |
|---|---|---|
| dev 100 (튜닝용, 직전 조합: 추출 v2 · 채점 v3) | 96% | 92% |
| test 200 (1회 측정, 함정 4건 재측정 합산) | 91.5% | 87.5% |
| 보조 100 (판단 보류 점검) | 98% | 97% |

자세한 개선 이력, 빼 보기 실험, 오답 분석은 `Desktop/심화/1주차/03_실습_결과/튜닝_결과.html`에 있습니다.

## 강의 필수 조건 대응 (p68)

| 조건 | 구현 위치 |
|---|---|
| System·User Prompt 분리 | 정적 지시는 system 프롬프트 파일, 신고 폼과 앞 단계 결과는 user 입력 (`tasks.py`) |
| 주요 파라미터 | `--json-schema`(구조화 출력), effort, MCP 도구, `max_turns` (`claude_headless.call`) |
| Markdown 프롬프트 템플릿 | v2 이후 프롬프트가 Task / Constraints / Rubric / Output 구조 |
| Few-shot | 추출 v3: 평가셋과 겹치지 않는 가상 예시 5개 |
| Decomposition, Chaining | 3단계 분리 + 요약 검증. 한 번 호출(`review_all`)과 비교: dev 96% vs 92% |
| CoT | 채점 effort low vs medium 비교 (차이 없음) |
| Rubric | 유형별 조회 대상, 판정 기준, 우선순위 표 (`SCORE_RUBRIC`) |
| 정보 부족 시 답변 불가 | 추출 null, 채점 `unverifiable`(대상을 특정할 근거가 없으면 판단 보류), 화면의 보충 메모 → 재분석 |
| Structured Outputs | 분류·추출은 JSON Schema 출력, 채점은 제출 도구 `submit_review` (MCP 서버가 스키마 검증, 틀리면 `isError`) |
| Function calling | 조회 도구 10개 (`store.py`, MCP 서버로 제공). LLM은 도구와 인자만 고르고 SQL은 코드에 고정, 읽기 전용 연결 |
| Context 선별·상태 | 신고·제재 이력은 요약만 전달, 신고와 분석 결과는 SQLite `reports`에 보관 |
| Prefix cache | 고정 system 프롬프트 + 도구 정의를 앞에, 바뀌는 신고 입력은 뒤에 둡니다. 헤드리스는 캐시 지점을 Claude Code가 자동으로 정합니다 (`cache_control`을 직접 넣지 않음). 측정한 캐시 적중률(입력 토큰 중 캐시 읽기 비율): 최종 조합 dev 93.8%, test 73.9% |
| 여러 LLM 태스크 조합 | `tasks.run_pipeline` |
| 평가셋·지표·자동 채점·CSV | `eval/run_lostark.py`, `eval/results/summary.csv` |
| 품질·응답시간·비용 비교, 한 변수씩 개선 | 실행마다 summary.csv 1줄, 보고서에 개선 이력과 빼 보기 실험 |

## 평가

```powershell
cd game_ops
..\venv\Scripts\python.exe -X utf8 eval\run_lostark.py --task pipe --cls-variant v2 --ext-variant v3 --score-variant v3c --split dev --run-id my_run
..\venv\Scripts\python.exe -X utf8 eval\build_lostark_report.py
```

| 옵션 | 의미 |
|---|---|
| `--task cls / ext / score / pipe / single` | 분류, 추출(정답 분류 입력), 채점(정답 분류·추출 입력), 전체 연결, 한 번 호출 |
| `--variant` | 단독 평가(cls/ext/score)의 프롬프트 버전 |
| `--cls-variant / --ext-variant / --score-variant` | pipe에서 단계별 버전 |
| `--effort low / medium / high` | 채점 단계 effort |
| `--split dev / test / all` | **test는 최종 확인용으로 한 번만 썼습니다. 다시 돌리지 않습니다.** |
| `--data` | 평가 문항 JSONL (기본 `eval_design/lostark_eval.jsonl`) |
| `--run-id` | 같은 값으로 다시 실행하면 이어서 실행. 설정이나 문항이 바뀐 옛 결과는 재사용하지 않음 |
| `--regrade` | 모델을 부르지 않고 저장된 예측을 현재 정답으로 다시 채점 |

프롬프트 버전: 분류 v1/v2, 추출 v1/v2/v3, 채점 v1/v2/v3/v3c, 빼 보기 실험용 v1g(Rubric 제거). 채점 v2는 Grounding을 뺀 상태입니다.
