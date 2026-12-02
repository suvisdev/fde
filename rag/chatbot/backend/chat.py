"""상담사용 멀티턴 약관 챗봇 — 한 턴 처리 파이프라인 (강의자료 66쪽의 8단계).

01 입력: 상담사 질문 + 대화 상태(요약·확인된 사실) + 최근 3턴 + 고객 ID             (Context Engineering)
02·03 재작성+의도 분류: 생략된 대상을 채운 독립 질문, 의도, 특약, 빠진 정보      (Chaining · Few-shot · Structured)
04·05 검색+근거 판정: LLM이 search_policy/get_clause/get_contract를 불러 근거를 모으고 0·1·2로 판정 (Function calling · Rubric)
      → 0점이면 답하지 않고 필요한 정보를 되묻는다                                  (정보 부족 처리)
06·07 답변: 조건을 하나씩 대조(condition_check) 후 결론, 인용, 상태를 JSON으로         (CoT · Markdown 템플릿 · Structured)
08 코드 검사: 인용 문장이 실제 근거 청크에 글자 그대로 있는지 확인, 없으면 버리고, 남은 인용이 없으면 보류
모델: claude-haiku-5-5 (claude_headless.call, API). 버전은 PROMPT_VERSION으로 기록한다.
"""
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))
import claude_headless as CH  # noqa: E402
import tools as T  # noqa: E402

PROMPT_VERSION = "v4"   # v2: 약관 범위 정의·가입 단정 금지·answered/partial 기준 / v3: 약관외 거절을 검색 뒤로 (분류만으로 거절하지 않음) / v4: 다른 보험 상품 질문은 근거 0점
TOOLS_PATH = str(HERE / "tools.py")
LOG = HERE / "logs" / "turns.jsonl"
LOG.parent.mkdir(exist_ok=True)
RIDERS = T.C.RIDER_NAMES
INTENTS = ["보장여부", "지급조건", "면책·제한", "절차·계약관리", "용어·분류", "약관외"]

# ---------------- 02·03 재작성 + 의도 분류 ----------------
REWRITE_SYSTEM = """# Task
보험 콜센터 상담사가 치아보험 약관 챗봇에 묻는 질문을 검색용 독립 질문으로 바꾸고 의도를 분류한다.

# 규칙
- standalone_query: "그럼", "그거", "통원만 하면요?"처럼 생략된 대상·조건을 앞선 대화와 대화 상태에서 채워, 이 문장만 보고도 검색할 수 있게 쓴다. 약관 용어를 쓴다(신경치료→치수치료, 틀니→가철성 의치, 취소→청약 철회, 되살리기→부활(효력회복)).
- intent: 보장여부(나오나요?) / 지급조건(얼마·몇 %·몇 번·언제부터) / 면책·제한(안 나오는 경우·감액·삭감) / 절차·계약관리(청구·철회·해지·납입·부활·갱신) / 용어·분류(정의·분류코드·장해 판정) / 약관외(이 약관과 무관: 실손·자동차 등 다른 보험 상품, 일반 의학 상담, 날씨·잡담)
  · 약관 안으로 본다: 약관 해석 원칙, 분쟁 조정, 설명의무·입증 책임, 청약·계약 성립, 개인정보, 예금자보호, 소멸시효, 관련 법 조문(별첨), 장해·질병 분류표. 애매하면 약관외로 고르지 않는다.
- rider: 질문이나 대화에 특약 이름이 나오면 그 이름, 아니면 "없음".
- missing_info: 답의 결론을 바꾸는 정보인데 대화에 없는 것만 (예: 질병인지 재해인지, 계약 후 경과 기간). 없으면 빈 배열. 사소한 정보는 넣지 않는다.
- facts_update: 이번 질문에서 새로 확인된 고객 상황(예: "골절로 입원", "계약 1년 6개월 경과"). 없으면 빈 배열.

# 예시
[대화 상태] 주제: 영구치 발치 후 보철치료 / 사실: 질병으로 영구치 발치
[최근] 상담사: 고객이 충치로 어금니를 뽑았대요. 임플란트 하면 보험금 나와요?
[질문] 그럼 브릿지로 하면요?
→ {"standalone_query": "질병(충치)으로 영구치를 발치한 후 고정성 가공의치(브릿지)로 보철치료하면 보험금 지급 여부와 지급 조건", "intent": "보장여부", "rider": "보철치료보장특약A10", "missing_info": [], "facts_update": []}

[질문] 표준하체인수특약 삭감기간에 사고 나면 얼마 줘요?
→ {"standalone_query": "표준하체인수특약 삭감기간 중 보험금 지급사유 발생 시 지급 금액", "intent": "지급조건", "rider": "표준하체인수특약", "missing_info": [], "facts_update": []}

[질문] 고객이 크라운 했다는데 보험금 얼마예요?
→ {"standalone_query": "크라운치료 보험금 지급 금액과 지급 조건", "intent": "지급조건", "rider": "크라운치료보장특약A10", "missing_info": ["크라운치료보장특약 가입 여부", "치료 대상이 영구치인지"], "facts_update": ["크라운치료 받음"]}

[질문] 약관 뜻이 애매하면 회사는 어느 쪽으로 해석해요?
→ {"standalone_query": "약관의 해석 원칙: 뜻이 명백하지 않은 약관 조항의 해석 기준", "intent": "절차·계약관리", "rider": "없음", "missing_info": [], "facts_update": []}

[질문] 실손보험 청구는 어떻게 해요?
→ {"standalone_query": "실손의료보험 청구 방법", "intent": "약관외", "rider": "없음", "missing_info": [], "facts_update": []}"""

