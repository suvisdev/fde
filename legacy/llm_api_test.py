"""Claude API 호출 테스트: "안녕하세요"를 보내고 응답을 출력한다.

호출은 Claude Code 헤드리스 모드(claude -p, claude_headless.py)로 한다. API 키는 쓰지 않는다.
실행:
    .\\venv\\Scripts\\python.exe llm_api_test.py
"""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")
import sys  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # fde 루트: claude_headless
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출

response = headless.call("너는 친절한 한국어 어시스턴트다.", "안녕하세요", effort=None)

if response.stop_reason == "refusal":
    print("요청이 거절되었습니다:", response.error)
elif response.error:
    print("호출 실패:", response.error)
else:
    print(response.text)
