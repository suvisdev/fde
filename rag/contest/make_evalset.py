"""자체 평가셋: 약관 전체에서 무작위 구간을 뽑아 claude-haiku-5-5로 질문 + 근거 문장을 만든다.

- 대회 질문 250개는 보지 않는다 (유형 5개는 강의자료 57쪽 예시: 일상 표현·특약 지정·숫자·기간·조건·예외·분류표).
- 원문 창: 노이즈를 지운 쪽 글에서 무작위 위치 700자. 별첨1(법 조문)은 덜 뽑는다(가중치 0.4), 목차·빈 쪽은 뺀다.
- 특약 구간에서 뽑힌 창은 55% 확률로 '특약 지정' 질문 → 정답은 그 특약 구간 passage만 (대회 규칙과 같게).
- 근거 문장이 창 안에 글자 그대로 있는지 공백 빼고 확인, 실패하면 최대 3번 다시.
- 앞 160개 = dev(실험용), 뒤 80개 = holdout(마지막 확인용).
→ evalset.json
실행: venv\\Scripts\\python.exe -X utf8 rag\\contest\\make_evalset.py
"""
import json
import random
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import claude_headless as CH  # noqa: E402
import corpus as C  # noqa: E402

SEED, N, N_DEV = 20261128, 240, 160
WIN = 700

SYSTEM = """당신은 보험 약관 검색 시스템의 평가 문제 출제자입니다.
<window>는 치아보험 약관 PDF의 한 부분입니다. 이 부분만 읽으면 답할 수 있는 질문 1개와 그 근거 문장을 만듭니다.

질문 유형 (요청된 유형으로 쓴다)
- 일상: 가입자가 상담 채팅에 쓰듯 쉬운 말. 약관 용어는 일상어로 바꾼다. 예) "은행에서 보험료를 냈는데 영수증을 못 받았어요. 어떻게 하나요?"
- 특약지정: 질문 안에 요청된 특약 이름을 글자 그대로 넣는다. 예) "표준하체인수특약의 삭감 기간 중 사고는 어떻게 지급하나요?"
- 숫자: 기간·일수·비율·금액·횟수를 묻는다. 예) "청약 철회 후 보험료 돌려받기까지 며칠 걸리나요?"
- 조건: 조건·예외·제외 사유를 묻는다. 예) "저절로 빠진 이도 장해로 인정하나요?"
- 분류표: 표의 코드·분류번호·지급률·항목을 묻는다. 예) "배꼽 부위 탈장의 분류코드는?"

규칙
- 조항 번호, '이 부분', '위 문서' 같은 말을 넣지 않는다. 원문을 그대로 베끼지 말고 바꿔 말한다(특약 이름은 예외).
- 답이 window 안의 구체적인 내용으로 정해지게 한다.
- evidence: 답의 근거가 되는 연속된 원문을 window에서 글자 그대로 복사한다 (60~300자, 고쳐 쓰지 않음, 중간 생략 금지).
- window가 목차·서명란처럼 묻기 어려운 내용뿐이면 usable=false."""

SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["usable", "question", "answer", "evidence"],
    "properties": {"usable": {"type": "boolean"}, "question": {"type": "string"},
                   "answer": {"type": "string"}, "evidence": {"type": "string"}},
}
_WS = re.compile(r"\s+")


def windows(rng):
    pages = C.load_pages()
    cand = []
    for p, t in pages.items():
        if p in C.TOC_PAGES:
            continue
        ct = C.clean_page(t)
        if len(ct) < 200:
            continue
        w = 0.4 if C.section_of(p).startswith("별첨1") else 1.0
        cand.append((p, ct, w * len(ct)))
    picked = []
    while len(picked) < N * 1.25:
        p, ct, _ = rng.choices(cand, weights=[c[2] for c in cand])[0]
        s = rng.randrange(0, max(1, len(ct) - WIN))
        s = ct.rfind("\n", 0, s) + 1   # 줄 처음부터
        picked.append((p, ct[s:s + WIN]))
    return picked


def qtype_for(rng, sec, text):
    is_rider = sec in C.RIDER_NAMES
    if is_rider and rng.random() < 0.55:
        return "특약지정"
    opts = ["일상", "숫자", "조건"] + (["분류표"] * 2 if ("|" in text or re.search(r"[A-Z]\d{2}", text)) else [])
    return rng.choice(opts)


def gen(job):
    i, p, win, qtype = job
    sec = C.section_of(p)
    req = f"요청 유형: {qtype}" + (f" (특약 이름: {sec})" if qtype == "특약지정" else "")
    user = f"<window page=\"{p}\" section=\"{sec}\">\n{win}\n</window>\n\n{req}"
    cost = 0.0
    for attempt in range(1, 4):
        r = CH.call(SYSTEM, user, schema=SCHEMA, effort="low")
        cost += r.cost_usd
        o = r.structured
        if not o or not o["usable"]:
            return None, cost
        ev = _WS.sub("", o["evidence"])
        ok = 40 <= len(ev) and ev in _WS.sub("", win)
        if qtype == "특약지정":
            ok = ok and _WS.sub("", sec) in _WS.sub("", o["question"])
        if ok:
            return {"question": o["question"], "answer": o["answer"], "evidence": o["evidence"], "qtype": qtype,
                    "page": p, "section": sec, "rider": sec if qtype == "특약지정" else None, "attempts": attempt}, cost
    return None, cost


def main():
    rng = random.Random(SEED)
    jobs = []
    for i, (p, win) in enumerate(windows(rng)):
        jobs.append((i, p, win, qtype_for(rng, C.section_of(p), win)))
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(gen, jobs))
    rows = [r for r, _ in res if r][:N]
    cost = sum(c for _, c in res)
    for k, r in enumerate(rows, start=1):
        r["id"] = f"d{k:03d}" if k <= N_DEV else f"h{k:03d}"
        r["split"] = "dev" if k <= N_DEV else "holdout"
    (HERE / "evalset.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    from collections import Counter
    print(len(rows), "문항, 비용 $%.4f" % cost, Counter(r["qtype"] for r in rows), Counter(r["section"] for r in rows))


if __name__ == "__main__":
    main()