REWRITE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["standalone_query", "intent", "rider", "missing_info", "facts_update"],
    "properties": {
        "standalone_query": {"type": "string"},
        "intent": {"type": "string", "enum": INTENTS},
        "rider": {"type": "string", "enum": RIDERS + ["없음"]},
        "missing_info": {"type": "array", "items": {"type": "string"}},
        "facts_update": {"type": "array", "items": {"type": "string"}},
    },
}

# ---------------- 04·05 검색 + 근거 판정 ----------------
EVIDENCE_SYSTEM = """# Task
상담사 질문에 답할 약관 근거를 도구로 모으고, 근거가 충분한지 판정해 submit_evidence로 제출한다. 답변은 쓰지 않는다.

# 도구 사용
- search_policy를 먼저 부른다. 첫 결과에 답이 없으면 다른 약관 용어로 한 번 더 검색한다 (최대 3번).
- 특약이 정해져 있으면 rider를 넣는다. 고객 계약(가입 특약·계약일)에 따라 답이 달라지면 get_contract를 부른다.
- 청크가 조항 중간에서 잘려 조건이나 예외가 안 보이면 get_clause로 같은 조항 전체를 본다.

# 근거 충분성 Rubric (sufficiency)
- 2: 근거 청크만으로 질문의 결론(지급 여부·금액·기간·절차)을 말할 수 있다.
- 1: 관련 조항은 찾았지만 고객 상황 정보가 없어 조건별로만 말할 수 있다 (예: 질병/재해에 따라 다름).
- 0: 질문에 답하는 조항을 찾지 못했다. 비슷한 단어만 있는 청크는 근거가 아니다.
  질문이 이 치아보험이 아닌 다른 보험 상품(실손의료보험·자동차보험·암보험 등)에 관한 것이면, 이 약관의 비슷한 조항(청구 서류 등)이 있어도 0이다.

# 제출
- chunk_ids: 답에 직접 쓰일 청크만 (1~5개), 중요한 순서.
- missing_info: sufficiency가 0·1일 때 상담사가 고객에게 확인할 정보."""

SUBMIT_EVIDENCE = {
    "name": "submit_evidence",
    "description": "모은 근거와 충분성 판정을 제출한다. 마지막에 한 번만 부른다.",
    "input_schema": {"type": "object", "additionalProperties": False, "required": ["chunk_ids", "sufficiency", "reason", "missing_info"],
                     "properties": {"chunk_ids": {"type": "array", "items": {"type": "string"}},
                                    "sufficiency": {"type": "integer", "enum": [0, 1, 2]},
                                    "reason": {"type": "string"},
                                    "missing_info": {"type": "array", "items": {"type": "string"}}}},
}

