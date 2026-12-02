# 보험 약관 RAG 대회 (2주차 메인 과제)

질문 250개에 대해 약관 PDF에서 근거 문단 Top-5를 찾아 `submission.json`으로 낸다. 채점은 MRR@5 (보조 Hit@1·Hit@5).
사이트: https://rag-contest.asmr-cove.workers.dev. 하루 5회까지 제출할 수 있고, 제출은 사용자가 직접 올린다.

## 실행
```
venv\Scripts\python.exe -X utf8 rag\contest\rag2.py --list                       설정 목록
venv\Scripts\python.exe -X utf8 rag\contest\rag2.py r09_dedup                    자체 dev 180문항 채점
venv\Scripts\python.exe -X utf8 rag\contest\rag2.py r09_dedup --split holdout    holdout 70문항 (최종 후보만)
venv\Scripts\python.exe -X utf8 rag\contest\rag2.py r09_dedup --submit           채점 후 submissions/r09_dedup.json 생성 + 형식 검사
venv\Scripts\python.exe -X utf8 rag\contest\make_runlog.py                       runs/log.jsonl → RUNLOG.md
```
- 처음 실행할 때는 PDF 파싱을 `pages.json`에서 읽는다. 없으면 `baseline.py`가 만들고, 이 단계가 약 640초 걸린다.
- 임베딩, 리랭크 점수, HyDE 재작성은 `cache/`에 쌓는다. 같은 설정을 다시 돌리면 계산 없이 같은 결과가 나온다.
- 리랭커는 CPU에서 질문당 약 58초 걸린다 (후보 30개). 캐시가 없는 250문항을 제출용으로 돌리면 약 4시간이 든다.

## 최종 파이프라인 (r09_dedup)
| 단계 | 설정 |
|---|---|
| 파싱 | pymupdf4llm (OCR 끔), 쪽별 텍스트를 `pages.json`에 캐시 |
| 정제 | 쪽 머리말·꼬리말, 문서번호, `- n -`, 표 구분선, 마크다운 기호, 목차 7~9쪽 제거 (`corpus.clean_page`) |
| 섹션 | 9쪽 목차로 쪽 → 섹션 지도 작성 (주계약, 특약 8개, 별첨 법 조문·분류표) |
| 청킹 | 섹션 안에서 제n조·관·부표·표 머리마다 자름. 500자를 넘으면 재귀 분할(500/100), 150자 미만은 이웃과 병합 → 664청크 |
| 색인 문장 | `[섹션] 조항` 머리말 + 본문. 머리말은 검색에만 쓰고, 제출 문단에는 원문만 넣음 |
| 검색 | bge-m3 코사인(numpy 전수) Top-20 + BM25(kiwipiepy 내용어) Top-20 → RRF k=60 |
| 특약 필터 | 질문에 특약 이름이 있으면 그 특약 청크만 검색 (띄어쓰기 무시, 가장 긴 이름) |
| 리랭크 | BAAI/bge-reranker-v2-m3 CrossEncoder, RRF 상위 30개, max_length 512 |
| 중복 제거 | bigram Jaccard > 0.8이면 아래 순위를 버림 |
| 출력 | Top-5 문단 (500자 이하) |

LLM은 쓰지 않는다. r10·r11 HyDE에만 claude-haiku-5-5를 쓴다.

## 자체 평가셋 (`evalset.json`)
- `make_evalset.py`: 정제한 쪽에서 700자 창을 무작위로 뽑는다 (seed 20261128, 별첨 법 조문은 가중치 0.4). Haiku가 이 창에서 질문, 답, 근거 원문을 만든다. 질문 유형은 일상, 특약지정, 숫자, 조건, 분류표 5가지다. 근거가 원문에 글자 그대로(공백 무시) 없으면 버린다. 230문항, $0.111.
- `make_evalset_tables.py`: 분류표 질문 20개를 더한다 ($0.020). 합계 dev 180 / holdout 70.
- 채점(`corpus.is_hit`)은 대회 규칙을 그대로 옮겼다. 근거 bigram의 70% 이상을 담은 문단이 정답이고, 특약을 지정한 질문은 그 특약 조항만 인정한다. 사이트 설명대로 NFKC 정규화 후 공백·문장부호를 지우고 비교하며, 문단은 500자까지만 본다 (11-29에 사이트 채점 설명을 보고 맞춤, 이전 공백만 지우던 채점과 차이 ±0.006).
- 보정 확인: 자체 dev의 Baseline이 0.598, 사이트 공식 Baseline이 0.5321이다. 자체 셋이 조금 쉽지만 순위를 비교하는 데는 쓸 수 있다고 본다.
- 손으로 근거를 찾거나 답을 하드코딩하지 않는다. 모든 결과는 위 명령으로 다시 만들 수 있다.

## 결과
`RUNLOG.md` (설정별 점수 표)와 `runs/<설정>_<split>.json` (문항별 순위, Top-5)을 본다.

## 파일
- `corpus.py`: 섹션 지도, 정제, 청킹, 채점 함수 (챗봇도 이 파일을 씀)
- `rag2.py`: 설정(CONFIGS), 색인, 검색, 채점, 제출 파일 생성
- `baseline.py`: 공식 Baseline 재현과 `validate()` 형식 검사
- `make_evalset.py`, `make_evalset_tables.py`, `evalset.json`: 자체 평가셋
- `make_runlog.py` → `RUNLOG.md`
- `submissions/`: 제출 후보와 `_check.json` (문항별 Top-5와 쪽·조항, 눈으로 확인하는 용도)
