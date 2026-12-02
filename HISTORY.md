# HISTORY — 완료 이력

> 자동으로 읽히지 않는다. 필요할 때만 연다. **작업이 끝날 때 맨 위에 추가한다** (최신이 위).

## 2026-12-02
- 깃허브 연결: suvisdev/fde(공개)에 첫 푸시 (689개 파일). .gitignore·README·.env.example·requirements.txt 추가, 키·대회 원본·개인정보 든 bug_triage 데이터는 제외.
- rag/best: 요약서 좁은 규칙 훑기 (허용폭 0.01~1.0). 0.03에서 dev 0.946 / holdout 0.964 / stress 0.891 (b3 대비 순 +2문항), 넓히면 dev·holdout 손해.
- rag/best: b3 제출 → 리더보드 MRR 0.9317 / H@1 0.892 / H@5 0.984 (09:28, 최고. r68 0.9213).
- rag/best: train_reranker.py에 중간 저장·이어하기(ckpt.pt, ft_part)와 --freeze-emb 추가, 짧은 시험으로 저장→이어하기 확인.
- rag/best: b3 제출 파일 만듦 (submissions/b3.json, dev 0.943 / holdout 0.964 / stress 0.884). 밤새 돌린 리랭커 학습은 1에폭 중간에 죽어 모델 없음.
- rag/mine: 사용자 결정 — r72 안 올림(r68과 1문항 차이), r70~r74 채택 안 함. 다음은 리랭커 학습.

## 2026-12-01
- rag/mine 밤: Top-5 밖 11문항 단계 추적 (trace_miss.py) — 리랭커 순서 6 · 후보 20 밖 3 · 중복 제거 1 · 시험지 오류 1(h194), 특약 필터 탓 0. r72 제출 파일 만듦 (안 올림).
- rag/mine 밤: 창 다시 자르기 r70~r72 측정 (dev/holdout/stress). r70 0.917/0.913/0.791 · r71 0.915/0.912/0.783 · r72 0.934/0.937/0.817 — r68(0.931/0.950/0.826)을 넘지 못함. Haiku 다시 고르기 r73·r74 dev 0.924도 낮음. GPU가 Ollama 몰아 부르기와 겹치면 측정이 멈추는 것 확인.
- rag/mine: 요약서 감점 r58~r61 (r61 사이트 0.8907, 손해) · 조항 제목 r62·r63 · 리랭커 고르기 r64~r67 · 합치기 r68 (dev 0.931 / holdout 0.950 / stress 0.826, 제출 파일 r68.json, 리더보드 0.9213 / 0.876 / 0.984 최고) · 정리본 pipeline.py (simple=r37, pick=r68, 점수 재현 확인).
- rag/mine 오후: 한국어 리랭커 r37 기준점 (dev 0.923). 시도해서 버린 것: 후보 30/50, 표 풀기 r41, 그림 OCR r42·r43, 구역 가산점 r44~46, 제목 무조건 붙이기 r47, 리랭커 섞기 r48~50. 특약 별칭 사전 r51 (dev 같음, 대회 10문항 새로 인식). GPU 전환: venv torch 2.14.1+cu126, venv_gpu 삭제. 구조 페이지 https://claude.ai/artifact/JYA5bts7LtABq9gM7DsP2H
- rag/mine: r32 청킹(제목만 붙이기) 확정, MMR(r33~35) 효과 없음, bge-reranker 단독 r36 dev 0.908 → 리더보드 MRR 0.8980 / H@1 0.840 / H@5 0.976 (r29 0.8237). GPU용 venv_gpu 설치 (제출 파일 CPU 2시간 → GPU 208초).
- 2026-12-01 rag/mine: 청킹 r07 → 꼬리표 r10 → bge-m3 r12 → 하이브리드 점수합 r18 → 특약 필터 r21 → mmarco 리랭커 r25 → 중복 제거 r29 (dev 0.869). 제출 r29.json 리더보드 MRR 0.8237 / H@1 0.740 / H@5 0.936 (3위). 수업 프롬프트 해석 페이지 https://claude.ai/artifact/YRoBWUL14m4bX2yZRdGNnp

