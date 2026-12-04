"""포트: 핵심이 바깥에 바라는 일. 실제 구현(어댑터)은 adapters/에 있고 main.py에서 끼운다."""
from typing import Protocol

from app.core.domain import Ranking, Scored, Card


class LLM(Protocol):
    def json(self, system: str, user: str, schema: dict, on_text=None) -> dict | None:
        """구조화 출력. 실패하면 None. on_text를 주면 출력 글자 조각이 올 때마다 부른다 (스트리밍)."""


class SearchEngine(Protocol):
    def rank(self, q: str) -> Ranking:
        """후보를 건져 리랭커로 순위를 매긴다."""

    def dedup(self, ranked: list[Scored], k: int) -> list[Card]:
        """거의 같은 카드를 빼고 위에서 k장."""


class SessionStore(Protocol):
    def history(self, session_id: str | None) -> tuple[str, list[tuple[str, str]]]:
        """(세션 id, 앞 대화 [(질문, 답변), ...]). 없는 id면 새 세션을 만든다. 돌려준 목록에 덧붙이면 저장된다."""


class TurnLog(Protocol):
    def write(self, result) -> None:
        """한 턴 기록 (약점 찾기·평가용)."""
