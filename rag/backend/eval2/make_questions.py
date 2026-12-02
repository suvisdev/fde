"""leaf_chunks.jsonl에서 40개를 랜덤(seed 고정)으로 뽑아, 청크마다 claude-haiku-5-5(API)로 평가 문제 1개를 만든다.

- 자연스러운 가입자 말투의 질문 + 모범답안 + 근거 문장(청크 원문 그대로)
- 근거 문장이 청크에 실제로 있는지 코드로 확인, 없으면 다시 생성 (최대 3번)
- 정답 쪽 = 100쪽 코퍼스 중 근거 문장이 들어 있는 쪽 전부 (같은 조항이 특약마다 반복되므로)
→ eval_set.json
실행: venv\\Scripts\\python.exe rag\\backend\\eval2\\make_questions.py
"""
import json
import random
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import answer as A  # noqa: E402  (API 클라이언트·모델·단가 재사용)

SEED = 20261128
N = 40

SYSTEM = """당신은 보험 약관 RAG 시스템의 평가 문제를 만드는 출제자입니다.
<section>은 치아보험 약관의 한 섹션입니다. 이 섹션만 읽으면 답할 수 있는 질문 1개를 만듭니다.

질문 작성 규칙
- 실제 가입자나 보호자가 상담 채팅에 쓰듯 자연스러운 구어체로 쓴다. 자기 상황을 곁들여도 좋다.
  예: "애가 넘어져서 앞니가 부러졌는데 이것도 보험금 나와요?", "가입한 지 1년 안 됐는데 크라운 하면 다 받을 수 있나요?"
- 섹션의 문구를 그대로 베끼지 않는다. 약관 용어는 일반인이 쓰는 말로 바꾼다 (예: 제3대구치 → 사랑니, 치수치료 → 신경치료).
- 조항 번호, '이 섹션', '위 문서', '약관 제n조' 같은 말을 넣지 않는다.
- 답이 섹션 안의 구체적인 내용(조건·금액·횟수·기간·예외·정의·절차) 하나로 정해지게 한다. 예/아니오만으로 끝나는 질문보다 이유나 조건이 필요한 질문이 좋다.
- 섹션이 표·목차·서식이라 자연스러운 질문이 어렵더라도, 그 안의 정보를 묻는 질문을 만든다.

출력
- question: 질문
- answer: 섹션 내용만으로 쓴 모범답안 (1~3문장)
- evidence: 답의 근거가 되는 문장을 섹션에서 글자 그대로 복사 (15자 이상, 고쳐 쓰지 않음)
- qtype: 조건 / 예외 / 숫자 / 정의 / 절차 / 기타 중 하나"""

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["question", "answer", "evidence", "qtype"],
    "properties": {
        "question": {"type": "string"}, "answer": {"type": "string"}, "evidence": {"type": "string"},
        "qtype": {"type": "string", "enum": ["조건", "예외", "숫자", "정의", "절차", "기타"]},
    },
}
_S = re.compile(r"\s+")


def nospace(s):
    return _S.sub("", s)


def generate(leaf):
    cost = 0.0
    for attempt in range(1, 4):
        msg = A._client().messages.create(
            model=A.MODEL, max_tokens=4000, system=SYSTEM,
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": f"<section path=\"{leaf['path']}\" page=\"{leaf['page']}\">\n{leaf['text']}\n</section>"}],
        )
        u = msg.usage
        cost += (u.input_tokens * A.PRICE["input"] + u.output_tokens * A.PRICE["output"]) / 1e6
        out = json.loads(next(b.text for b in msg.content if b.type == "text"))
        if len(nospace(out["evidence"])) >= 15 and nospace(out["evidence"]) in nospace(leaf["text"]):
            return out, attempt, round(cost, 6)
    return out, -1, round(cost, 6)  # 근거 문장 확인 실패


def main():
    leaves = [json.loads(l) for l in (HERE / "leaf_chunks.jsonl").open(encoding="utf-8")]
    picked = sorted(random.Random(SEED).sample(leaves, N), key=lambda x: x["leaf_id"])
    pages = json.loads((HERE / "pages.json").read_text(encoding="utf-8"))["pages"]
    page_text = {p: nospace((HERE / "md" / f"p{p:03d}.md").read_text(encoding="utf-8")) for p in pages}
    rows = []
    for i, leaf in enumerate(picked, start=1):
        g, attempts, cost = generate(leaf)
        ev = nospace(g["evidence"])
        gold = [p for p in pages if ev in page_text[p]]
        if not gold:  # 근거 문장이 쪽 경계에 걸침 → 섹션이 걸친 쪽을 정답으로
            gold = list(range(leaf["page"], leaf["page_end"] + 1))
        rows.append({"id": f"e{i:02d}", "question": g["question"], "gold_answer": g["answer"], "evidence": g["evidence"],
                     "qtype": g["qtype"], "gold_pages": gold, "source_leaf": leaf["leaf_id"], "source_path": leaf["path"],
                     "source_pages": [leaf["page"], leaf["page_end"]], "source_text": leaf["text"],
                     "evidence_ok": attempts > 0, "attempts": attempts, "gen_cost_usd": cost})
        print(rows[-1]["id"], attempts, gold, flush=True)
    (HERE / "eval_set.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print("저장: eval_set.json", sum(r["evidence_ok"] for r in rows), "/", N, "근거 확인")


if __name__ == "__main__":
    main()
