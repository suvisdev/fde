"""IT 문의 정보 완성도 채점 테스트: 문의의 정보 완성도를 0~2점으로 LLM이 알아서 판정한다.

호출은 Claude Code 헤드리스 모드(claude -p, claude_headless.py)로 한다. API 키는 쓰지 않는다.
실행:
    .\\venv\\Scripts\\python.exe llm_scoring.py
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

SYSTEM_PROMPT = "IT 문의의 정보 완성도를 0~2점으로 판정해줘."

INQUIRIES = [
    "안 돼요.",
    "컴퓨터가 이상해요. 확인 좀 해주세요.",
    "VPN이 안 됩니다.",
    "오늘 아침부터 VPN 연결이 안 돼요.",
    "엑셀 파일이 안 열려요. 어떻게 하죠?",
    "노트북에서 Windows 11 업데이트 후 Wi-Fi가 계속 끊깁니다. 어제 오후 3시부터 발생했고, "
    "재부팅과 드라이버 재설치를 해봤지만 같은 증상입니다. 자산번호는 NB-20231, 위치는 본사 5층입니다.",
    "영업팀 공유 폴더(\\\\fs01\\sales)에 읽기 권한을 신청합니다. 사번 E10234, 소속 영업2팀, "
    "사유는 신규 입사로 인한 업무 자료 열람이며, 승인자는 팀장 김OO님입니다.",
    "프린터 출력이 안 돼요. 3층 복합기인데 어제부터 그래요.",
    "그룹웨어 결재 화면에서 첨부파일 업로드 시 'Error 413'이 뜹니다. 크롬 최신 버전, "
    "파일 크기는 약 25MB이고 사내 PC에서만 발생합니다. 오늘 오전 10시경부터 계속됩니다.",
    "메일 서명에 로고 넣는 법 알려주세요.",
]


def main() -> None:
    inquiry = random.choice(INQUIRIES)
    print(f"[IT 문의] {inquiry}\n")

    response = headless.call(SYSTEM_PROMPT, inquiry, effort=None)

    if response.stop_reason == "refusal":
        print("요청이 거절되었습니다:", response.error)
        return

    answer = response.text
    print(f"[채점 결과] {answer}")


if __name__ == "__main__":
    main()