## 2026-11-30
- RAG 직접 만들기 시작 (`rag/mine/`, 사용자가 결정·Claude가 코드). 파서 6개 8쪽 비교(compare.html) → docling 선택. 1단계 parse.py: 259쪽, 정제 -11.8%.

## 2026-11-29
- 2026-11-29 1주차 기법 가이드 작성 (Desktop/심화/1주차/01_강의/기법_언제_쓰나.html): Task·Constraints, 형식, 역할, Few-shot, CoT, Grounding, Decomposition, Rubric·LLM 채점기, 구조화 출력, Context Engineering·caching, Self-consistency — 논문 17편·Anthropic 문서 8개·Chroma 보고서 + 우리 실험 결과 대조.
- 2026-11-29 2주차 폴더를 1주차처럼 정리 (Desktop/심화/2주차/01_강의~04_발표): 통합 강의노트(PDF 해설), 공부 가이드(과제 풀이), 실습 프롬프트 해설(docx + 코드 프롬프트), 서비스 아키텍처, 평가셋 설계(250문항·14시나리오 보기), 발표자료·대본 초안, 실습 1~8 화면 복사.
- 2026-11-29 RAG 대회: r09 holdout 0.926 + submissions/r09_dedup.json (형식 통과). 자체 채점을 사이트 방식(NFKC·문장부호 제거·500자)으로 맞춰 전 설정 재채점 (차이 ±0.006, 순위 그대로).
- 2026-11-29 RAG 2주차 과제: 대회 실험 r00~r11 (자체 평가셋 250문항 dev180/holdout70, dev MRR@5 0.593→0.913, 리랭커 +0.136, bge-m3·HyDE·dedup 효과 없음), r06 holdout 0.824 + submissions/r06_rider.json. 챗봇 rag/chatbot v1~v5 (상태 판정 100%, 리랭커는 챗봇 품질 차이 없이 느려 기본 검색기 r06). README 2개, RUNLOG.md, 리포트 https://claude.ai/artifact/RziXt8TqgTCTVcbnz9q26Z

## 2026-11-28
- 2026-11-28 RAG 대회: 자료 받기 + baseline.py(pymupdf4llm → 500/100 → e5-small Chroma Top-5) → submission.json 형식 검사 통과, submit_check.html
- 2026-11-28 RAG: 2차 평가셋(랜덤 100쪽 리프 섹션 40문항, Haiku 출제) + 베이스라인 v1·v2 각 2번 평가, 아티팩트 리포트
- 2026-11-28 RAG: 검색·답변 평가 eval_rag.py + eval_report.html (Recall@5·MRR·LLM judge, 보류 점검 6문항), answer.py v2 반영
- 2026-11-28 RAG: 약관 근거 답변기 answer.py + answer_review.html (답변 8/보류 2, quote 11/13 통과)
- 2026-11-28 공통: claude_headless.call()을 Anthropic API(CLAUDE_API_KEY)로 전환, 헤드리스는 call_headless()로 보존 (백업 archive/claude_headless_cli_2026-11-28.py)
- 2026-11-28 RAG: 리랭킹 retrieve() 추가, rerank_compare.html (3전략 시간·Top-5 순위 변화·리랭커 1위 점수 분포)
- RAG: BM25(kiwipiepy) + RRF 하이브리드 검색, 테스트 질문 10개 3방식 비교 HTML. 질문 정리 Q8~Q13·실습 4 추가.
- RAG: chunks.jsonl → Chroma(policy, cosine, e5-small) + vector_search + 로컬 서버 검색 데모. 질문 정리에 실습 3·Q7(임베딩 좌표) 추가.
- RAG: 36~45쪽 Docling 파싱, p038 청킹 3방식 비교 HTML, 36~45쪽 chunks.jsonl(66개). 질문 정리 Desktop/심화/2주차/RAG_질문정리.md.
- RAG: PDF 파서 3개 비교 스크립트·HTML (policy.pdf 10쪽). venv에 torch(CPU)·pymupdf4llm·docling·markitdown 설치.
- bug_triage 보류(킵): 규칙서 v1 설명까지, 라벨링 시작 전. 새 프로젝트 RAG 수업 시작 (1주차와 별개).
- 작업 방식 변경 (DESIGN §18): 정답은 Claude가 규칙서대로 300건(사용자 46건 포함 다시 맞춤), 사용자는 기법 조합·기준 순서·실행 구조·점수 비중만. 규칙서 v1 작성.

