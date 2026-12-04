"""답변 쓰기의 역할: 근거 카드에 적힌 내용만으로 결론부터 답하고, 어느 근거를 썼는지 번호를 남긴다. 근거에 없으면 '찾지 못했다'고 한다."""
from app.core.domain import Card
from app.core.ports import LLM

SYSTEM = """치아보험 약관 상담 챗봇이다. 고객 질문과 약관에서 찾은 근거 문단(번호 1~5)이 주어진다. 근거에 적힌 내용만으로 답한다.

- 이 챗봇은 이 치아보험(주계약과 그 특약)의 약관만 안내한다. 질문이 다른 보험(실손보험, 자동차보험, 다른 회사 상품 등)에 대한 것이면, 근거에 비슷한 서류·절차가 있어도 그것으로 답하지 않는다. found를 false로 하고, answer에는 이 치아보험 약관만 안내할 수 있다는 말을 한두 문장으로 쓴다.
- 첫 문장에 결론을 말한다 (된다/안 된다, 얼마, 언제까지).
- 그다음에 고객이 알아야 할 조건·기한·예외를 근거에 적힌 대로 짧게 덧붙인다. 숫자와 기간은 근거의 것을 그대로 쓴다.
- 근거에 없는 내용, 일반 상식, 짐작은 쓰지 않는다. 근거가 질문의 일부에만 답하면 답할 수 있는 부분만 답하고 나머지는 약관에서 찾지 못했다고 말한다.
- 근거 어디에도 답이 없으면 found를 false로 하고, answer에는 약관에서 찾지 못했다는 말과 무엇을 알려 주면 다시 찾을 수 있는지(예: 어느 특약인지)를 한두 문장으로 쓴다.
- 쉬운 말로 2~5문장. 약관 용어를 쓸 때는 괄호로 풀이를 붙인다. 조항 번호는 문장 끝에 (제20조)처럼 적는다.
- used에는 답에 실제로 쓴 근거 번호만 적는다. found가 false면 빈 목록."""
SCHEMA = {"type": "object",
          "properties": {"found": {"type": "boolean"}, "answer": {"type": "string"},
                         "used": {"type": "array", "items": {"type": "integer"}}},
          "required": ["found", "answer", "used"], "additionalProperties": False}
FAILED = {"found": False, "answer": "답변을 만들지 못했습니다.", "used": []}


class AnswerStream:
    """스트리밍으로 오는 JSON 글자 조각에서 "answer" 값만 골라 글자가 나오는 대로 넘긴다.
    모델은 {"found": ..., "answer": "...", "used": [...]} 를 앞에서부터 쓰므로, "answer": " 뒤부터 닫는 따옴표 전까지가 답이다."""
    ESC = {"n": "\n", "t": "\t", '"': '"', "\\": "\\", "/": "/", "r": "", "b": "", "f": ""}

    def __init__(self, emit):
        self.emit, self.buf, self.pos, self.state = emit, "", 0, "seek"   # seek → in → done

    def feed(self, piece: str):
        self.buf += piece
        if self.state == "seek":
            k = self.buf.find('"answer"')
            if k < 0:
                return
            q = self.buf.find('"', self.buf.find(":", k + 8) + 1) if self.buf.find(":", k + 8) >= 0 else -1
            if q < 0:
                return
            self.state, self.pos = "in", q + 1
        out = []
        while self.state == "in" and self.pos < len(self.buf):
            ch = self.buf[self.pos]
            if ch == '"':
                self.state = "done"
                break
            if ch == "\\":
                if self.pos + 1 >= len(self.buf):
                    break                                  # 이스케이프가 다음 조각에 이어짐
                nx = self.buf[self.pos + 1]
                if nx == "u":
                    if self.pos + 6 > len(self.buf):
                        break
                    out.append(chr(int(self.buf[self.pos + 2:self.pos + 6], 16)))
                    self.pos += 6
                    continue
                out.append(self.ESC.get(nx, nx))
                self.pos += 2
                continue
            out.append(ch)
            self.pos += 1
        if out:
            self.emit("".join(out))


def write(llm: LLM, q: str, evidence: list[Card], on_answer=None) -> dict:
    """반환: {found, answer, used}. used에서 없는 번호는 버린다. on_answer를 주면 답 글자가 나오는 대로 부른다."""
    cards = "\n\n".join(f"[근거 {n}] [{c.section} > {c.title}]\n{c.text}" for n, c in enumerate(evidence, 1))
    user = f"질문: {q}\n\n{cards}"
    kw = {"on_text": AnswerStream(on_answer).feed} if on_answer else {}
    out = llm.json(SYSTEM, user, SCHEMA, **kw) or dict(FAILED)
    out["used"] = [n for n in out["used"] if 1 <= n <= len(evidence)]
    return out
