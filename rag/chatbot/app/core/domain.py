"""챗봇 핵심이 다루는 데이터. 바깥(모델·API·웹)을 모른다."""
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Card:
    """약관 카드(청크) 한 장."""
    id: int
    section: str      # 구간: 주계약, ○○특약, 약관 요약서 ...
    title: str        # 조항 제목
    page: int
    text: str

    @property
    def name(self):
        return f"[{self.section}] {self.title}"


Scored = tuple[Card, float]


@dataclass
class Ranking:
    """검색 + 리랭커 결과. ranked = 합친 순위, tops = 리랭커마다 (이름, 그 리랭커의 1위)."""
    ranked: list[Scored]
    tops: list[tuple[str, Card]]


@dataclass
class TurnResult:
    session_id: str
    question: str
    search_question: str
    found: bool
    answer: str
    used: list[int]                     # 답에 쓴 근거 번호 (1부터)
    evidence: list[Card]
    steps: list[str] = field(default_factory=list)       # 화면의 '찾은 과정'
    times: dict[str, float] = field(default_factory=dict)