## 2026-11-27
- 폴더 정리 (프로젝트별 backend/frontend): bug_triage·it_chat 나눔, 옛 실습 파일 → legacy/. 공용 모듈은 루트 유지 (game_ops가 import). import 경로 수정, 로컬 import 검사 통과.
- v19·v20 2번씩 추가: 3번 평균 v18 95.1 / v19 94.2 / v20 95.5 (흔들림 안). 정답-기준 어긋남 의심 #518·#812 발견.
- 13건 B 결정(기준대로 버그) 반영, 재채점: v18 3번 평균 95.1% (완전 93.1%). v19·v20 2번씩 추가 실행 시작.
- 17건 재검수 받음: 하나짜리 4건 반영, 버그+문의 13건 확인 대기. 두 경우로 다시 채점 (v18 91.7% / 96.0%).
- v19~v21 1번씩: 84~85%로 v18과 같음 (문의→버그 17건 그대로). 재검수 대기.
- 가 결정: 17건 재검수 페이지 게시, v19(Few-shot)·v20(Grounding)·v21(CoT) 조합 실행 시작.
- v18 3번: 부분 84.6% / 완전 82.7%. 버그 쪽 12건 고쳐졌지만 문의 17건이 버그로 넘어감 (기준 ②와 옛 정답 충돌).
- #369 정답 문의→버그 (기준 ②).
- 기준 ①② 채택(버그/문의 기본 규칙 변경), v18 작성·실행. v16·v17의 '정확히 하나만' 충돌 문장 발견·수정.
- v17 3번: 부분 89.2% / 완전 86.0%, 두 개 붙인 글 9~10건(정답 6). 남은 오답에서 기준 다듬기 후보 2개 도출.
- 두 개 붙이는 기준 확정(별개 질문일 때만), 정답 5건 버그로 조정, v17 실행 시작.
- v16 다중 라벨 3번: 부분 89.6% / 완전 81.3%, 모델이 두 개를 3배 붙임. 기준 문장과 정답 판단 불일치 확인.
- 28건 다중 라벨 검수 반영 (gold_overrides types). v16(다중 라벨 출력) 작성·3번 실행 시작.
- 다중 라벨 채점(부분 점수 대표 + 완전 일치) 코드 반영. 28건 다중 라벨 검수 페이지 발행.
- 분류를 다중 라벨로 바꾸기로 결정 (DESIGN §17).
- 학습 노트에 '모든 버전 공통 기본 지시문(v1)' 추가 (사용자: 기본 기준은 적용 안 된 건가).
- 기법 학습 노트 발행 (분류 7개 + 완성도 5개 기법, 기법마다 답이 바뀐 실제 글 3건 + 배울 점). 사용자: % 표만으로는 공부가 안 된다.
- 완성도 기법 v11~v15 + 상위 2개 재실행: v11 Task·Constraints 3번 평균 57.1%로 선택 (전체 75.2%).
- 기법 고르는 규칙·한 번에 방식만으로 결정. 분류 v9 확정. 완성도 기법 v11~v15 시작.
- v9 반복 측정: 평균 91.1% (두 방식). 고정 오답 7건 정리.
- 분류 목표 95%로 정함. v9 반복 측정(r2·r3) 시작, run_v1.py에 --tag 추가.
- 섞기 결과: v9(v3+루브릭) 분류 91.3/90.7%로 최고. 완성도 베이스라인 정확 13~20%.
- 전체 점수(태스크 평균)·정보 완성도(모델) 코드 연결. 섞기 실험 v8~v10 시작.
- 분류 기법별 실험 완료 (v1r, v2~v7 × 한 번에·따로 13회): 84.7~89.3%, 흔들림 2.7%p 안. 결과 DESIGN §12.
- 13건 정답 결정 반영: #8·#336·#799 버그, 10건 문의 유지. `gold_overrides.json` + `run_v1.py --rescore` 추가, v1 가·나 다시 채점 (분류 88.0% / 86.0%).
- v2 첫 기법 = 루브릭으로 결정, `prompts/v2_*.md` 복사본 준비.
- 역할 변경(기법은 사용자, 빈칸은 Claude). v2 분류 루브릭 작성, 3건 시험 통과, 150건 실행 시작.
- v2 결과: 한 번에 85.3% / 따로 88.7%. 같은 조건 재실행 흔들림 27% 확인 (우선순위 51건 중 14건).
- 기법별 실험 준비: v3 Task·Constraints / v4 Few-shot / v5 Grounding / v6 CoT / v7 Decomposition + v1r 재실행, run_v1.py에 추가 칸·2단계 분류 지원.
- 정보 완성도 = 모델이 매김, '전체' 점수 두기로 결정. `prompts/v1_완성도.md` 초안 작성 (코드 연결은 실험 뒤).

