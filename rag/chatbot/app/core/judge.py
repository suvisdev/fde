"""1위 판정의 역할: 두 리랭커의 1위가 다를 때만, LLM이 두 카드를 나란히 읽고(쌍 비교) 답이 직접 적힌 쪽을 1위로 올린다.

두 리랭커의 1위가 같으면 건드리지 않는다 (대회에서 합의한 1위를 뒤집으면 손해였음, c2).
"""
import re

from app.core.domain import Card, Ranking, Scored
from app.core.ports import LLM

SYSTEM = """보험 약관 검색 결과를 검수한다. 질문과 약관 문단 두 개(A, B)가 주어진다. 문단 맨 앞 [ ] 안은 문단이 속한 구간과 조항 제목이다.
질문에 대한 답이 직접 적혀 있는 문단을 하나 고른다.

- 답의 핵심(조건·숫자·기간·결과)이 그 문단에 글자로 적혀 있어야 한다. 주제만 비슷하거나 다른 조항을 보라고만 하면 답이 아니다.
- 질문이 특정 특약을 가리키면 그 특약의 문단이어야 한다.
- 두 문단 모두 답이 적혀 있으면 질문에 더 직접 답하는 쪽(질문이 묻는 조건과 같은 조건을 다루는 쪽)을 고른다.
- 어느 쪽에도 답이 없으면 choice는 "none".
- quote에는 고른 문단에서 답의 근거가 되는 부분을 글자 그대로 옮긴다 (한두 문장, 고치거나 줄이지 않는다). none이면 빈 문자열."""
SCHEMA = {"type": "object", "properties": {"choice": {"type": "string", "enum": ["A", "B", "none"]}, "quote": {"type": "string"}},
          "required": ["choice", "quote"], "additionalProperties": False}


def _squash(t):
    return re.sub(r"[\s\W_]", "", t)   # 공백·문장부호를 지우고 비교 (인용이 정말 그 카드에 있는지)


def pick(llm: LLM, q: str, a: Card, b: Card) -> tuple[Card | None, str]:
    """LLM이 a(A)·b(B) 중 고른다. 인용이 고른 카드에 글자 그대로 없으면(지어낸 인용) 판정을 버린다."""
    user = f"질문: {q}\n\n문단 A [{a.section} > {a.title}]\n{a.text}\n\n문단 B [{b.section} > {b.title}]\n{b.text}"
    ans = llm.json(SYSTEM, user, SCHEMA) or {"choice": "none", "quote": ""}
    if ans["choice"] not in ("A", "B") or not ans["quote"]:
        return None, ""
    win = a if ans["choice"] == "A" else b
    if _squash(ans["quote"]) not in _squash(win.text):
        return None, ans["quote"]
    return win, ans["quote"]


def break_tie(llm: LLM, q: str, ranking: Ranking, log) -> list[Scored]:
    """리랭커 1위가 갈리면 판정해서 이긴 카드·진 카드를 1·2위로. 반환: 새 순위."""
    (la, a), (lb, b) = ranking.tops[:2]
    if a.id == b.id:
        log(f"판정 안 함: 두 리랭커의 1위가 같음 → {a.name}")
        return ranking.ranked
    log(f"리랭커 1위가 갈림\n  {la}: {a.name}\n  {lb}: {b.name}")
    win, quote = pick(llm, q, a, b)
    if win is None:
        log("  Haiku: 고르지 못함 → 원래 순서 그대로")
        return ranking.ranked
    lose = b if win.id == a.id else a
    score = {c.id: s for c, s in ranking.ranked}
    log(f"  Haiku가 고른 쪽: {win.name}\n  근거 문장: {quote}")
    return [(win, score[win.id]), (lose, score[lose.id])] + [t for t in ranking.ranked if t[0].id not in (win.id, lose.id)]
