"""게임 신고 처리 + Function Calling: 분류 → 추출 → 채점 → 기록 조회(function calling) → 운영자 검토 메모.

실습 문서 「Function Calling 실습」의 게임판(IT의 자산 상태·알려진 장애 조회 → 매치 기록·거래 기록·신고 이력 조회).
- 1~3단계: game_scoring_v2의 3단계 chaining을 그대로 쓴다
- 4단계: Claude에게 조회 도구 3개를 주고, 추출된 번호·닉네임으로 로컬 JSON DB(archive/fps_db.json, FPS판)를 조회한 뒤
  조회 결과를 근거로 신고 내용이 기록과 맞는지, 검토 우선순위가 무엇인지 응답을 만든다
Function calling은 Claude Code 헤드리스 모드(claude -p)에 도구를 MCP 서버로 붙여서 쓴다.
  tools 정의 → 모델이 도구 호출 → MCP 서버가 run_tool 실행 → 결과 전달 → 반복 → 최종 응답 (루프는 Claude Code가 돈다)

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe game_lab\\game_fc.py
    venv\\Scripts\\python.exe game_lab\\game_fc.py "MT-58213 판에서 불꽃난다가 핵 써요"   (신고 직접 입력)
"""
import json
import os
import random
import sys
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from game_cls import SAMPLES  # noqa: E402
from game_scoring_v2 import format_extraction, run as score_pipeline  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

MODEL = "claude-haiku-5-5"
DB_PATH = Path(__file__).resolve().parents[2] / "archive" / "fps_db.json"  # FPS판 DB (game_ops는 로스트아크판으로 바뀜)
MAX_TOOL_ROUNDS = 5
TODAY = date(2026, 11, 23)  # 더미 DB의 기준일
HISTORY_DAYS = 90


# ---------------------------------------------------------------- 도구 (앱이 실행하는 함수)
def load_db() -> dict:
    return json.loads(DB_PATH.read_text(encoding="utf-8"))


def get_match_record(match_id: str) -> dict:
    m = load_db()["matches"].get(match_id.strip().upper())
    if m is None:
        return {"found": False, "match_id": match_id, "message": "DB에 없는 매치 번호입니다."}
    return {"found": True, "match_id": match_id, **m}


def get_trade_record(trade_id: str) -> dict:
    t = load_db()["trades"].get(trade_id.strip().upper())
    if t is None:
        return {"found": False, "trade_id": trade_id, "message": "DB에 없는 거래 번호입니다."}
    return {"found": True, "trade_id": trade_id, **t}


def get_player_history(nickname: str) -> dict:
    """최근 90일 신고·제재 이력만 돌려준다(Context 선별: 오래된 이력은 판단을 흐린다)."""
    db = load_db()
    if nickname not in db["players"]:
        return {"found": False, "nickname": nickname, "message": "DB에 없는 닉네임입니다."}
    since = TODAY - timedelta(days=HISTORY_DAYS)

    def recent(rows):
        return [r for r in rows if r.get("target") == nickname and date.fromisoformat(r["date"]) >= since]

    return {"found": True, "nickname": nickname, **db["players"][nickname], "period": f"최근 {HISTORY_DAYS}일",
            "reports": recent(db["report_history"]), "sanctions": recent(db["sanctions"])}


TOOL_FUNCS = {"get_match_record": get_match_record, "get_trade_record": get_trade_record,
              "get_player_history": get_player_history}

TOOLS = [
    {
        "name": "get_match_record",
        "description": "매치 번호(MT-숫자 5자리)로 경기 기록을 조회한다. 참가자 목록, 킬·데스, 헤드샷 비율, "
                       "안티치트 플래그, 맵 이탈 시간, 채팅 로그를 돌려준다. 번호가 DB에 없으면 found가 false다.",
        "input_schema": {"type": "object", "properties": {"match_id": {"type": "string", "description": "예: MT-58213"}},
                         "required": ["match_id"]},
    },
    {
        "name": "get_trade_record",
        "description": "거래 번호(TR-숫자 4자리)로 거래 기록을 조회한다. 판매자, 구매자, 물품, 금액, 결제·전달 여부를 돌려준다.",
        "input_schema": {"type": "object", "properties": {"trade_id": {"type": "string", "description": "예: TR-7781"}},
                         "required": ["trade_id"]},
    },
    {
        "name": "get_player_history",
        "description": "닉네임으로 최근 90일 신고 이력과 제재 이력을 조회한다. 반복 위반 여부 판단에 쓴다.",
        "input_schema": {"type": "object", "properties": {"nickname": {"type": "string"}}, "required": ["nickname"]},
    },
]

