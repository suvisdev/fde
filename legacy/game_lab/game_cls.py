"""게임 신고 분류 v1 (베이스라인): 신고 글을 유형 5개 중 하나로 판별한다.

실습 문서 「LLM API로 분류 문제 실습」의 게임판. 일부러 가장 단순하게 만든다.
- system prompt 한 줄, 출력 형식 지정 없음, 자연어 응답
- 가상 신고를 코드에 넣어 두고 실행할 때마다 하나를 무작위로 고른다

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe game_lab\\game_cls.py
"""
import os
import random
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

MODEL = "claude-haiku-5-5"  # CLAUDE.md: 개발 시 API는 Haiku 5.5만 사용

SYSTEM_PROMPT = "너는 게임 운영팀 직원이다. 유저 신고를 읽고 욕설·비매너, 핵·부정행위, 버그 악용, 사기·거래, 기타 중 무엇인지 판별해서 답해라."

# 가상 신고 샘플. 매치(MT-)·거래(TR-) 번호와 닉네임은 archive/fps_db.json(FPS판)의 가상 데이터와 맞췄다.
# v2·추출·스코어링·function calling 실습도 이 목록을 "동일한 예제"로 쓴다.
SAMPLES = [
    "MT-58213 판에서 불꽃난다가 벽 너머로 계속 헤드샷 맞춰요. 21시쯤이었고 리플레이 있어요",
    "MT-58213 판에서 상대팀 한 명이 핵 쓰는 것 같은데 닉은 기억 안 나요",
    "MT-60457 판에서 xXSniperXx가 계속 패드립하고 욕했어요. 저녁 7시 반쯤이고 채팅 스샷 있습니다",
    "xXSniperXx 신고요",
    "MT-61002 판에서 버그헌터가 맵 밖으로 나가서 벽 뚫고 쏴요",
    "MT-62790에서 초보탈출이 계속 같은 팀인 저를 쐈어요. 팀킬만 5번 넘게 함",
    "TR-7781 거래에서 감자도둑한테 5만 골드 보냈는데 스킨을 안 줘요",
    "감자도둑이랑 거래했는데 돈만 받고 아이템을 안 줬어요. 거래번호는 TR-7815입니다",
    "MT-62018 판에서 Raven이 핵 쓰는 것 같고 채팅으로 놀리기까지 했어요",
    "닉네임이 욕설인 유저가 있어요. 닉이 '느금마'로 시작해요",
    "제 신고는 어떻게 처리됐나요? 지난주에 넣었는데 답이 없네요",
    "이 사람 좀 봐주세요",
]


def classify(report: str) -> str:
    r = headless.call(SYSTEM_PROMPT, report, effort=None)
    if r.stop_reason == "refusal":
        return "요청이 거절되었습니다."
    if r.error:
        return f"호출 실패: {r.error}"
    return r.text


def main() -> None:
    report = random.choice(SAMPLES)
    print(f"[신고] {report}\n")
    print(f"[분류 결과]\n{classify(report)}")


if __name__ == "__main__":
    main()
