"""게임 신고 스코어링 v1 (베이스라인): 신고 정보 완성도를 0~2점으로 판정한다.

실습 문서 「LLM Scoring Task」의 게임판. 채점 기준·설명·출력 형식을 주지 않고
LLM이 알아서 점수를 매기게 한다. 기준이 없으면 무엇이 흔들리는지 보는 것이 목적이다.

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe game_lab\\game_scoring.py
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

SYSTEM_PROMPT = "너는 게임 운영팀 직원이다. 유저 신고를 읽고 운영자가 처리하기에 정보가 얼마나 충분한지 0~2점으로 판정해라."


def score(report: str) -> str:
    r = headless.call(SYSTEM_PROMPT, report, effort=None)
    if r.stop_reason == "refusal":
        return "요청이 거절되었습니다."
    if r.error:
        return f"호출 실패: {r.error}"
    return r.text


def main() -> None:
    report = random.choice(SAMPLES)
    print(f"[신고] {report}\n")
    print(f"[완성도 판정]\n{score(report)}")


if __name__ == "__main__":
    main()
