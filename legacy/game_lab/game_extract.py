"""게임 신고 정보 추출 v1 (베이스라인): 신고에서 매치·거래 번호, 신고 대상, 신고 내용을 뽑는다.

실습 문서 「LLM 정보 추출 실습」의 게임판(IT의 asset_id·os·증상 → game_id·대상·내용).
최대한 단순하게, 응답도 자연어로 받는다.

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe game_lab\\game_extract.py
"""
import os
import random
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from game_cls import SAMPLES  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

MODEL = "claude-haiku-5-5"

SYSTEM_PROMPT = "너는 게임 운영팀 직원이다. 유저 신고에서 매치 또는 거래 번호(game_id), 신고 대상 닉네임, 신고 내용을 뽑아서 알려줘."


def extract(report: str) -> str:
    r = headless.call(SYSTEM_PROMPT, report, effort=None)
    if r.stop_reason == "refusal":
        return "요청이 거절되었습니다."
    if r.error:
        return f"호출 실패: {r.error}"
    return r.text


def main() -> None:
    report = random.choice(SAMPLES)
    print(f"[신고] {report}\n")
    print(f"[추출 결과]\n{extract(report)}")


if __name__ == "__main__":
    main()
