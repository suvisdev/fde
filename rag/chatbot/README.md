# 상담사용 멀티턴 약관 챗봇 (2주차 추가 과제)

콜센터·지점 상담사가 고객과 통화하면서 치아보험 약관을 바로 찾아 안내받는 웹 챗봇이다.
**약관에 근거가 없으면 답하지 않고, 모든 답변에 조항과 쪽을 인용한다.**

## 실행
```
venv\Scripts\python.exe rag\chatbot\backend\server.py        → http://localhost:8020
```
- 처음 켤 때 검색 색인·모델을 올린다 (임베딩은 rag/contest/cache에 있으면 다시 계산 안 함).
- 검색 설정은 환경변수 `CHAT_RETRIEVER`(기본 `r06_rider`. 대회 최고 설정 r09는 리랭커 때문에 CPU에서 검색당 약 40초라 대화용 기본에서 뺐다. v5 평가에서 대화 품질 차이도 보이지 않았다, rag/contest/rag2.py의 CONFIGS 이름). WSL에서는 환경변수가 Windows python에 안 넘어가므로 Windows 터미널에서 `set CHAT_RETRIEVER=r08_rerank`.
- 고객(가상 C001~C003)을 고르면 get_contract 도구가 그 계약 정보를 쓴다.

## 구조 (한 턴 = 강의자료 66쪽의 8단계)
| 단계 | 하는 일 | 쓰는 기법 | 코드 |
|---|---|---|---|
| 01 입력 | 질문 + 대화 상태(주제·확인된 사실) + 최근 3턴 + 고객 ID | Context Engineering | chat.py `_state_block` `_recent_block` |
| 02·03 재작성·분류 | 생략된 대상을 채운 독립 질문, 의도 6종, 특약, 빠진 정보 | Chaining · Few-shot(5개) · Structured Outputs | `REWRITE_SYSTEM` |
| 04 검색 | LLM이 search_policy / get_clause / get_contract를 불러 근거 수집 (최대 3번 검색) | Function calling | tools.py, `EVIDENCE_SYSTEM` |
| 05 근거 판정 | 0·1·2 Rubric으로 충분성 판정 → 0점이면 답 대신 되묻기, 약관외+0점이면 거절 | Rubric · 정보 부족 처리 | `SUBMIT_EVIDENCE` |
| 06 답변 | 지급 조건을 하나씩 대조(condition_check) 후 결론 | CoT · Markdown 템플릿 | `ANSWER_SYSTEM` |
| 07 구조화 | 답변·인용·answer_status·되묻기·고객 안내 멘트·주제를 JSON Schema로 | Structured Outputs | `ANSWER_SCHEMA` |
| 08 검사·화면 | 인용 문장이 근거 청크에 글자 그대로 있는지 코드로 검사, 없으면 버리고 인용 0개면 보류 | (코드) | chat.py 08 / frontend/chat.html |

- System에는 상담 원칙·금지 사항, User에는 상태·최근 대화·계약·근거·질문 순서 (근거와 질문을 가까이).
- 검색은 2주차 대회 검색 시스템(rag/contest/rag2.py)을 함수 하나로 감싸 도구로 등록했다. LLM은 검색 시점·검색어만 정하고, 실행은 앱이 한다.
- 모델: claude-haiku-5-5 (Anthropic API, `claude_headless.call`). 한 턴에 LLM 3번(재작성·근거·답변).

## 평가 (`backend/eval_chat.py`)
- 시나리오: `data/scenarios.json` — 약관 구간에서 Haiku로 만든 3턴 대화 12개(근거 원문은 코드로 확인) + 손으로 만든 특수 2개(약관 밖 질문, 정보가 빠져 되묻기가 필요한 질문). 42턴.
- 코드 채점: 상태 판정(status_ok), 인용 있음(cite_ok), 근거 적중(retrieval_hit: 고른 근거가 모범 근거의 2-gram 70% 이상).
- LLM 채점(Haiku, 0·1·2): 정답(correct), 근거 충실(faithful), 재작성(rewrite_ok). 같은 답을 다시 채점해도 정답 점수가 ±0.1 정도 흔들린다 → 작은 차이는 해석하지 않는다.
- 결과·개선 히스토리: `runs/log.jsonl`, 문항별 `runs/<태그>.json`, 리포트는 아티팩트.

## 파일
- backend/chat.py (파이프라인·프롬프트, PROMPT_VERSION), tools.py (도구), server.py (FastAPI), eval_chat.py, make_scenarios.py, data/contracts.json (가상 고객), logs/turns.jsonl (턴 기록)
- frontend/chat.html (채팅 + 근거 원문 하이라이트 + 처리 과정 + 대화 상태)
