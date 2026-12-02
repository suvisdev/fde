# fde — LLM 과제 모음 (프롬프트 기법 · RAG)

수업 과제로 만든 프로젝트들입니다. 프로젝트마다 `backend/`(파이썬 코드·평가)와 `frontend/`(HTML 화면)로 나뉩니다.

| 폴더 | 내용 |
|---|---|
| `game_ops/` | 1주차 과제. 게임 유저 신고를 분류 → 추출 → 조회·채점 → 요약 검증하는 서비스. 설명은 `game_ops/README.md` |
| `bug_triage/` | 1주차 과제 다시 하기. 실제 GitHub 이슈(`yona-projects/yona`)로 버그 제보를 분류·추출·스코어링. 설계는 `bug_triage/DESIGN.md`, 실험 숫자는 `bug_triage/실험기록.md` |
| `rag/` | 2주차 과제. 보험 약관 PDF에서 질문의 근거 문단 Top-5를 찾는 검색(대회, MRR@5)과 약관 챗봇 |
| `rag/mine/` | 검색 파이프라인 (파싱 → 청킹 → BM25+bge-m3 하이브리드 → 특약 필터 → 리랭커 → 중복 제거). 실험 기록은 `rag/mine/RUNLOG.md` |
| `rag/best/` | 위 파이프라인에 제출 문단 500자 채우기를 더한 버전, 리랭커 미세조정 스크립트 |
| `rag/contest/`, `rag/chatbot/` | 첫 대회 버전과 약관 챗봇. 각 폴더의 `README.md` 참고 |
| `it_chat/` | 사내 IT 문의 챗봇 실습 |
| `advanced/` | 심화 과제 (HelpSteer2 등) |
| `legacy/`, `archive/` | 예전 실습 파일과 이전 버전 |

## 실행 방법

Windows, Python 가상환경 기준입니다.

```
python -m venv venv
venv\Scripts\pip install -r requirements.txt
copy .env.example .env        # 그다음 .env에 API 키를 채운다
```

- LLM 호출은 전부 루트의 `claude_headless.py`의 `call()`을 거칩니다 (Anthropic API, `.env`의 `CLAUDE_API_KEY`).
- `requirements.txt`의 torch는 CUDA 12.6용입니다. GPU가 없으면 CPU용 torch로 바꿔 설치합니다.
- 실행은 저장소 루트에서 합니다. 한글 출력이 깨지면 `-X utf8`을 붙입니다.

```
venv\Scripts\python.exe -X utf8 rag\mine\run.py r68              # 검색 실험 한 번 (dev 시험지)
venv\Scripts\python.exe -X utf8 rag\best\best.py eval b3 all     # dev / holdout / stress 측정
venv\Scripts\python.exe -X utf8 rag\best\best.py submit b3       # 대회 제출 파일 만들기
venv\Scripts\python.exe -X utf8 bug_triage\backend\run_v1.py     # 버그 제보 분류 실행·채점
```

## 저장소에 없는 것 (직접 받아야 함)

비밀 값, 대회·수업에서 받은 원본, 다시 만들 수 있는 큰 파일은 올리지 않았습니다 (`.gitignore`).

- **API 키**: `.env.example`을 `.env`로 복사해 채웁니다.
- **RAG 대회 자료** (약관 `policy.pdf`, `submission_template.json`): 대회 페이지에서 받아 `rag/contest/`에 둡니다. 약관을 풀어 놓은 파일(`pages*.json`, 청크, 문항별 결과, 제출 파일)도 올리지 않았고, `rag/mine/parse.py`부터 다시 실행하면 만들어집니다.
- **HelpSteer2 데이터**: Hugging Face `nvidia/HelpSteer2`에서 받아 `advanced/helpsteer2/data/`에 둡니다.
- **모델·캐시**: 임베딩·리랭커 모델은 처음 실행할 때 Hugging Face에서 내려받고, 점수 캐시(`cache/`)는 실행하면 다시 쌓입니다.
