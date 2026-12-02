"""IT 문의 정보 추출 테스트: 문의에서 asset_id, os, 증상을 뽑아 자연어로 응답한다.

호출은 Claude Code 헤드리스 모드(claude -p, claude_headless.py)로 한다. API 키는 쓰지 않는다.
실행:
    .\\venv\\Scripts\\python.exe llm_extract.py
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

SYSTEM_PROMPT = (
    "IT 문의에서 asset_id, os, 증상을 추출해서 자연스러운 한국어 문장으로 알려줘. "
    "문의에 없는 정보는 없다고 말해줘."
)

INQUIRIES = [
    "자산번호 NB-20231 노트북인데 Windows 11 업데이트 후부터 Wi-Fi가 계속 끊깁니다.",
    "맥북(자산번호 MB-0457) macOS Sonoma에서 VPN 클라이언트가 실행되자마자 종료돼요.",
    "PC 자산번호 DT-10882, Windows 10 쓰는데 부팅하고 10분쯤 지나면 화면이 파랗게 변하면서 재부팅돼요.",
    "회의실 TV 연결이 안 돼요. 어제부터 그래요.",
    "제 노트북 NB-30915가 너무 느려요. OS는 잘 모르겠어요.",
    "Ubuntu 22.04 개발 서버(자산번호 SV-0093)에서 디스크 용량이 가득 찼다는 경고가 계속 뜹니다.",
    "엑셀이 자꾸 멈춰요. 자산번호는 NB-11204이고 Windows 11입니다.",
    "프린터 PR-3F-02 출력이 안 돼요. 대기 상태로만 있어요.",
]


def main() -> None:
    inquiry = random.choice(INQUIRIES)
    print(f"[IT 문의] {inquiry}\n")

    response = headless.call(SYSTEM_PROMPT, inquiry, effort=None)

    answer = response.text
    print(f"[추출 결과] {answer}")


if __name__ == "__main__":
    main()
