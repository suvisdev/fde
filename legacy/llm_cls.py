"""IT 문의 분류 테스트: 문의를 장애/권한/사용법/기타 중 하나로 판별해 자연어로 응답한다.

호출은 Claude Code 헤드리스 모드(claude -p, claude_headless.py)로 한다. API 키는 쓰지 않는다.
실행:
    .\\venv\\Scripts\\python.exe llm_cls.py
"""

import os
import random
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
import sys  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # fde 루트: claude_headless
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출

MODEL = "claude-haiku-5-5"

SYSTEM_PROMPT = """너는 사내 IT 헬프데스크의 문의 분류 담당자다.
사용자가 IT 문의를 보내면 그 문의가 아래 4가지 중 어디에 해당하는지 판별한다.

- 장애: 시스템, 장비, 네트워크, 서비스가 고장 나거나 동작하지 않는 문제
- 권한: 계정, 접근 권한, 권한 신청이나 변경, 승인과 관련된 문의
- 사용법: 시스템이나 프로그램을 어떻게 쓰는지 묻는 문의
- 기타: 위 세 가지에 속하지 않는 문의

응답 규칙:
- 마크다운, 목록, JSON 같은 형식 없이 자연스러운 한국어 문장으로만 답한다.
- 분류 결과(장애, 권한, 사용법, 기타 중 하나)를 분명히 말하고, 그렇게 판단한 이유를 한두 문장으로 덧붙인다.
"""

INQUIRIES = [
    "오늘 아침부터 사내 VPN이 연결이 안 돼서 재택으로 일을 못 하고 있어요.",
    "신규 입사자인데 공유 드라이브 영업팀 폴더에 접근할 수 있게 해주세요.",
    "엑셀에서 피벗 테이블 만드는 방법을 알려주실 수 있을까요?",
    "회의실 예약 시스템에 접속하면 계속 500 에러가 뜹니다.",
    "퇴사한 팀원 계정을 제 팀 관리자 권한으로 정리하려면 어떻게 신청하나요?",
    "Teams에서 화면 공유할 때 발표자 노트를 같이 보는 방법이 있나요?",
    "노트북 지급 신청은 어느 부서에 문의해야 하나요?",
    "프린터에서 출력을 누르면 대기 상태로만 있고 인쇄가 안 됩니다.",
    "그룹웨어 결재 라인에 제 부서장을 추가할 수 있는 권한을 받고 싶어요.",
    "사내 메일 서명에 로고 이미지를 넣는 방법이 궁금합니다.",
]


def main() -> None:
    inquiry = random.choice(INQUIRIES)
    print(f"[IT 문의] {inquiry}\n")

    response = headless.call(SYSTEM_PROMPT, inquiry, effort=None)

    if response.stop_reason == "refusal":
        print("요청이 거절되었습니다:", response.error)
        return

    answer = response.text
    print(f"[분류 응답] {answer}")


if __name__ == "__main__":
    main()
