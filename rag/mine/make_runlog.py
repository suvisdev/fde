"""rag/mine 실험 기록표 만들기: runs/log.jsonl(측정할 때마다 쌓임) + 리더보드 점수 → RUNLOG.md.
숫자는 여기서만 관리한다 (STATE.md에는 현재 기준점과 기다리는 결정만).
실행: venv\\Scripts\\python.exe -X utf8 rag\\mine\\make_runlog.py
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 사이트 점수 (사용자가 올리고 알려 준 값): MRR@5, Hit@1, Hit@5, 제출 시각
LEADERBOARD = {
    "r29": (0.8237, 0.740, 0.936, "12-01 11:45"),
    "r36": (0.8980, 0.840, 0.976, "12-01 15:08"),
    "r37": (0.9032, 0.848, 0.980, "12-01 17:22"),
    "r51": (0.9012, 0.844, 0.980, "12-01 17:23"),
    "r61": (0.8907, 0.828, 0.976, "12-01 18:07"),
    "r68": (0.9213, 0.876, 0.984, "12-01 18:45"),
}
# 사용자가 확정한 단계별 선택 (날짜, 단계, 고른 것, 설정 이름)
DECISIONS = [
    ("12-01", "청킹", "재귀 + '## 제목' 앞 자르기 (500자, 겹침 100)", "r07"),
    ("12-01", "메타데이터", "[구간 이름] 꼬리표, 검색 글과 제출 문단 모두", "r10"),
    ("12-01", "벡터", "bge-m3, 꼬리표 포함 임베딩", "r12"),
    ("12-01", "하이브리드", "BM25 + 벡터 점수 합 0.5:0.5, 각 Top-50", "r18"),
    ("12-01", "특약 필터", "다른 특약 거르기 + 그 특약 +0.1", "r21"),
    ("12-01", "중복 제거", "글자 겹침 ≥0.6 AND 벡터 ≥0.85", "r29"),
    ("12-01", "청킹 보완", "제목만 있는 청크를 뒤 청크에 붙이기", "r32"),
    ("12-01", "리랭커", "bge-reranker-v2-m3 단독", "r36"),
    ("12-01", "리랭커", "한국어 리랭커 dragonkue/bge-reranker-v2-m3-ko", "r37"),
    ("12-01", "리랭커", "두 리랭커 모두 [구간 > 조항 제목]을 보고 채점, 질문마다 더 확신하는 쪽 (최종 후보)", "r68"),
]
REJECTED = "MMR r33~35 · 후보 30/50 r38~40 · 표 풀기 r41 · 그림 OCR r42·43 · 구역 가산점 r44~46 · 제목 강제 붙이기 r47 · 리랭커 점수 섞기 r48~50 · 특약 별칭 r51 · 동의어 r52·53 · 중복 제거 다시 맞추기 r54~57 · 요약서 감점 r58~61 (사이트에서 손해)"


def main():
    runs = {}
    for ln in (HERE / "runs" / "log.jsonl").read_text(encoding="utf-8").splitlines():
        o = json.loads(ln)
        runs.setdefault(o["run"], {"desc": o["desc"]})[o.get("split", "dev")] = o     # 같은 설정을 다시 재면 마지막 값
    f = lambda o: f"{o['mrr']:.3f} / {o['hit1']:.3f} / {o['hit5']:.3f}" if o else "-"
    out = ["# rag/mine 실험 기록표", "",
           "> `make_runlog.py`가 `runs/log.jsonl`에서 자동으로 만든다. 손으로 고치지 않는다.",
           "> 점수는 MRR@5 / Hit@1 / Hit@5. dev 180 · holdout 70 (`rag/contest/evalset.json`) · stress 99 (`evalset_stress.json`, 대회 말투 새 질문).", "",
           "## 리더보드 (사이트, 250문항)", "", "| 설정 | MRR@5 | Hit@1 | Hit@5 | 제출 | 내용 |", "|---|---|---|---|---|---|"]
    for k, (m, h1, h5, when) in LEADERBOARD.items():
        out.append(f"| {k} | {m:.4f} | {h1:.3f} | {h5:.3f} | {when} | {runs.get(k, {}).get('desc', '')} |")
    out += ["", "## 사용자가 확정한 선택", "", "| 날짜 | 단계 | 고른 것 | 설정 |", "|---|---|---|---|"]
    out += [f"| {d} | {s} | {w} | {r} |" for d, s, w, r in DECISIONS]
    out += ["", f"시도했지만 채택하지 않은 것: {REJECTED}", "",
            "## 전체 측정", "", "| 설정 | dev | holdout | stress | 청크 | 내용 |", "|---|---|---|---|---|---|"]
    for k in sorted(runs, key=lambda x: int(x[1:]) if x[1:].isdigit() else 999):
        r = runs[k]
        out.append(f"| {k} | {f(r.get('dev'))} | {f(r.get('holdout'))} | {f(r.get('stress'))} | {(r.get('dev') or r.get('holdout') or r.get('stress'))['chunks']} | {r['desc']} |")
    (HERE / "RUNLOG.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    print(HERE / "RUNLOG.md", len(runs), "설정")


if __name__ == "__main__":
    main()
