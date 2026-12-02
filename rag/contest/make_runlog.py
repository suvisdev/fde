"""runs/log.jsonl → RUNLOG.md (Run log 표). 같은 설정·split을 여러 번 돌렸으면 마지막 것을 쓴다.
리더보드 점수는 사용자가 사이트에 올린 뒤 LEADERBOARD에 적는다 (코드로 제출하지 않음).
실행: venv\\Scripts\\python.exe -X utf8 rag\\contest\\make_runlog.py
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHANGE = {  # 이전 행 대비 바꾼 것 하나
    "r00_baseline": "공식 Baseline 재현: pymupdf4llm → Recursive 500/100 → e5-small 벡터 Top-5",
    "r01_clean": "+ 노이즈 제거 (쪽 머리말·꼬리말, 문서번호, '- n -', 표 선, 목차 7~9쪽)",
    "r02_section": "+ 섹션(주계약·특약·별첨) 경계를 넘지 않게 청킹",
    "r03_clause": "+ 조항 단위 청킹 (제n조·관·표 머리 → 500자 넘으면 재귀 분할, 150자 미만 병합)",
    "r04_prefix": "+ 색인 문장 앞에 '[섹션] 조항' 머리말 (제출 문단은 원문 그대로)",
    "r05_hybrid": "+ BM25(kiwipiepy 내용어) 하이브리드, RRF k=60",
    "r06_rider": "+ 질문에 특약 이름이 있으면 그 특약 청크만 검색",
    "r07_bge_m3": "임베딩 e5-small → BAAI/bge-m3",
    "r08_rerank": "+ 리랭커 BAAI/bge-reranker-v2-m3 (RRF 상위 30개 재정렬)",
    "r09_dedup": "+ 거의 같은 청크 제거 (bigram Jaccard > 0.8)",
    "r10_hyde": "r07 + HyDE (Haiku가 쓴 가상 조항으로 한 번 더 검색해 RRF, 리랭커 없음)",
    "r11_hyde_rerank": "r10 + 리랭커",
}
LEADERBOARD = {  # 사이트 점수 (MRR@5, Hit@1, Hit@5) — 사용자가 제출 후 기입
    "official_baseline": (0.5321, None, None),
    "r09_dedup": (0.8689, 0.8200, 0.9400),  # 2026-12-01 12:45 제출
}


def main():
    last, first_sec = {}, {}
    for line in (HERE / "runs" / "log.jsonl").read_text(encoding="utf-8").splitlines():
        d = json.loads(line)
        last[(d["run"], d["split"])] = d   # 점수는 마지막 실행 (11-29 채점을 사이트 방식으로 맞춘 뒤)
        if d["split"] == "dev":
            first_sec[d["run"]] = max(first_sec.get(d["run"], 0), d["sec_per_query"])   # 시간은 캐시 없던 첫 실행
    out = ["# Run log (대회: 보험 약관 RAG)", "",
           "자체 평가셋 = Haiku가 약관 원문에서 만든 질문 250개 (dev 180 / holdout 70, 근거는 원문에 글자 그대로 있는지 코드로 확인).",
           "채점은 대회 규칙을 그대로 옮김: NFKC 정규화 → 공백·문장부호 제거 → 근거 bigram 70% 이상을 담은 문단(500자까지)이 정답, 특약 지정 질문은 그 특약 조항만 인정.", "초/질문은 캐시가 없던 첫 실행 기준.", "",
           "| Run | 바꾼 것 (한 번에 하나) | dev MRR@5 | Hit@1 | Hit@5 | 분류표 MRR | 초/질문 | 리더보드 MRR@5 |",
           "|---|---|---|---|---|---|---|---|",
           f"| run01 | 사이트 공식 Baseline | - | - | - | - | - | {LEADERBOARD['official_baseline'][0]} |"]
    for name, desc in CHANGE.items():
        d = last.get((name, "dev"))
        if not d:
            continue
        lb = LEADERBOARD.get(name, (None,))[0]
        out.append(f"| {name} | {desc} | {d['MRR@5']:.4f} | {d['Hit@1']:.3f} | {d['Hit@5']:.3f} | "
                   f"{d['by_type']['분류표']['MRR@5']:.3f} | {first_sec[name]} | {lb if lb is not None else ''} |")
    hold = [(k[0], d) for k, d in last.items() if k[1] == "holdout"]
    if hold:
        out += ["", "## holdout (70문항, 최종 후보만 한 번)", "", "| Run | MRR@5 | Hit@1 | Hit@5 |", "|---|---|---|---|"]
        out += [f"| {n} | {d['MRR@5']:.4f} | {d['Hit@1']:.3f} | {d['Hit@5']:.3f} |" for n, d in hold]
    (HERE / "RUNLOG.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print("\n".join(out))


if __name__ == "__main__":
    main()