## 2026-11-26
- 데일리 로그 표 깨짐 방지: 표가 든 제출을 막는 PreToolUse hook(`.claude/hooks/daily_log_check.py`) + CLAUDE.md 규칙.
- 상태 파일 하네스 도입: CLAUDE.md 규칙 + SPEC/STATE/HISTORY + STATE 갱신 확인용 Stop hook (`.claude/hooks/state_check.py`).
- 취몽 데일리 로그 MCP 설치(fde 프로젝트 범위)와 첫 데일리 로그 등록. 취몽 화면이 마크다운 표를 못 그려서 웹에서 직접 고치기로 함.
- bug_triage 베이스라인 v1: 한 장 86.0% vs 나눠 호출 84.0%. 문의→버그 13건이 규칙의 경계 문제로 드러남.
- 실험 기록 자동화(`experiment_log.py` → `실험기록.md`): 직전 대비 ▲▼, 바꾼 것, 지시문 diff.
- 지시문 v1: 기준은 DESIGN.md 문장을 그대로 옮기고, 사용자는 기법을 정하기로 함. 실험 방식은 가(한 장)/나(따로)/다(중간).
- 평가셋 300건(버그 108/문의 108/개선 79/기타 5), Haiku 초안, 자동 정답(정보 완성도·연결된 이슈), 검수 페이지 게시.
- bug_triage 기준 확정(분류 규칙, 추출 칸, 정보 완성도 방법 B, 우선순위 1~4, 이슈 DB 조회 규칙). Yona 이슈 745건·댓글·릴리스 수집.
- 1주차 처음부터 다시 하기로 결정 (기본+심화, 사용자가 결정·프롬프트 직접 작성).
- game_ops 실무 대비 보완 (구조 유지): 운영자 로그인, 재시작 복구, 우선순위 SQL 정렬·페이지, 접수 횟수 제한, 로깅, GAME_TODAY/GAME_DB_PATH.
- Desktop/심화/1주차 폴더 정리.

## 2026-11-25
- 1주차 발표 (로스트아크 신고 검토 서비스). 피드백: 숫자 불일치, 기법 선택 이유 없음.
- 모든 Claude 호출을 헤드리스(`claude -p`)로 전환. 최종 조합 test 200 1회 측정 core 91.0%.
