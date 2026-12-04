"""챗봇 4단계: 대화 이어가기.

대화 이어가기의 역할: "그럼 그건 언제까지요?" 같은 뒷질문을, 앞 대화를 보고 혼자서도 뜻이 통하는 질문으로 바꿔 검색에 넘긴다.
(검색은 대화를 모른다. 질문 한 줄만 보고 찾으므로, '그건'이 무엇인지 채워 줘야 한다.)
첫 질문은 바꿀 것이 없으므로 LLM을 부르지 않는다 (속도). 약관 용어로 번역하는 일은 아직 넣지 않았다.
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\steps\\step4_followup.py "질문1" "뒷질문2" ...   (한 대화로 이어서 묻는다)
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import step3_answer as S3  # noqa: E402
from claude_headless import call  # noqa: E402

SYSTEM = """치아보험 약관 상담 대화에서, 고객의 마지막 질문을 약관 검색에 넣을 수 있게 혼자서도 뜻이 통하는 한 문장 질문으로 다시 쓴다.

- 앞 대화를 보고 '그건', '그럼', '거기', '이 경우'가 가리키는 것(특약 이름, 치료 종류, 상황)을 채워 넣는다.
- 고객이 앞에서 말한 조건(가입한 지 얼마, 어느 특약, 원인이 질병인지 사고인지)이 마지막 질문에도 이어지면 함께 적는다.
- 마지막 질문이 앞 대화와 상관없는 새 주제이거나 이미 혼자서 뜻이 통하면 고치지 않고 그대로 돌려준다.
- 뜻을 바꾸거나 답을 덧붙이지 않는다. 고객의 낱말을 그대로 쓴다."""
SCHEMA = {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"], "additionalProperties": False}
KEEP = 3   # 앞 대화는 최근 3턴만 본다


def standalone(history, q):
    """history: [(질문, 답변), ...]. 반환: 검색에 넣을 질문."""
    if not history:
        return q
    talk = "\n".join(f"고객: {a}\n챗봇: {b}" for a, b in history[-KEEP:])
    r = call(SYSTEM, f"앞 대화:\n{talk}\n\n마지막 질문: {q}", schema=SCHEMA)
    return (r.structured or {}).get("question") or q


def turn(r, history, q, log=print):
    """한 턴: 질문 바꾸기 → 검색 → 1위 판정 → 답변. history에 이번 턴을 덧붙인다."""
    t0 = time.time()
    sq = standalone(history, q)
    t1 = time.time()
    if sq != q:
        log(f"검색에 넣은 질문: {sq}")
    out = S3.answer(r, sq, log=log)
    out["search_question"] = sq
    out["times"] = {"질문 바꾸기": t1 - t0, **out["times"]}
    history.append((q, out["answer"]))
    return out


if __name__ == "__main__":
    qs = sys.argv[1:] or ["보철 특약이 보험료를 못 내서 해지됐는데 다시 살릴 수 있나요?", "그럼 그건 언제까지 신청해야 돼요?", "그때 밀린 보험료는 어떻게 되나요?"]
    r = S3.load()
    hist = []
    for q in qs:
        print(f"\n{'=' * 70}\n고객: {q}")
        o = turn(r, hist, q)
        print(f"\n챗봇 ({'근거 있음' if o['found'] else '찾지 못함'}): {o['answer']}")
        for n in o["used"]:
            c = o["evidence"][n - 1]
            print(f"  쓴 근거 {n}: [{c['section']}] {c['title']} (p.{c['page']})")
        print("시간: " + " · ".join(f"{k} {v:.1f}초" for k, v in o["times"].items()) + f" · 합 {sum(o['times'].values()):.1f}초")
