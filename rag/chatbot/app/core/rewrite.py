"""뒷질문 바꾸기의 역할: "그럼 그건요?"를 앞 대화를 보고 혼자서도 뜻이 통하는 질문으로 바꿔 검색에 넘긴다.

첫 질문은 바꿀 것이 없으므로 LLM을 부르지 않는다 (속도).
"""
from app.core.ports import LLM

SYSTEM = """치아보험 약관 상담 대화에서, 고객의 마지막 질문을 약관 검색에 넣을 수 있게 혼자서도 뜻이 통하는 한 문장 질문으로 다시 쓴다.

- 앞 대화를 보고 '그건', '그럼', '거기', '이 경우'가 가리키는 것(특약 이름, 치료 종류, 상황)을 채워 넣는다.
- 고객이 앞에서 말한 조건(가입한 지 얼마, 어느 특약, 원인이 질병인지 사고인지)이 마지막 질문에도 이어지면 함께 적는다.
- 마지막 질문이 앞 대화와 상관없는 새 주제이거나 이미 혼자서 뜻이 통하면 고치지 않고 그대로 돌려준다.
- 뜻을 바꾸거나 답을 덧붙이지 않는다. 고객의 낱말을 그대로 쓴다."""
SCHEMA = {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"], "additionalProperties": False}
KEEP = 3   # 앞 대화는 최근 3턴만 본다


def standalone(llm: LLM, history: list[tuple[str, str]], q: str) -> str:
    if not history:
        return q
    talk = "\n".join(f"고객: {a}\n챗봇: {b}" for a, b in history[-KEEP:])
    return (llm.json(SYSTEM, f"앞 대화:\n{talk}\n\n마지막 질문: {q}", SCHEMA) or {}).get("question") or q
