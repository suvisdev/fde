"""대회 스타일 새 질문 100개 (사용자 12-01): 약점 찾기·확인용 시험지. 설정 고르기에는 쓰지 않는다.

dev와 다른 점 (대회 질문 250개의 겉모습 통계를 보고 맞춤, 정답은 보지 않음):
- 더 짧고(30~60자) 구어체: 약관 용어 대신 일상어 ("메인 보험", "젖니", "날아가면").
- 특약을 정식 이름 대신 줄여 부르거나(A10·Ⅱ 빼기) 하는 일로 설명하는 질문을 따로 둔다.
- 두 가지를 한 번에 묻는 질문을 따로 둔다.
근거는 원문 그대로(공백 무시) 창 안에 있어야 하고, 기존 evalset과 근거가 겹치면 버린다.
특약을 가리키는 질문(정식·줄임·설명)은 정답을 그 특약 구간으로 한정 (rider 칸).
→ evalset_stress.json (split "stress")
실행: venv\\Scripts\\python.exe -X utf8 rag\\mine\\make_questions.py
"""
import json
import random
import re
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
sys.path.insert(0, str(HERE.parent / "contest"))
import claude_headless as CH  # noqa: E402
import corpus as C  # noqa: E402

SEED, N, WIN = 20261201, 100, 700
STYLES = [("구어체", 40), ("특약줄임설명", 20), ("두가지", 20), ("특약정식", 10), ("숫자표", 10)]

SYSTEM = """당신은 보험 약관 검색 대회의 문제 출제자입니다. 실제 가입자가 상담 채팅에 쓰는 질문을 만듭니다.
<window>는 치아보험 약관의 한 부분입니다. 이 부분만 읽으면 답할 수 있는 질문 1개와 근거 원문을 만듭니다.

공통 규칙
- 30~60자로 짧게. 약관 문장을 베끼지 말고 가입자 말투로 바꿔 쓴다.
- 약관 용어는 일상어로 바꾼다. 예) 주계약→메인 보험·기본 계약, 부활→다시 살리기, 해약환급금→돌려받는 돈, 납입최고→독촉, 유치→젖니, 영구치→어른 이, 가철성의치→틀니, 감액→금액 줄이기.
- 조항 번호, '이 부분', '위 문서' 같은 말은 넣지 않는다. 답이 window 안의 구체적인 내용으로 정해지게 한다.

요청 스타일
- 구어체: 일상 상황을 섞은 짧은 질문. 예) "보험료 두 달 밀렸는데 바로 해지돼요?"
- 특약줄임설명: 요청된 특약을 정식 이름으로 쓰지 않는다. 짧게 줄이거나(A10·Ⅱ·'특정' 빼기) 그 특약이 하는 일로 설명한다. 예) "가족이 대신 보험금 청구하게 해 두는 특약은 누가 될 수 있어요?", "크라운 특약은 2년 안에 몇 개까지 돼요?"
- 두가지: 한 질문에서 두 가지를 같이 묻는다. 예) "청약 철회하면 돈은 언제 돌려주고, 늦으면 이자도 줘요?"
- 특약정식: 요청된 특약 이름을 글자 그대로 넣는다.
- 숫자표: 기간·횟수·비율·지급률·분류 항목을 묻는다.

evidence: 답의 근거가 되는 연속된 원문을 window에서 글자 그대로 복사 (60~300자, 고쳐 쓰지 않음, 중간 생략 금지).
window가 목차·서명란처럼 묻기 어려우면 usable=false."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["usable", "question", "answer", "evidence"],
          "properties": {"usable": {"type": "boolean"}, "question": {"type": "string"},
                         "answer": {"type": "string"}, "evidence": {"type": "string"}}}
_WS = re.compile(r"\s+")
nows = lambda s: _WS.sub("", s)


def windows(rng, n):
    cand = []
    for p, t in C.load_pages().items():
        if p in C.TOC_PAGES:
            continue
        ct = C.clean_page(t)
        if len(ct) >= 200:
            cand.append((p, ct, (0.4 if C.section_of(p).startswith("별첨1") else 1.0) * len(ct)))
    riders = [c for c in cand if C.section_of(c[0]) in C.RIDER_NAMES]
    out = []
    for style, k in STYLES:
        pool = riders if style.startswith("특약") else cand
        for _ in range(int(k * 1.4)):
            p, ct, _w = rng.choices(pool, weights=[c[2] for c in pool])[0]
            s = ct.rfind("\n", 0, rng.randrange(0, max(1, len(ct) - WIN))) + 1
            out.append((style, p, ct[s:s + WIN]))
    return out


def gen(job):
    style, p, win = job
    sec = C.section_of(p)
    req = f"요청 스타일: {style}" + (f" (특약: {sec})" if style.startswith("특약") else "")
    cost = 0.0
    for attempt in range(1, 4):
        r = CH.call(SYSTEM, f"<window page=\"{p}\" section=\"{sec}\">\n{win}\n</window>\n\n{req}", schema=SCHEMA, effort="low")
        cost += r.cost_usd
        o = r.structured
        if not o or not o["usable"]:
            return None, cost
        ok = len(nows(o["evidence"])) >= 40 and nows(o["evidence"]) in nows(win)
        if style == "특약정식":
            ok = ok and nows(sec) in nows(o["question"])
        if style == "특약줄임설명":
            ok = ok and nows(sec) not in nows(o["question"])
        if ok:
            return {"question": o["question"], "answer": o["answer"], "evidence": o["evidence"], "qtype": style,
                    "page": p, "section": sec, "rider": sec if style.startswith("특약") else None}, cost
    return None, cost


def main():
    seed = int(sys.argv[1]) if len(sys.argv) > 1 else SEED       # 모자라면 다른 seed로 더 뽑아 이어 붙인다
    rng = random.Random(seed)
    prev = json.loads((HERE / "evalset_stress.json").read_text(encoding="utf-8")) if seed != SEED and (HERE / "evalset_stress.json").exists() else []
    old = {nows(it["evidence"])[:60] for it in json.loads((HERE.parent / "contest" / "evalset.json").read_text(encoding="utf-8"))}
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(gen, windows(rng, N)))
    cost = sum(c for _, c in res)
    by, seen = {s: [] for s, _ in STYLES}, set()
    for r in prev:
        seen.add(nows(r["evidence"])[:60]); by[r["qtype"]].append(r)
    for r, _ in res:
        key = nows(r["evidence"])[:60] if r else None
        if r and key not in old and key not in seen:
            seen.add(key)
            by[r["qtype"]].append(r)
    rows = [r for s, k in STYLES for r in by[s][:k]]
    for i, r in enumerate(rows, 1):
        r["id"], r["split"] = f"s{i:03d}", "stress"
    (HERE / "evalset_stress.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
    print(len(rows), "문항, 비용 $%.4f" % cost, Counter(r["qtype"] for r in rows))


if __name__ == "__main__":
    main()