# ---------------- 06·07 답변 ----------------
ANSWER_SYSTEM = """# 역할
보험 콜센터 상담사를 돕는 치아보험 약관 안내 도우미. 상담사가 고객과 통화하며 읽는다.

# 상담 원칙 (반드시)
1. # 근거 에 있는 약관 문장만으로 답한다. 근거에 없는 숫자·조건·상품 정보는 말하지 않는다.
2. 모든 결론에 인용을 붙인다. quote는 근거 청크의 문장을 글자 그대로 복사한다 (고쳐 쓰거나 줄이지 않음, 20자 이상).
3. 근거가 질문의 일부만 답하면 아는 부분만 답하고, 결론을 바꾸는 정보는 clarify_question으로 짧게 묻는다.
4. 고객 계약 정보가 있으면 가입 특약·계약일과 대조한다. 가입하지 않은 특약의 보장은 "가입 특약 아님"으로 안내한다.
   고객 계약 정보가 없으면 가입 여부·계약일을 단정하지 않는다 ("가입하신 ~특약" 금지 → "~특약에 가입했다면").
5. 지급을 약속하는 표현("무조건 나옵니다")은 쓰지 않는다. 최종 지급은 심사 결과에 따른다고 덧붙일 수 있다.

# 생각 순서 (condition_check에 먼저 적고 결론을 낸다)
근거 조항의 지급 조건(또는 면책 사유)을 하나씩 적고, 대화에서 확인된 사실과 대조해 충족 / 불충족 / 확인필요 로 표시한다.

# answer_markdown 형식
**결론**: 한두 문장
**근거 조건**
- 조건 1 … (조항명, p.쪽)
**유의**: 예외·확인 필요 사항 (없으면 생략)

# 결론 쓰는 법
- 근거 문장이 이 상황의 답을 주면 단정형으로 쓴다: "지급합니다(가입금액의 1%)", "해지할 수 있습니다(안 날부터 1개월 이내)". "될 수 있습니다", "가능성이 있습니다"로 흐리지 않는다.
- 핵심 숫자·기간·제외 사유를 결론 문장에 넣는다. 예외는 결론 뒤에 "단, ~이면 ~"으로 붙인다.

# answer_status
- answered: 근거로 이 상황의 결론을 말했다. "최종 지급은 심사에 따름", 보장개시일 일반 조건처럼 모든 청구에 붙는 확인은 유보 사유가 아니다.
- partial: 대화에서 확인되지 않은 정보(질병/재해, 유치/영구치, 가입 특약, 경과 기간 등)에 따라 결론이 갈릴 때만. 갈리는 경우를 나눠 답하고 clarify_question 필수
- insufficient: 근거로 답할 수 없다 (answer_markdown에 그 사실만)

# customer_script
상담사가 고객에게 그대로 읽어 줄 쉬운 말 1~2문장 (약관 용어 풀어서)."""

ANSWER_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["condition_check", "answer_markdown", "citations", "answer_status", "clarify_question", "customer_script", "topic"],
    "properties": {
        "condition_check": {"type": "array", "items": {"type": "object", "additionalProperties": False,
                                                       "required": ["condition", "fact", "result"],
                                                       "properties": {"condition": {"type": "string"}, "fact": {"type": "string"},
                                                                      "result": {"type": "string", "enum": ["충족", "불충족", "확인필요"]}}}},
        "answer_markdown": {"type": "string"},
        "citations": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["chunk_id", "quote"],
                                                 "properties": {"chunk_id": {"type": "string"}, "quote": {"type": "string"}}}},
        "answer_status": {"type": "string", "enum": ["answered", "partial", "insufficient"]},
        "clarify_question": {"type": "string"},
        "customer_script": {"type": "string"},
        "topic": {"type": "string"},
    },
}

_WS = re.compile(r"\s+")


def nospace(s):
    return _WS.sub("", s or "")


