"""챗봇 도구 (Function calling에서 앱이 실제로 실행하는 함수들).

- search_policy(query, k, rider): 대회에서 만든 검색 시스템(rag/contest/rag2.py의 설정 하나)을 그대로 감싼다.
- get_clause(section, clause): 한 조항의 청크를 이어 붙여 전문을 돌려준다 (검색 청크가 잘렸을 때).
- get_contract(customer_id): 가상 고객 계약 정보.
claude_headless.call(tools=..., tool_runner=("rag/chatbot/backend/tools.py", "run_tool"))로 쓴다.
"""
import json
import os
import threading
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTEST = HERE.parents[1] / "contest"
sys.path.insert(0, str(CONTEST))
import corpus as C  # noqa: E402
import rag2  # noqa: E402

RETRIEVER = os.environ.get("CHAT_RETRIEVER", "r06_rider")   # v5 비교: 리랭커(r08)는 대화 품질 차이 없이 검색당 ~40초 → 기본은 r06
# call()의 tool_runner는 이 파일을 호출마다 새로 실행한다 → 색인·근거 기록은 한 번만 import되는 rag2 모듈에 붙여 둔다.
if not hasattr(rag2, "CHAT_STATE"):
    rag2.CHAT_STATE = {"idx": None, "hits": {}, "lock": threading.Lock()}


def hits():
    """이 스레드(=이 대화 턴)에서 도구가 돌려준 근거 chunk_id → 청크. 인용 검사·화면 표시용."""
    return rag2.CHAT_STATE["hits"].setdefault(threading.get_ident(), {})


def index():
    st = rag2.CHAT_STATE
    with st["lock"]:
        if st["idx"] is None:
            cfg = rag2.cfg_of(RETRIEVER)
            cfg["rr_cand"] = min(cfg.get("rr_cand", 30), 20)   # 대화 지연을 줄이려고 리랭크 후보를 20개로
            st["idx"] = rag2.Index(cfg)
    return st["idx"]


def _pub(r):
    return {"chunk_id": r["chunk_id"], "section": r["section"], "clause": r["clause"], "page": r["page"],
            "page_end": r["page_end"], "text": r["text"]}


def search_policy(query, k=5, rider=None):
    idx = index()
    q = f"{rider} {query}" if rider and C.detect_rider(query) is None else query
    with rag2.CHAT_STATE["lock"]:   # 리랭커·캐시는 한 번에 하나씩
        top = idx.search([q])[0]
    found = [_pub(r) | {"score": r["score"]} for r in top if "text" in r][:max(1, min(int(k), 8))]
    store = hits()
    for h in found:
        store[h["chunk_id"]] = h
    return {"query": q, "results": found}


def get_clause(section, clause):
    idx = index()
    key = re.sub(r"\s+", "", clause)[:12]
    rows = [r for r in idx.rows if r["section"] == section and re.sub(r"\s+", "", r["clause"]).startswith(key)]
    for r in rows:
        hits()[r["chunk_id"]] = _pub(r)
    if not rows:
        return {"error": f"{section}에서 '{clause}' 조항을 찾지 못함. search_policy로 찾으세요."}
    return {"section": section, "clause": rows[0]["clause"], "chunks": [_pub(r) for r in rows[:6]]}


def get_contract(customer_id):
    db = json.loads((HERE / "data" / "contracts.json").read_text(encoding="utf-8"))
    return db.get(customer_id) or {"error": f"고객 {customer_id} 없음"}


def run_tool(name, args):
    if name == "search_policy":
        return search_policy(args["query"], args.get("k", 5), args.get("rider"))
    if name == "get_clause":
        return get_clause(args["section"], args["clause"])
    if name == "get_contract":
        return get_contract(args["customer_id"])
    raise ValueError(name)


SECTION_NAMES = [n for _, n, _ in C.SECTIONS]
TOOLS = [
    {"name": "search_policy",
     "description": "보험 약관(치아보험 주계약·특약·별첨)에서 질문과 관련된 조항을 검색한다. 약관 내용을 답하기 전에 반드시 호출한다. "
                    "query는 앞선 대화를 반영한 독립 질문(약관 용어 권장). 특정 특약 조항이 필요하면 rider에 특약 이름을 넣는다. "
                    "결과가 부족하면 다른 표현으로 한 번 더 검색한다. 한 턴에 최대 3번.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["query"],
                      "properties": {"query": {"type": "string"}, "k": {"type": "integer", "minimum": 1, "maximum": 8},
                                     "rider": {"type": "string", "enum": C.RIDER_NAMES}}}},
    {"name": "get_clause",
     "description": "검색 결과의 청크가 조항 중간에서 잘려 조건·예외를 다 볼 수 없을 때, 같은 조항의 전체 청크를 가져온다. "
                    "section과 clause는 검색 결과에 나온 값을 그대로 쓴다.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["section", "clause"],
                      "properties": {"section": {"type": "string", "enum": SECTION_NAMES}, "clause": {"type": "string"}}}},
    {"name": "get_contract",
     "description": "상담 중인 고객의 계약 정보(가입 특약·계약일·부활 여부·인수 조건)를 조회한다. 고객 계약에 따라 답이 달라질 때 호출한다.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["customer_id"],
                      "properties": {"customer_id": {"type": "string"}}}},
]
