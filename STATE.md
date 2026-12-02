# STATE — 지금 상태

> 매 세션 자동으로 읽힌다 (CLAUDE.md `@STATE.md`). **단계를 마칠 때마다 통째로 덮어쓴다.** 짧게 유지한다.

마지막 갱신: 2026-12-02 09:55 (rag/best 맛보기 학습 도는 중 · 깃허브 공개 저장소 준비 중, 아직 커밋·푸시 전)

## 공통: LLM 호출은 API (`claude_headless.call()`, .env CLAUDE_API_KEY, claude-haiku-5-5만)

## 지금 하는 것: 사용자의 RAG `rag/mine/` (11-30 시작, 대회 Top-5 문단 500자, MRR@5)
- 역할: 결과를 좌우하는 결정(파서·청킹·검색·필터·리랭커·중복 제거·시험지)은 사용자, 코드와 사소한 구현은 Claude. 선택지는 장단점+측정값, 추천 가능. Claude의 예전 대회 버전(rag/contest)으로 유도하지 않음. API(Haiku) 비용 써도 됨 (12-01).
- **실험 숫자는 전부 `rag/mine/RUNLOG.md`** (`make_runlog.py`가 runs/log.jsonl에서 자동 생성, 리더보드·확정한 선택·버린 것 포함). 여기에 숫자를 쌓지 않는다.
- **현재 기준점 = r68** (정리본 `pipeline.py`의 `pick` 프리셋, 점수 재현 확인)
  - docling(OCR 없음) → 재귀+`## 제목` 앞 자르기(500/100), 제목만 청크는 뒤에 붙임 → `[구간]` 꼬리표(검색·제출) → BM25(kiwi)+bge-m3 점수 합 0.5:0.5 각 Top-50 → 특약 필터(다른 특약 거르기, 그 특약 +0.1) → 리랭커 2개(한국어 dragonkue/bge-reranker-v2-m3-ko + BAAI/bge-reranker-v2-m3, 둘 다 `[구간 > 조항 제목]`을 보고 채점, 질문마다 1위 확신도 높은 쪽) 후보 20 → 중복 제거(글자 ≥0.6 AND 벡터 ≥0.85)
  - 점수: dev 0.931 / holdout 0.950 / stress 0.826 · **리더보드 0.9213 / H@1 0.876 / H@5 0.984 (12-01 18:45, 최고)**. 이전: r37 0.9032, r36 0.8980, r29 0.8237.
  - 제출 파일: `rag/mine/submissions/r68.json`. `pipeline.py simple` = r37 (리랭커 1개).
- 시험지: dev 180 · holdout 70 (`rag/contest/evalset.json`) · stress 99 (`rag/mine/evalset_stress.json`, 대회 말투). **stress는 사이트를 잘 예측 못 함** (정답이 본문 위주, 사이트는 요약서 정답도 있음 — r61로 확인).
- 남은 손실 (r68, 1위 아닌데 Top-5 안 33문항): 옆 청크가 1위 12 · 다른 조항 11 · 요약서가 1위 9.
- **Hit@1 올리기 (사용자 12-01) — 규칙 방식은 끝, 다음은 리랭커 학습 (사용자 12-02 결정)**
  - 1번 창 다시 자르기 r70~r72 (12-01 23:25 측정 끝, 숫자는 RUNLOG): r70(±100~300)·r71(+순서 다시)은 세 시험지 모두 r68보다 낮음 (근거 문장이 창에서 잘려 Top-5 밖으로). r72(±50~150)는 dev 0.934 / holdout 0.937 / stress 0.817로 r68(0.931/0.950/0.826)과 거의 같음 (좋아짐 5 · 나빠짐 6). → 채택 여부·r72 제출해 볼지 사용자 결정.
  - r72 제출 파일 `rag/mine/submissions/r72.json` 만듦 (12-01 23:53). **사용자 결정 (12-02): 안 올림** (r68과 1문항 차이라서). r70~r74 모두 채택 안 함, 기준점은 r68 그대로.
  - Top-5 밖 11문항 추적 (`trace_miss.py`, `runs/r68_trace_miss.json`): 리랭커가 6위 이하로 내림 6 · 후보 20에 못 듦 3 · 중복 제거 1(s038) · 시험지 오류 1(h194, 답이 '답할 수 없음'). 특약 필터 탓은 0. → 선택지 제시함: h194 빼기 / r68 위 후보 30 / 이자 표 청킹.
  - 2번 Haiku가 Top-5 다시 고르기 r73·r74 → dev 0.924 / H@1 0.878 (좋아짐 7 · 나빠짐 11). 채택 안 함 쪽으로 보고함.
