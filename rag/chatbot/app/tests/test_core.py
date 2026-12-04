"""핵심(app/core)을 가짜 어댑터로 돌려 본다 — GPU·API 없이 1초 안에 끝난다.

1) core가 바깥(모델·API·웹·pipeline)을 import하지 않는지 (헥사고날의 규칙)
2) 한 턴의 순서: 첫 질문은 질문 바꾸기 안 함 / 리랭커 1위가 같으면 판정 안 함 / 갈리면 판정 / 지어낸 인용은 버림 / 없는 근거 번호는 버림
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\app\\tests\\test_core.py
"""
import ast
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP.parent))

from app.adapters.storage import MemorySessions  # noqa: E402
from app.core import answer, judge, rewrite  # noqa: E402
from app.core.chat import ChatService  # noqa: E402
from app.core.domain import Card, Ranking  # noqa: E402

STDLIB = {"dataclasses", "re", "time", "typing"}


def test_core_imports_nothing_outside():
    for f in (APP / "core").glob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) else []
            for m in mods:
                assert m.split(".")[0] in STDLIB or m.startswith("app.core"), f"{f.name}가 바깥 모듈 {m}을 import함 — 포트로 받을 것"


A = Card(1, "주계약", "제13조 특약의 성립", 10, "회사는 특약의 청약을 받고 승낙합니다.")
B = Card(2, "보철치료보장특약A10", "제20조 특약의 부활", 20, "해지된 특약은 3년 이내에 부활을 청약할 수 있습니다.")
C = Card(3, "주계약", "제7조 보험금 청구", 30, "청구서와 신분증을 제출합니다.")


class FakeLLM:
    """프롬프트별로 정해 둔 답을 돌려주고, 불린 횟수를 센다."""
    def __init__(self, judge_reply=None, used=(1,)):
        self.calls = {"rewrite": 0, "judge": 0, "answer": 0}
        self.judge_reply, self.used = judge_reply, list(used)

    def json(self, system, user, schema, on_text=None):
        self.last_user = user
        if system == rewrite.SYSTEM:
            self.calls["rewrite"] += 1
            return {"question": "보철 특약 부활은 언제까지 청약하나요?"}
        if system == judge.SYSTEM:
            self.calls["judge"] += 1
            return self.judge_reply
        self.calls["answer"] += 1
        out = {"found": True, "answer": "3년 \"이내\"에\n청약할 수 있습니다 (제20조).", "used": self.used}
        if on_text:   # 실제 API처럼 JSON 글을 몇 글자씩 잘라 흘려보냄
            import json as _j
            raw = _j.dumps(out, ensure_ascii=False)
            for i in range(0, len(raw), 3):
                on_text(raw[i:i + 3])
        return out


class FakeSearch:
    def __init__(self, tops):
        self.tops = tops

    def rank(self, q):
        return Ranking(ranked=[(A, 0.9), (B, 0.8), (C, 0.1)], tops=[("한국어 리랭커", self.tops[0]), ("bge 리랭커", self.tops[1])])

    def dedup(self, ranked, k):
        return [c for c, _ in ranked][:k]


class NoLog:
    def write(self, result):
        self.last = result


def service(llm, tops):
    return ChatService(llm=llm, search=FakeSearch(tops), sessions=MemorySessions(), log=NoLog())


def test_first_turn_same_top_no_extra_calls():
    llm = FakeLLM(used=(1, 9))
    r = service(llm, (A, A)).turn(None, "보철 특약 해지됐는데 살릴 수 있나요?")
    assert llm.calls == {"rewrite": 0, "judge": 0, "answer": 1}
    assert r.evidence[0] == A and r.used == [1]             # 없는 근거 9번은 버림
    assert r.steps[0].startswith("판정 안 함")


def test_split_tops_judge_moves_winner_up():
    llm = FakeLLM(judge_reply={"choice": "B", "quote": "3년 이내에 부활을 청약할 수 있습니다"})
    r = service(llm, (A, B)).turn(None, "보철 특약 해지됐는데 살릴 수 있나요?")
    assert llm.calls["judge"] == 1
    assert [c.id for c in r.evidence] == [2, 1, 3]


def test_made_up_quote_is_ignored():
    llm = FakeLLM(judge_reply={"choice": "B", "quote": "언제든지 부활할 수 있습니다"})
    r = service(llm, (A, B)).turn(None, "보철 특약 해지됐는데 살릴 수 있나요?")
    assert [c.id for c in r.evidence] == [1, 2, 3]


def test_followup_is_rewritten_with_history():
    llm = FakeLLM()
    s = service(llm, (B, B))
    first = s.turn(None, "보철 특약 해지됐는데 살릴 수 있나요?")
    r = s.turn(first.session_id, "그럼 그건 언제까지요?")
    assert llm.calls["rewrite"] == 1 and r.search_question == "보철 특약 부활은 언제까지 청약하나요?"
    assert r.steps[0].startswith("검색에 넣은 질문")




def test_streaming_deltas_rebuild_the_answer():
    llm = FakeLLM()
    events = []
    r = service(llm, (A, A)).turn(None, "부활 되나요?", on_event=lambda k, t: events.append((k, t)))
    assert "".join(t for k, t in events if k == "delta") == r.answer
    assert any(k == "status" for k, _ in events)


if __name__ == "__main__":
    tests = [v for k, v in dict(globals()).items() if k.startswith("test_")]
    for t in tests:
        t()
        print(f"통과  {t.__name__}")
    print(f"{len(tests)}개 모두 통과")