SYSTEM_PROMPT = """# 역할
너는 게임 운영팀의 신고 검토 보조다. 앞 단계의 분류·추출·채점 결과를 받아, 조회 도구로 기록을 확인한 뒤 운영자용 검토 메모를 쓴다.

# 도구 사용 규칙
- 추출 결과에 MT- 번호가 있으면 get_match_record, TR- 번호가 있으면 get_trade_record를 호출한다.
- 신고 대상 닉네임이 있으면 get_player_history로 반복 위반 여부를 확인한다.
- **번호나 닉네임이 원문과 추출 결과에 없으면 그 도구는 호출하지 않는다. 기록에서 대상을 추측해 찾아내지 않는다.**

# 응답 규칙
- 기록에 관한 내용은 **도구가 돌려준 값에 있는 것만** 말한다. 없는 내용을 지어내지 않는다.
- 도구가 found: false를 돌려주면 DB에 없는 번호·닉네임이라고 알리고, 신고자에게 다시 확인하라고 쓴다.
- 신고 내용이 기록과 맞으면 "기록과 일치", 어긋나면 "기록과 불일치", 확인할 기록이 없으면 "확인 불가"로 쓴다.
- **신고 대상 닉네임이 원문에 없으면 판정은 무조건 "확인 불가"다.** 기록에서 의심스러운 플레이어를 찾았더라도 신고 대상으로 확정하지 않는다. 추정이 틀리면 엉뚱한 플레이어가 제재받기 때문이다. 그 플레이어는 "운영자 참고"로만 적는다.

# 검토 우선순위
- 높음: 기록과 일치하고, 유형이 핵·부정행위·사기·거래·버그 악용이거나 최근 90일 같은 유형 제재가 있음
- 보통: 기록과 일치하는 욕설·비매너, 또는 확인 불가지만 채점 종합 점수가 2점
- 낮음: 기록과 불일치, 또는 확인 불가이면서 종합 점수가 0~1점

# 출력 형식 (자연어, 아래 순서)
1. 조회 결과 요약
2. 기록 대조 판정과 근거
3. 반복 위반 여부
4. 검토 우선순위와 이유
5. 신고자에게 보완 요청할 것
"""


def run_tool(name: str, inp: dict) -> dict:
    """MCP 도구 서버(mcp_tool_server.py)가 이 함수를 불러 도구를 실행한다."""
    return TOOL_FUNCS[name](**inp)


def review(report: str, prev: dict) -> tuple[str, list]:
    """도구 루프(tool_use → 실행 → tool_result → 반복)는 Claude Code가 돌고, 도구는 MCP 서버로 붙인다."""
    user = (f"선행 분류 결과: {prev['label'] or '빈 값'}\n정보 추출 결과: {format_extraction(prev['fields'])}\n"
            f"채점 종합 점수: {prev['total'] if prev['total'] is not None else '빈 값'}\n신고 글: {report}")
    r = headless.call(SYSTEM_PROMPT, user, effort=None, tools=TOOLS, tool_runner=(__file__, "run_tool"),
                      max_turns=MAX_TOOL_ROUNDS + 1)
    calls = []
    for c in r.tool_calls:
        try:
            found = json.loads(c["result"]).get("found") if c["result"] else None
        except (json.JSONDecodeError, AttributeError):
            found = None
        calls.append((c["name"], c["input"], found))
    if r.stop_reason == "refusal":
        return "요청이 거절되었습니다.", calls
    if r.error:
        return f"호출 실패: {r.error}", calls
    return r.text, calls


def main() -> None:
    report = sys.argv[1] if len(sys.argv) > 1 else random.choice(SAMPLES)
    print(f"[신고] {report}\n")
    prev = score_pipeline(report)
    print(f"[1단계 분류] {prev['label'] or '빈 값'}")
    print(f"[2단계 추출] {format_extraction(prev['fields'])}")
    print(f"[3단계 채점] 종합 점수 {prev['total']}\n")
    memo, calls = review(report, prev)
    print("[4단계 도구 호출]")
    for name, args, found in calls or [("(호출 없음)", {}, None)]:
        print(f"  - {name}({', '.join(f'{k}={v}' for k, v in args.items())}) → found={found}")
    print(f"\n[검토 메모]\n{memo}")


if __name__ == "__main__":
    main()