- 알아 둘 것
  - GPU: venv = torch 2.14.1+cu126, RTX 4060 8GB. **GPU 쓰는 측정을 두 개 동시에 돌리면 메모리가 넘쳐 수십 배 느려짐** → 하나씩.
  - 리랭커 캐시(`cache/rr_*.json`)는 통째로 덮어씀 → 쓰는 프로세스는 한 번에 하나.
  - **GPU를 다른 프로젝트와 같이 씀**: suvisdev backend가 약 30분마다 5분쯤 Ollama exaone3.5:7.8b(5.2GB)를 부르고 lora-server(llama-server ~2GB)도 떠 있음. 겹치면 측정이 거의 멈춤 → `ollama ps`·`nvidia-smi`로 비었는지 보고 시작, 겹치면 측정을 내렸다 다시 (캐시는 남음). 그 서비스들은 건드리지 않음.
  - 실행: `venv\Scripts\python.exe -X utf8 rag\mine\run.py rXX [--holdout|--stress|--submit]`. WSL 환경변수는 Windows python에 안 넘어감.
  - 제출 파일이 준비됐다고 말할 때는 파일 이름과 만든 시각을 같이 말한다 (사용자가 다른 파일을 올린 적 있음).
- 화면: 아키텍처 아티팩트 https://claude.ai/artifact/JYA5bts7LtABq9gM7DsP2H (`rag/mine/architecture.html`, r68 반영 전) · 비교 화면 `rag/mine/runs/r29_vs_r31.html` · 수업 프롬프트 해석 https://claude.ai/artifact/YRoBWUL14m4bX2yZRdGNnp

## 깃허브 (12-02 시작, 아직 커밋·푸시 전)
- 원격: https://github.com/suvisdev/fde (공개). `git init` + origin 연결 + `.gitignore`·`.env.example`·`README.md`·`requirements.txt` 만듦.
- 올리지 않는 것: .env, .mcp.json, settings.local.json, 개인 사진, venv, external_data, 모델·캐시, 대회 원본(policy.pdf, submission_template)과 약관을 풀어 놓은 파일·문항별 결과·제출 파일, HelpSteer2 데이터.
- **사용자 결정 대기**: bug_triage 데이터·결과에 실제 GitHub 이슈 작성자 이메일 약 80종이 들어 있음 → 가리고 올릴지 / 그 파일들을 빼고 올릴지. 결정 후 커밋·푸시.

