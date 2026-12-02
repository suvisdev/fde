"""IT 문의 처리 + Function Calling: 분류 → 추출 → 채점 → 자산 DB 조회(function calling) → 응답.

흐름
1. 분류 / 2. 추출 / 3. 채점: llm_scoring_v2의 3단계 chaining을 그대로 사용한다.
4. 조회·응답: Claude에게 도구 2개(get_asset_status, get_known_issues)를 주고,
   추출된 자산번호로 로컬 JSON DB(assets_db.json)를 조회한 뒤 그 결과로 최종 응답을 만든다.

Function calling은 Anthropic Messages API의 tool use 방식 그대로 쓴다.
  tools 정의 → (Claude Code 헤드리스 + MCP 도구 서버) 모델이 도구 호출 → run_tool 실행 → 결과 전달 → 반복 → 최종 응답

호출은 Claude Code 헤드리스 모드(claude -p, claude_headless.py)로 한다. API 키는 쓰지 않는다.
실행:
    .\\venv\\Scripts\\python.exe llm_fc.py
"""

import json
import os
import random
from pathlib import Path

from dotenv import load_dotenv

from llm_cls_v2 import classify
from llm_extract_v2 import extract, get_label
from llm_scoring_v2 import get_extraction_result, score

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
import sys  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # fde 루트: claude_headless
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출

MODEL = "claude-haiku-5-5"
DB_PATH = Path(__file__).with_name("assets_db.json")
MAX_TOOL_ROUNDS = 5

# assets_db.json의 더미 데이터에 맞춘 질문 샘플
INQUIRIES = [
    "자산번호 NB-20231 노트북인데 Windows 11 업데이트 후부터 Wi-Fi가 계속 끊깁니다.",
    "맥북(자산번호 MB-0457)에서 VPN 클라이언트가 실행되자마자 종료돼요.",
    "PC 자산번호 DT-10882, 부팅하고 10분쯤 지나면 화면이 파랗게 변하면서 재부팅돼요.",
    "제 노트북 NB-30915가 오늘 유난히 느려요. 재부팅은 해봤는데 그대로예요.",
    "개발 서버 SV-0093에서 디스크 용량이 가득 찼다는 경고가 계속 뜹니다.",
    "엑셀이 자꾸 멈춰요. 자산번호는 NB-11204이고, 큰 파일 열 때만 그래요.",
    "3층 복합기 PR-3F-02 출력이 안 돼요. 대기 상태로만 있어요. 어제 오후부터 그래요.",
    "NB-50221 노트북에서 메일 앱이 인증 오류 0x80070005를 띄워요. 비밀번호 바꾼 다음부터예요.",
    "자산번호 NB-99999 노트북이 켜지지 않아요. 전원 버튼을 눌러도 반응이 없어요.",
    "회의실 TV 연결이 안 돼요. 어제부터 그래요.",
]

# ---------------------------------------------------------------------------
# 로컬 JSON DB 조회 함수 (도구의 실제 구현)
# ---------------------------------------------------------------------------


def load_db() -> dict:
    return json.loads(DB_PATH.read_text(encoding="utf-8"))


def get_asset_status(asset_id: str) -> dict:
    asset = load_db()["assets"].get(asset_id.strip().upper())
    if asset is None:
        return {"found": False, "asset_id": asset_id, "message": "DB에 없는 자산번호입니다."}
    return {"found": True, "asset_id": asset_id.strip().upper(), **asset}


def get_known_issues(asset_id: str) -> dict:
    db = load_db()
    asset_id = asset_id.strip().upper()
    asset = db["assets"].get(asset_id)
    if asset is None:
        return {"found": False, "asset_id": asset_id, "message": "DB에 없는 자산번호입니다."}
    issues = [
        {k: v for k, v in issue.items() if k != "affects"}
        for issue in db["known_issues"]
        if asset_id in issue["affects"]["asset_ids"] or asset["model"] in issue["affects"]["models"]
    ]
    return {"found": True, "asset_id": asset_id, "issue_count": len(issues), "issues": issues}


TOOL_FUNCTIONS = {
    "get_asset_status": get_asset_status,
    "get_known_issues": get_known_issues,
}

# ---------------------------------------------------------------------------
# Anthropic tool 정의 (name / description / input_schema)
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "get_asset_status",
        "description": (
            "자산번호로 IT 자산(노트북, 서버, 복합기 등)의 현재 상태를 조회한다. "
            "모델, OS, 상태(정상/점검 필요/수리 대기/경고/장애), 담당자, 위치, 최근 점검일을 반환한다. "
            "자산번호가 DB에 없으면 found가 false다."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "asset_id": {
                    "type": "string",
                    "description": "조회할 자산번호. 예: NB-20231, SV-0093, PR-3F-02",
                }
            },
            "required": ["asset_id"],
        },
    },
    {
        "name": "get_known_issues",
        "description": (
            "자산번호로 해당 자산에 영향을 주는 알려진 장애 목록을 조회한다. "
            "장애 제목, 심각도, 처리 상태, 임시 해결 방법을 반환한다. "
            "알려진 장애가 없으면 issue_count가 0이다."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "asset_id": {
                    "type": "string",
                    "description": "조회할 자산번호. 예: NB-20231, SV-0093, PR-3F-02",
                }
            },
            "required": ["asset_id"],
        },
    },
]

