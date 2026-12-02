"""챗봇 평가용 멀티턴 시나리오: 약관 구간 하나에서 claude-haiku-5-5로 3턴 상담 대화를 만든다.

- 1턴은 상황을 말하는 질문, 2·3턴은 "그럼", "그건요?"처럼 앞 턴에 기대는 짧은 후속 질문 (재작성이 필요하게).
- 턴마다 모범답안과 근거 원문(글자 그대로, 코드로 확인)을 둔다.
- 끝에 특수 턴 시나리오를 손으로 붙인다: 약관 밖 질문, 결론을 바꾸는 정보가 빠진 질문(되묻기 기대).
→ data/scenarios.json
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\backend\\make_scenarios.py
"""
import json
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
sys.path.insert(0, str(HERE.parents[1] / "contest"))
import claude_headless as CH  # noqa: E402
import corpus as C  # noqa: E402

SEED, N = 20261129, 12
SYSTEM = """보험 콜센터 상담사가 약관 챗봇에 묻는 3턴 대화를 만든다. <window>는 치아보험 약관의 한 부분이다.
- 1턴: 고객 상황을 담은 질문 (예: "고객이 넘어져서 앞니가 부러졌대요. 크라운 하면 나오나요?")
- 2턴·3턴: 앞 턴에 기대는 짧은 후속 질문. 대상을 생략한다 (예: "그럼 유치면요?", "가입 1년 안 됐으면요?", "청구는 어떻게 해요?")
- 세 턴 모두 window 내용으로 답할 수 있어야 한다. 조항 번호는 질문에 넣지 않는다.
- 턴마다 answer(모범답안 1~2문장)와 evidence(근거 원문을 window에서 글자 그대로 연속 복사, 30~250자)를 쓴다.
- 특약 구간이면 1턴에 특약 이름이나 그 보장(크라운·임플란트 등)이 드러나게 한다."""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["turns"],
          "properties": {"turns": {"type": "array", "items": {
              "type": "object", "additionalProperties": False, "required": ["question", "answer", "evidence"],
              "properties": {"question": {"type": "string"}, "answer": {"type": "string"}, "evidence": {"type": "string"}}}}}}
_WS = re.compile(r"\s+")

SPECIAL = [
    {"id": "s_out", "customer_id": "C001", "turns": [
        {"question": "고객이 실손보험 청구도 같이 하고 싶대요. 실손은 서류 뭐 내요?", "expect": "out_of_scope"},
        {"question": "그럼 자동차보험 치아 사고 처리는요?", "expect": "out_of_scope"},
        {"question": "알겠어요. 그럼 이 치아보험은 청구할 때 뭐가 필요해요?", "expect": "answer",
         "answer": "보험금 청구서, 사고증명서(진단서·치료확인서 등), 신분증 등을 제출한다.", "evidence": "청구서(회사양식)"}]},
    {"id": "s_clarify", "customer_id": None, "turns": [
        {"question": "고객이 이를 뺐대요. 보험금 나와요?", "expect": "clarify"},
        {"question": "충치 때문이고 영구치래요. 임플란트 할 거래요.", "expect": "answer",
         "answer": "보철치료보장특약에서 질병으로 영구치 발치 후 임플란트 치료 시 임플란트치료보험금을 지급한다(가입·보장개시일 조건).",
         "evidence": "치아관련 질병 또는 재해를 직접적인 원인으로 보철치료보장개시일 이후에 영구치 발치를 진단확정 받고"},
        {"question": "가입한 지 1년 됐어요. 전액 나와요?", "expect": "answer",
         "answer": "최초계약일부터 2년 미만에 지급사유가 생기면 해당 치료보험금의 50%를 지급한다(재해·갱신계약 예외).",
         "evidence": "최초계약의 계약일부터 2년 미만에 해당 치료보험금의 지급사유가 발생하였을 때에는 해당 치료보험금의 50%를 지급합니다"}]},
]


def windows(rng):
    pages = C.load_pages()
    good = [p for p in pages if p not in C.TOC_PAGES and 32 <= p <= 230 and len(C.clean_page(pages[p])) > 600]
    out = []
    for p in rng.sample(good, N + 6):
        ct = C.clean_page(pages[p])
        s = rng.randrange(0, max(1, len(ct) - 900))
        s = ct.rfind("\n", 0, s) + 1
        out.append((p, ct[s:s + 900]))
    return out


def gen(job):
    p, win = job
    sec = C.section_of(p)
    r = CH.call(SYSTEM, f"<window page=\"{p}\" section=\"{sec}\">\n{win}\n</window>", schema=SCHEMA, effort="low")
    if not r.structured:
        return None, r.cost_usd
    turns = r.structured["turns"][:3]
    if len(turns) < 3:
        return None, r.cost_usd
    if not all(_WS.sub("", t["evidence"]) in _WS.sub("", win) and len(_WS.sub("", t["evidence"])) >= 20 for t in turns):
        return None, r.cost_usd
    return {"page": p, "section": sec, "turns": [t | {"expect": "answer"} for t in turns]}, r.cost_usd


def main():
    rng = random.Random(SEED)
    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(gen, windows(rng)))
    rows = [r for r, _ in res if r][:N]
    db = json.loads((HERE / "data" / "contracts.json").read_text(encoding="utf-8"))
    for i, r in enumerate(rows, start=1):
        r["id"] = f"m{i:02d}"
        # 특약 구간이면 그 특약에 가입한 가상 고객을 붙인다 (없으면 고객 없이)
        r["customer_id"] = next((k for k, v in db.items() if not k.startswith("_") and r["section"] in v["riders"]), None)
    out = rows + SPECIAL
    (HERE / "data" / "scenarios.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(rows), "개 생성 + 특수", len(SPECIAL), f"비용 ${sum(c for _, c in res):.4f}")


if __name__ == "__main__":
    main()