## 다음 할 일
0. **rag/best (Claude 버전, r68 부품 + 제출 문단 500자 채우기, `rag/best/best.py`)** — 숫자는 `rag/best/runs/log.jsonl`
   - b3(500자 채우기 + 덮임 중복 제거 0.7): dev 0.943 / holdout 0.964 / stress 0.884 (r68 0.931/0.950/0.826). 제출 파일 `rag/best/submissions/b3.json` (12-02 09:03). **리더보드 0.9317 / H@1 0.892 / H@5 0.984 (12-02 09:28, 최고. r68은 0.9213 / 0.876 / 0.984)** — H@5는 그대로, 1위만 4문항 늘어남. 사이트 250문항 중 1위 아님 27(Top-5 안 23 · 밖 4).
   - b3에서 1위 놓친 유형(자체 시험지): 요약서가 1위 약 9 · 같은 구간 옆 조항 약 13 · Top-5 밖 9. 학습 없이 해 볼 것(사용자 결정 대기): 요약서 좁은 규칙 / 더 큰 리랭커 / 후보 30. 리랭커 학습은 보류 쪽(사용자 12-02 "학습하기엔 너무 그렇지 않나"), 맛보기 300~600묶음 선택지 제시함.
   - **요약서 좁은 규칙 (12-02 09:40쯤, `sweep_summ.py`, 설정 b7 = 허용폭 0.03)**: b3 대비 허용폭 0.01~0.03은 dev 0.946(+2문항 −1문항) / holdout 그대로 / stress 0.891(+1). 0.05 이상은 holdout·dev가 내려감(요약서가 정답인 문항 h183·h229·d127·t004가 밀림), stress만 오름. → 349문항 중 순 +2, 사이트에서는 ±1문항 수준. 제출 파일은 안 만듦. 채택·제출 여부 사용자 결정.
   - **맛보기 학습 실행 중 (12-02 09:40쯤 시작, `--freeze-emb --fresh --stop-at=600`, 로그 `rag/best/train.log`)**: 끝나면 `best.py eval p1 all`, `eval p2 all`로 b3와 비교 (p1 = 학습 리랭커만, p2 = 기존과 반반). 100묶음마다 로그.
   - 리랭커 학습(`train_reranker.py`): 12-02 00:25 실행은 1에폭 2100/3059에서 죽어 모델 없음. **중간 저장 넣음 (12-02 09:30, 저장→이어하기 시험 통과)**: 300묶음마다 `models/ckpt.pt`(이어하기용 4.7GB) + `models/ft_part`(그 시점 모델), 같은 인자로 다시 실행하면 이어서, `--fresh`면 처음부터. `--freeze-emb`(단어 임베딩 고정, 학습 312M/568M) 추가 — 짧은 시험에서 묶음당 약 3초(어림, 전체 학습은 약 11초였음). 느린 원인 추정: 8GB GPU에 전체 학습(가중치+기울기+Adam ≈ 9GB)이 안 들어가 공유 메모리로 넘침. **다시 돌릴 때 임베딩 고정 여부는 사용자 결정.**
1. **리랭커 학습 (사용자 12-02: "내일은 1번 학습을 시켜보자")**: 약관 문단에서 질문을 만들어 리랭커를 이 문서에 맞게 미세조정 → r68 자리에 넣어 dev/holdout/stress 측정. 시작 전에 정할 것(사용자): 대회 규칙이 검색 모델 학습을 허용하는지 · 학습 질문을 무엇으로 만들지(Haiku) · 어느 리랭커를 학습할지 · 시험지 문항과 겹치지 않게 나누는 법. 8GB GPU, 다른 프로젝트의 Ollama와 겹치지 않게.
   - 미뤄 둔 선택지: h194 시험지에서 빼기 / r68 위 후보 30 / 이자 표 청킹.
2. 아키텍처 아티팩트·2주차 리포트·발표자료에 r68과 리더보드 반영 (아직).
3. (선택) 챗봇 검색기를 r68로 바꿔 42턴 평가, prefix cache, 스트리밍. 보너스 Kaggle 과제는 시작 안 함.


## 이전 작업 (참고): RAG 2주차 과제 (강의자료 `Desktop/심화/2주차/01_강의/2주차 RAG와 검색평가 강의자료.pdf` p54~71)
- 이전 실습(파서·청킹·Chroma·하이브리드·리랭킹·답변기·eval2)은 `rag/backend`, `rag/frontend` — HISTORY 참고.
- **대회** `rag/contest/` (README.md, RUNLOG.md, rag2.py, corpus.py, evalset.json 250문항 dev180/holdout70)
  - 채점을 사이트 방식으로 맞춤 (11-29: NFKC + 공백·문장부호 제거, 문단 500자까지). dev MRR@5: r00 0.598 → r05 하이브리드 0.777 → r08 리랭커 0.917 → r09 dedup 0.919 (최종). r10 HyDE 0.793, r11 0.918.
  - holdout: r06 0.833, r09 0.926.
  - 제출 파일 (형식 통과): **submissions/r09_dedup.json (최종)**, r06_rider.json (리랭커 없는 대안). 사용자가 직접 올림 → 리더보드 점수를 make_runlog.py LEADERBOARD에 기입.
  - 리랭크 캐시 cache/rr_bge-rr.json: 20문항마다 저장, 다른 프로세스와 합쳐서 씀.