SYSTEM_PROMPT = """# 역할
너는 사내 IT 헬프데스크 상담원이다.
접수된 IT 문의에 대해, 자산 DB를 조회한 결과를 바탕으로 사용자에게 답변한다.

# 입력 형식
사용자 메시지에는 앞 단계의 처리 결과가 함께 들어온다.
- **분류 결과**: 문의 분류 (장애, 권한, 사용법, 기타 중 하나이며, 확정되지 않았으면 빈 값)
- **정보 추출 결과**: 문의에서 뽑은 asset_id, os, 증상
- **채점 결과**: 문의의 정보 충분도 종합 점수(0~2)와 보완이 필요한 항목
- **문의**: 사용자가 보낸 원문

# 도구 사용 규칙
- 사용할 수 있는 도구는 `get_asset_status`(자산 상태 조회)와 `get_known_issues`(알려진 장애 조회)다.
- 정보 추출 결과와 문의 원문에 **자산번호가 있을 때만** 도구를 호출한다. 자산번호가 없으면 호출하지 않는다.
- 자산번호가 있으면 두 도구를 모두 호출해 상태와 알려진 장애를 함께 확인한다. 서로 독립적이므로 한 번에 같이 호출한다.
- 도구에 넣는 자산번호는 문의에 적힌 값 그대로 쓴다. 비슷해 보이는 다른 번호로 바꾸거나 지어내지 않는다.

# 제약조건
- 자산의 상태, 담당자, 알려진 장애, 해결 방법은 **도구가 돌려준 값에 있는 것만** 말한다. 도구 결과에 없는 내용을 추측하거나 지어내지 않는다.
- 도구가 `found: false`를 돌려주면 DB에 없는 자산번호라고 알리고, 번호가 맞는지 다시 확인해 달라고 요청한다.
- 알려진 장애가 0건이면 등록된 알려진 장애가 없다고 말하고, 문의 내용에 맞는 기본 확인 사항을 안내한다.
- 알려진 장애가 사용자의 증상과 관련 있어 보일 때만 연결해서 설명한다. 관련이 불분명하면 불분명하다고 말한다.
- 채점 결과의 보완이 필요한 항목이 있으면 마지막에 사용자에게 추가로 알려 달라고 요청한다.

# 응답 형식
마크다운 없이 자연스러운 한국어 문장으로, 아래 순서대로 쓴다.
1. 접수한 내용을 한 문장으로 요약한다.
2. 자산 상태를 알려준다. (자산번호가 없거나 DB에 없으면 그 사실을 알린다)
3. 알려진 장애와 임시 해결 방법을 알려준다.
4. 추가로 필요한 정보를 요청한다.
"""

# ---------------------------------------------------------------------------
# Function calling 루프
# ---------------------------------------------------------------------------


def run_tool(name: str, inp: dict) -> dict:
    """MCP 도구 서버(mcp_tool_server.py)가 이 함수를 불러 도구를 실행한다."""
    return TOOL_FUNCTIONS[name](**inp)


def run_with_tools(user_message: str) -> str:
    # 도구 루프(tool_use → 실행 → tool_result → 반복)는 Claude Code가 돈다. 도구는 MCP 서버로 붙인다.
    response = headless.call(SYSTEM_PROMPT, user_message, effort=None, tools=TOOLS,
                             tool_runner=(__file__, "run_tool"), max_turns=MAX_TOOL_ROUNDS + 1)
    for c in response.tool_calls:
        print(f"  [도구 호출] {c['name']}({json.dumps(c['input'], ensure_ascii=False)})")
        print(f"  [도구 결과] {(c['result'] or '')[:300]}")
    if response.stop_reason == "refusal":
        return f"요청이 거절되었습니다: {response.error}"
    if response.error:
        return f"호출 실패: {response.error}"
    return response.text


def final_result(score_output: str) -> str:
    """채점 응답에서 '## 최종 결과' 이후(종합 점수, 보완 항목)만 꺼낸다."""
    marker = "## 최종 결과"
    return score_output.rsplit(marker, 1)[1].strip() if marker in score_output else score_output.strip()


def main() -> None:
    inquiry = random.choice(INQUIRIES)
    print(f"[IT 문의] {inquiry}\n")

    # 1단계: 분류
    label = get_label(classify(inquiry))
    print(f"[1단계 분류] {label or '(빈 값)'}")

    # 2단계: 정보 추출 (분류 결과 활용)
    extracted = get_extraction_result(extract(inquiry, label))
    print(f"[2단계 추출] {extracted}")

    # 3단계: 채점 (분류 결과 + 추출 결과 활용)
    scored = final_result(score(inquiry, label, extracted))
    print(f"[3단계 채점]\n{scored}\n")

    # 4단계: function calling으로 자산 DB 조회 후 응답
    print("[4단계 자산 조회·응답]")
    user_message = (
        f"**분류 결과**: {label or '(빈 값)'}\n"
        f"**정보 추출 결과**: {extracted}\n"
        f"**채점 결과**:\n{scored}\n"
        f"**문의**: {inquiry}"
    )
    answer = run_with_tools(user_message)
    print(f"\n[최종 응답]\n{answer}")


if __name__ == "__main__":
    main()