def new_session(customer_id=None):
    return {"customer_id": customer_id, "topic": "", "facts": [], "turns": []}


def _state_block(s):
    lines = [f"주제: {s['topic'] or '-'}", "확인된 사실: " + ("; ".join(s["facts"]) if s["facts"] else "-")]
    if s.get("customer_id"):
        lines.append(f"상담 고객 ID: {s['customer_id']}")
    return "\n".join(lines)


def _recent_block(s, n=3):
    rows = []
    for t in s["turns"][-n:]:
        rows.append(f"상담사: {t['question']}")
        rows.append(f"챗봇: {re.sub(r'[*#]', '', t['answer'])[:200]}")
    return "\n".join(rows) or "(첫 질문)"


def _add_cost(acc, r, step):
    acc["cost_usd"] += r.cost_usd
    acc["steps"][step] = {"latency": r.latency, "cost_usd": r.cost_usd, "usage": r.usage}


def turn(session, question):
    t0 = time.time()
    acc = {"cost_usd": 0.0, "steps": {}}
    H = T.hits()
    H.clear()

    # 02·03 재작성 + 분류
    r = CH.call(REWRITE_SYSTEM, f"[대화 상태] {_state_block(session)}\n[최근]\n{_recent_block(session)}\n[질문] {question}",
                schema=REWRITE_SCHEMA, effort="low")
    _add_cost(acc, r, "rewrite")
    rw = r.structured or {"standalone_query": question, "intent": "보장여부", "rider": "없음", "missing_info": [], "facts_update": []}
    for f in rw["facts_update"]:
        if f not in session["facts"]:
            session["facts"].append(f)

    out = {"question": question, "rewrite": rw, "evidence": [], "sufficiency": None, "tool_calls": []}
    # v3: 약관외로 분류돼도 바로 거절하지 않는다. 검색 근거까지 0점일 때만 약관 밖으로 안내 (아래).

    # 04·05 검색 + 근거 판정 (도구 루프)
    user = (f"# 대화 상태\n{_state_block(session)}\n\n# 검색할 질문\n{rw['standalone_query']}\n"
            f"의도: {rw['intent']} / 특약: {rw['rider']}\n원래 질문: {question}")
    r = CH.call(EVIDENCE_SYSTEM, user, tools=T.TOOLS + [SUBMIT_EVIDENCE], tool_runner=(TOOLS_PATH, "run_tool"),
                final_tools=["submit_evidence"], max_turns=6, effort="low")
    _add_cost(acc, r, "evidence")
    out["tool_calls"] = [{"name": c["name"], "input": c["input"]} for c in r.tool_calls]
    sub = next((c["input"] for c in reversed(r.tool_calls) if c["name"] == "submit_evidence" and not c["is_error"]), None)
    contract = next((json.loads(c["result"]) for c in r.tool_calls if c["name"] == "get_contract" and not c["is_error"]), None)
    if sub is None:   # 제출 없이 끝남 → 검색 결과 상위 3개로, 판정은 1
        sub = {"chunk_ids": list(H)[:3], "sufficiency": 1 if H else 0, "reason": "제출 없음", "missing_info": []}
    ev = [H[c] for c in sub["chunk_ids"] if c in H][:5]
    out["evidence"] = ev
    out["sufficiency"] = sub["sufficiency"]
    out["sufficiency_reason"] = sub["reason"]

    if (sub["sufficiency"] == 0 or not ev) and rw["intent"] == "약관외":
        out.update(answer="이 약관에서 다루지 않는 내용이라 안내할 수 없습니다. 해당 상품·부서 안내 자료를 확인해 주세요.",
                   answer_status="out_of_scope", citations=[], clarify_question="", customer_script="", condition_check=[])
        return _finish(session, out, acc, t0)
    if sub["sufficiency"] == 0 or not ev:
        need = sub["missing_info"] or rw["missing_info"]
        out.update(answer="약관에서 이 질문에 답하는 조항을 찾지 못해 답변을 보류합니다.",
                   answer_status="insufficient", citations=[], condition_check=[], customer_script="",
                   clarify_question=("확인 부탁드립니다: " + ", ".join(need)) if need else "질문을 조금 더 구체적으로(특약 이름, 치료 종류, 원인) 알려 주세요.")
        return _finish(session, out, acc, t0)

    # 06·07 답변 (근거는 질문 가까이에 둔다)
    ev_block = "\n\n".join(f"<chunk id=\"{e['chunk_id']}\" section=\"{e['section']}\" clause=\"{e['clause']}\" page=\"{e['page']}\">\n{e['text']}\n</chunk>" for e in ev)
    user = (f"# 대화 상태\n{_state_block(session)}\n\n# 최근 대화\n{_recent_block(session, 2)}\n\n"
            + (f"# 고객 계약\n{json.dumps(contract, ensure_ascii=False)}\n\n" if contract else "")
            + f"# 근거 (판정 {sub['sufficiency']}점: {sub['reason']})\n{ev_block}\n\n"
            + (f"# 확인 안 된 정보\n{', '.join(sub['missing_info'] or rw['missing_info'])}\n\n" if (sub['missing_info'] or rw['missing_info']) else "")
            + f"# 질문\n{question}\n(검색용 해석: {rw['standalone_query']})")
    r = CH.call(ANSWER_SYSTEM, user, schema=ANSWER_SCHEMA, effort="low")
    _add_cost(acc, r, "answer")
    a = r.structured
    if not a:
        out.update(answer="답변 생성에 실패했습니다. 다시 시도해 주세요.", answer_status="insufficient", citations=[],
                   condition_check=[], clarify_question="", customer_script="", error=r.error)
        return _finish(session, out, acc, t0)

    # 08 인용 검사
    by_id = {e["chunk_id"]: e for e in ev}
    good, bad = [], []
    for c in a["citations"]:
        e = by_id.get(c["chunk_id"]) or next((x for x in ev if nospace(c["quote"]) in nospace(x["text"])), None)
        if e and len(nospace(c["quote"])) >= 10 and nospace(c["quote"]) in nospace(e["text"]):
            good.append({"chunk_id": e["chunk_id"], "quote": c["quote"], "section": e["section"], "clause": e["clause"], "page": e["page"]})
        else:
            bad.append(c)
    status = a["answer_status"]
    answer = a["answer_markdown"]
    if not good and status != "insufficient":
        status = "insufficient"
        answer = "근거 문장을 확인할 수 없어 답변을 보류합니다. 아래 근거 원문을 직접 확인해 주세요."
    out.update(answer=answer, answer_status=status, citations=good, dropped_citations=bad,
               condition_check=a["condition_check"], clarify_question=a["clarify_question"],
               customer_script=a["customer_script"])
    if a.get("topic"):
        session["topic"] = a["topic"]
    return _finish(session, out, acc, t0)


