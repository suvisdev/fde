"""한 턴의 순서 (고정): 뒷질문 바꾸기 → 검색·리랭커 → 1위 판정 → 답변.

라우터(약관 밖·인사 거르기)를 넣는다면 turn() 맨 앞, 뒷질문 바꾸기 전이 자리다.

12-03 시험 후 뺀 것 (사용자 결정): 판정을 답 쓸 때 같이(m8, 섞어 쓰기로 결론이 뒤집힌 턴 나옴) · 미리 검색(m9, 쓴 턴 0/28).
"""
import time
from dataclasses import dataclass

from app.core import answer, judge, rewrite
from app.core.domain import TurnResult
from app.core.ports import LLM, SearchEngine, SessionStore, TurnLog


@dataclass
class ChatService:
    llm: LLM
    search: SearchEngine
    sessions: SessionStore
    log: TurnLog
    k: int = 5                 # 답변에 넘길 근거 카드 수
    tie_break: bool = True     # 리랭커 1위가 갈릴 때 LLM 판정 (끄면 리랭커 순서 그대로). 사용자 결정 12-03: 켬

    def turn(self, session_id: str | None, q: str, on_event=None) -> TurnResult:
        """on_event(종류, 글)을 주면 진행 상황('status')과 답 글자('delta')를 나오는 대로 알린다 (스트리밍)."""
        emit = on_event or (lambda kind, text: None)
        sid, history = self.sessions.history(session_id)
        steps = []
        t0 = time.time()
        if history:
            emit("status", "앞 대화를 보고 질문을 정리하는 중…")
        sq = rewrite.standalone(self.llm, history, q)
        if sq != q:
            steps.append(f"검색에 넣은 질문: {sq}")
        t1 = time.time()
        emit("status", "약관에서 근거를 찾는 중…")
        ranking = self.search.rank(sq)
        ranked = judge.break_tie(self.llm, sq, ranking, steps.append) if self.tie_break else ranking.ranked
        evidence = self.search.dedup(ranked, self.k)
        t2 = time.time()
        emit("status", "답을 쓰는 중…")
        out = answer.write(self.llm, sq, evidence, on_answer=(lambda s: emit("delta", s)) if on_event else None)
        t3 = time.time()
        history.append((q, out["answer"]))
        result = TurnResult(session_id=sid, question=q, search_question=sq, found=out["found"], answer=out["answer"],
                            used=out["used"], evidence=evidence, steps=steps,
                            times={"질문 바꾸기": t1 - t0, "검색+판정": t2 - t1, "답변": t3 - t2})
        self.log.write(result)
        return result