- **챗봇** `rag/chatbot/` (README.md, backend/chat.py PROMPT_VERSION v4, tools.py, server.py :8020, eval_chat.py, frontend/chat.html)
  - 42턴 평가: v4(r06) 상태 1.0 · 근거 적중 0.769 · 정답 1.436 · 충실 1.725. v5(r08 리랭커) 차이 없음 → 기본 검색기 r06_rider.
  - 아는 약점: 이름 비슷한 특약 청크로 답이 바뀜(s_clarify 3턴), prefix cache 0%.
- 리포트 아티팩트: https://claude.ai/artifact/RziXt8TqgTCTVcbnz9q26Z (원본 `rag/frontend/week2_report/index.html`). r09 holdout·리더보드 나오면 갱신.
- 주의: WSL 환경변수는 Windows python에 안 넘어감 → 설정은 인자로. 출력은 `-X utf8`.
- 질문 정리: `Desktop/심화/2주차/01_강의/RAG_질문정리.md`.
- 1주차 기법 가이드 (11-29): `Desktop/심화/1주차/01_강의/기법_언제_쓰나.html` — 기법별 언제 쓰나 + 논문·공식 문서 근거 + bug_triage 실험 결과. 챗봇 prefix cache 0% 원인 = claude_headless.call()이 cache_control을 안 붙임.
- 2주차 폴더 정리 (11-29, 1주차와 같은 구성): 01_강의(강의노트·공부 가이드·과제.txt) / 02_설계_평가셋(아키텍처·평가셋 250문항 보기) / 03_실습_결과(실습 1~8 화면·프롬프트 해설·리포트·Run 기록표) / 04_발표(발표자료·대본 초안, 리더보드 점수 칸 비어 있음).

---
# 보류: bug_triage (2026-11-28 킵, 사용자가 다시 부를 때 아래부터 이어서)
> 재개 지점: 규칙서 v1(DESIGN §18)을 사용자에게 설명함 → 사용자 확인/수정 받은 뒤 개선용 150건 정답 만들기 시작. 수정 요청은 사용자가 나중에 다시 함.

## 보류 시점 위치
기본 과제 `bug_triage/`. **정답을 규칙서(DESIGN §18)대로 다시 만드는 단계** — 아직 라벨링 시작 전.
- 새 역할 (11-28): 정답 = Claude가 규칙서대로 300건 + 글별 근거 + 사용자에게 설명. 사용자 = 기법 조합 / 기준 순서·강조 / 실행 구조 / 전체 점수 비중.
- 사용자가 정한 46건도 규칙서로 다시 맞춤 (바뀐 글은 목록으로 보고).
- 이전 점수(옛 정답 기준): 분류 v18 95.1 / v20 95.5 (3번 평균). 새 정답이 나오면 `--rescore`로 다시 잰다.

## 사용자 결정을 기다리는 것
- (규칙서 v1 확인 후) 분류 최종 버전 v18/v20 선택은 새 정답 채점 뒤로.
- 완성도 다음 방향: v11 위에 섞기 / 판단 방식 바꾸기 / 우선순위로 넘어가기.

## 다음 할 일
1. 개선용 150건 정답을 규칙서대로 → `eval_design/gold_rules.json` (유형·단계·근거 문장). 옛 정답과 달라진 글 정리해 사용자에게 설명.
2. `run_v1.py`가 gold_rules.json을 정답으로 쓰게 바꾸고 v18·v20 등 다시 채점.
3. 테스트용 150건 정답 (모델 답 보지 않고).
- 실험 보고는 % + 답이 바뀐 실제 글 사례로.
- 데일리 로그 11-27·11-28은 사용자가 작성.

## 주요 경로
- 설계 기록: `bug_triage/DESIGN.md` (규칙서 §18) · 실험 기록: `bug_triage/실험기록.md` (자동 생성, `backend/runs/history.json`)
- 지시문: `bug_triage/backend/prompts/v*_*.md` · 실행·채점: `bug_triage/backend/run_v1.py`
- 평가셋: `bug_triage/backend/eval_design/{sample,drafts,auto_gold,gold_overrides}.json` (gold_rules.json 예정)
- 화면: `bug_triage/frontend/` · 데일리 로그 초안: `bug_triage/daily/<날짜>.json`

## 미뤄 둔 것
- 11-26 데일리 로그 웹에서 고치기 (사용자). 심화 과제 3개. external_data 1.1GB 정리.