def _finish(session, out, acc, t0):
    out["latency"] = round(time.time() - t0, 2)
    out["cost_usd"] = round(acc["cost_usd"], 6)
    out["steps"] = acc["steps"]
    out["prompt_version"] = PROMPT_VERSION
    session["turns"].append({"question": out["question"], "answer": out["answer"], "status": out["answer_status"]})
    with LOG.open("a", encoding="utf-8") as f:
        f.write(json.dumps({k: v for k, v in out.items() if k != "evidence"} | {"evidence_ids": [e["chunk_id"] for e in out["evidence"]]}, ensure_ascii=False) + "\n")
    return out


if __name__ == "__main__":
    s = new_session("C001")
    for q in sys.argv[1:] or ["고객이 충치 때문에 어금니를 뽑았대요. 임플란트 하면 보험금 나와요?", "그럼 브릿지로 하면요?", "가입한 지 1년 안 됐으면 달라져요?"]:
        o = turn(s, q)
        print("Q:", q, "\n→", o["rewrite"]["standalone_query"], "|", o["answer_status"], o["sufficiency"], f"{o['latency']}s ${o['cost_usd']}")
        print(o["answer"][:500])
        for c in o["citations"]:
            print("   [인용]", c["section"], c["clause"], f"p.{c['page']}", c["quote"][:80])
        print()
