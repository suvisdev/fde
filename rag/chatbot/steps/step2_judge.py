"""챗봇 2단계: 1단계 검색 결과에 '1위 판정'을 붙인다.

1위 판정의 역할: 두 리랭커가 고른 1위가 서로 다를 때만, Haiku가 두 문단을 읽고 답이 직접 적힌 쪽을 1위로 올린다.
(대회 c1 방식. 두 리랭커의 1위가 같으면 건드리지 않는다 — 합의한 1위를 뒤집으면 손해였음.)
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\steps\\step2_judge.py "질문"
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "rag" / "mine"))
import pipeline as P  # noqa: E402
from claude_headless import call  # noqa: E402

SYSTEM = """보험 약관 검색 결과를 검수한다. 질문과 약관 문단 두 개(A, B)가 주어진다. 문단 맨 앞 [ ] 안은 문단이 속한 구간과 조항 제목이다.
질문에 대한 답이 직접 적혀 있는 문단을 하나 고른다.

- 답의 핵심(조건·숫자·기간·결과)이 그 문단에 글자로 적혀 있어야 한다. 주제만 비슷하거나 다른 조항을 보라고만 하면 답이 아니다.
- 질문이 특정 특약을 가리키면 그 특약의 문단이어야 한다.
- 두 문단 모두 답이 적혀 있으면 질문에 더 직접 답하는 쪽(질문이 묻는 조건과 같은 조건을 다루는 쪽)을 고른다.
- 어느 쪽에도 답이 없으면 choice는 "none".
- quote에는 고른 문단에서 답의 근거가 되는 부분을 글자 그대로 옮긴다 (한두 문장, 고치거나 줄이지 않는다). none이면 빈 문자열."""
SCHEMA = {"type": "object", "properties": {"choice": {"type": "string", "enum": ["A", "B", "none"]}, "quote": {"type": "string"}},
          "required": ["choice", "quote"], "additionalProperties": False}

squash = lambda t: re.sub(r"[\s\W_]", "", t)   # 공백·문장부호를 지우고 비교 (인용이 정말 그 문단에 있는지 확인용)


def judge(r, q, ia, ib):
    """Haiku가 청크 ia(A)·ib(B)를 읽고 고른다. 반환: (이긴 청크 번호 또는 None, 근거 문장)."""
    head = lambda i: f"[{r.chunks[i]['section']} > {r.chunks[i]['title']}]"
    user = f"질문: {q}\n\n문단 A {head(ia)}\n{r.chunks[ia]['text']}\n\n문단 B {head(ib)}\n{r.chunks[ib]['text']}"
    ans = call(SYSTEM, user, schema=SCHEMA).structured or {"choice": "none", "quote": ""}
    if ans["choice"] not in ("A", "B") or not ans["quote"]:
        return None, ""
    win = ia if ans["choice"] == "A" else ib
    if squash(ans["quote"]) not in squash(r.chunks[win]["text"]):   # 지어낸 인용이면 판정을 버린다
        return None, ans["quote"]
    return win, ans["quote"]


def search(r, q, k=5, log=print):
    """r68 검색 + 1위 판정. 반환: 청크 k개."""
    idx = [i for i, _ in r.rider_filter(q, r.index.hybrid(q))[:P.RR_N]]
    ranked = r.rerank(q, idx)
    cs = [r.chunks[i] for i in idx]
    tops = [idx[max(range(len(idx)), key=lambda n: sc[n])] for sc in (rr.scores(q, cs) for rr in r.rerankers)]
    name = lambda i: f"[{r.chunks[i]['section']}] {r.chunks[i]['title']}"
    if tops[0] == tops[1]:
        log(f"판정 안 함: 두 리랭커의 1위가 같음 → {name(tops[0])}")
    else:
        log(f"리랭커 1위가 갈림\n  한국어 리랭커: {name(tops[0])}\n  bge 리랭커:   {name(tops[1])}")
        win, quote = judge(r, q, tops[0], tops[1])
        if win is None:
            log("  Haiku: 고르지 못함 → 원래 순서 그대로")
        else:
            lose = tops[1] if win == tops[0] else tops[0]
            sc = dict(ranked)
            ranked = [(win, sc[win]), (lose, sc[lose])] + [t for t in ranked if t[0] not in (win, lose)]
            log(f"  Haiku가 고른 쪽: {name(win)}\n  근거 문장: {quote}")
    return [r.chunks[i] for i, _ in r.dedup(ranked, k)]


if __name__ == "__main__":
    q = sys.argv[1] if len(sys.argv) > 1 else "보철 특약이 보험료를 못 내서 해지됐는데 다시 살릴 수 있나요?"
    r = P.Retriever("pick")
    print(f"\n질문: {q}\n")
    for n, c in enumerate(search(r, q), 1):
        print(f"{n}위  [{c['section']}] {c['title']}  (p.{c['page']})")
        print(f"     {c['text'].replace(chr(10), ' ')[:160]}…\n")
