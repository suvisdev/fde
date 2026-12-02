"""리랭커 학습용 질문 만들기: 청크마다 Haiku가 대회 말투 질문 6개 + 근거 원문을 만든다 (정답·시험지 문항은 쓰지 않는다).
→ train_q.jsonl (청크 번호, 질문, 근거, 특약 지정 여부).  이어서 실행하면 끝난 청크는 건너뛴다.
실행: venv\\Scripts\\python.exe -X utf8 rag\\best\\gen_train.py
"""
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE))
import claude_headless as CH  # noqa: E402
import best as B  # noqa: E402

OUT = HERE / "train_q.jsonl"
SYSTEM = """당신은 보험 약관 검색 대회의 문제 출제자입니다. <passage>는 치아보험 약관의 한 부분입니다(구간 이름과 조항 제목이 함께 주어집니다).
이 부분만 읽으면 답할 수 있는 질문을 서로 다른 내용·말투로 6개 만듭니다. 각 질문마다 근거 원문을 붙입니다.

질문 말투 (섞어서)
1. 가입자 구어체: 약관 용어를 일상어로 바꾼 짧은 질문. 예) "보험료 두 달 밀렸는데 바로 해지돼요?", "병이나 사고가 없는데도 미리 장기를 떼어낸 경우 흉복부 장해로 쳐주나요?"
2. 상황 설명형: 구체적 상황을 깔고 묻는다. 예) "병원 다닌 이력을 회사에 알리지 않고 가입했다면 나중에 보험금을 못 받을 수도 있나요?"
3. 숫자·조건형: 기간·횟수·비율·금액·예외 조건을 묻는다. 예) "여러 신체 부위의 장해를 합산해서 몇 퍼센트 이상이 되면 그다음 회부터 보험료를 안 내도 되나요?"
4. 구간 지정형 (구간이 특약일 때 2개): 특약의 정식 이름을 글자 그대로 넣어 묻는다. 예) "장애인전용보험전환특약을 신청할 때 … 어떤 서류 제출을 생략할 수 있나요?" → names_section=true
5. 구간 줄임형 (구간이 특약일 때 1개): 특약을 줄여 부르거나 하는 일로 설명한다. → names_section=false
구간이 특약이 아니면 4·5 대신 1~3으로 채운다.

규칙
- 약관 문장을 그대로 베끼지 말고 바꿔 쓴다. 조항 번호, '이 부분', '위 문서' 같은 말은 넣지 않는다.
- 여섯 질문은 passage의 서로 다른 문장을 근거로 삼도록 노력한다 (내용이 적으면 겹쳐도 됨).
- evidence: 답의 근거가 되는 연속된 원문을 passage에서 글자 그대로 복사 (50~250자, 고쳐 쓰지 않음, 중간 생략 금지).
- passage가 목차·서명란·쪽 머리말뿐이라 묻기 어려우면 questions를 빈 배열로."""
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["questions"], "properties": {"questions": {"type": "array", "items": {
    "type": "object", "additionalProperties": False, "required": ["question", "evidence", "names_section"],
    "properties": {"question": {"type": "string"}, "evidence": {"type": "string"}, "names_section": {"type": "boolean"}}}}}}
nows = lambda s: re.sub(r"\s+", "", s)


def gen(c):
    body = re.sub(r"^\[[^\]]*\]\s*", "", c["search_text"])
    is_rider = c["section"] in B.P.RIDERS
    user = (f"<passage 구간=\"{c['section']}\" 구간종류=\"{'특약' if is_rider else '특약 아님'}\" 조항=\"{c['title']}\">\n{body}\n</passage>")
    try:
        r = CH.call(SYSTEM, user, schema=SCHEMA, effort="low")
    except Exception as e:  # noqa: BLE001
        return c["id"], None, 0.0, str(e)
    rows = []
    for o in (r.structured or {}).get("questions", []):
        ev = nows(o["evidence"])
        if len(ev) < 25 or ev not in nows(body):
            continue
        named = nows(c["section"]) in nows(o["question"])
        rows.append({"chunk": c["id"], "section": c["section"], "question": o["question"], "evidence": o["evidence"],
                     "rider": c["section"] if (is_rider and named) else None})
    return c["id"], rows, r.cost_usd, None


def main():
    chunks, _ = B.build_chunks()
    done = set()
    if OUT.exists():
        done = {json.loads(l)["chunk"] for l in OUT.read_text(encoding="utf-8").splitlines() if l.strip()}
    todo = [c for c in chunks if c["id"] not in done and len(c["search_text"]) >= 120]
    print(len(chunks), "청크 중", len(todo), "개 생성", flush=True)
    cost = n = err = 0
    with ThreadPoolExecutor(8) as ex, open(OUT, "a", encoding="utf-8") as f:
        for k, (cid, rows, c, e) in enumerate(ex.map(gen, todo), 1):
            cost += c
            if e:
                err += 1
                if err <= 3:
                    print("오류", cid, e[:200], flush=True)
                continue
            if not rows:
                f.write(json.dumps({"chunk": cid, "skip": True}) + "\n")
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                n += 1
            f.flush()
            if k % 100 == 0:
                print(k, "청크,", n, "질문, $%.3f" % cost, flush=True)
    print("끝:", n, "질문, 오류", err, ", 비용 $%.3f" % cost)


if __name__ == "__main__":
    main()
