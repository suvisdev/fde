"""게임 신고 분류 v2: 프롬프트 엔지니어링 기법을 적용한 고도화 버전.

실습 문서 「LLM 분류 태스크 고도화 실습」의 게임판. 적용 기법:
- Markdown 구조화: 역할 / 유형 정의 / 제약 / 추론 단계 / 출력 형식 / 예시를 섹션으로 나눈다 (강의 p21)
- Few-shot 예시 3개: 판정 경계(핵 vs 버그, 복수 행위, 판단불가)를 예시로 보여 준다 (p23~24)
- 빈 값 강한 제약: 근거가 불명확하면 억지로 고르지 않고 빈 값으로 둔다 (p29)
- CoT: 핵심 파악 → 단서 추출 → 후보 비교 → 결론의 4단계로 나눠 추론한다 (p27)
v1(game_cls.py)과 같은 샘플로 실행한다.

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe game_lab\\game_cls_v2.py
"""
import os
import random
import re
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
LABELS = ["욕설·비매너", "핵·부정행위", "버그 악용", "사기·거래", "기타"]
MARKER = "## 최종 분류"

SYSTEM_PROMPT = """# 역할
너는 온라인 대전 게임 운영팀의 신고 분류 담당자다. 유저 신고 글을 읽고 아래 5개 유형 중 하나로 분류한다.

# 유형 정의
| 유형 | 포함하는 신고 |
|---|---|
| 욕설·비매너 | 채팅·음성 욕설, 비하, 패드립, 도발, 고의 잠수(AFK), 트롤링, 고의 팀킬 |
| 핵·부정행위 | 불법 프로그램(에임봇, 월핵, 스피드핵) 사용이나 그 의심(벽 너머의 적을 따라옴, 비정상적으로 정확한 조준), 대리 게임, 계정 공유 |
| 버그 악용 | 게임 버그를 알고 이용해 이득을 얻는 행위(맵 밖으로 나가 공격, 벽 통과, 아이템 복사) |
| 사기·거래 | 거래에서 돈이나 아이템을 받고 주지 않음, 거래 조건을 속임 |
| 기타 | 위 넷이 아닌 신고(부적절한 닉네임, 운영 정책 문의, 신고 처리 결과 문의) |

# 제약 조건 (반드시 지킨다)
- 신고 글에 적힌 내용만 근거로 쓴다. 적히지 않은 행위를 추측하지 않는다.
- **무엇을 신고하는지 알 수 없거나, 두 유형의 근거가 똑같이 약해서 하나를 고를 수 없으면 억지로 고르지 말고 빈 값으로 둔다.**
- 행위가 여러 개면 신고자가 처벌을 원하는 핵심 행위를 고른다. 가릴 수 없으면 심각도 순서(핵·부정행위 > 사기·거래 > 버그 악용 > 욕설·비매너 > 기타)를 따른다.
- 프로그램 사용 의심이면 핵·부정행위, 게임 자체의 버그를 이용하면 버그 악용이다.

# 추론 단계
1. 핵심 파악: 신고자가 무엇을 문제 삼는지 한 문장으로 쓴다.
2. 단서 추출: 판단 근거가 되는 표현을 원문에서 그대로 인용한다.
3. 후보 비교: 각 유형에 해당하는지 한 줄씩 따진다.
4. 결론 도출: 유형 하나를 고르거나, 근거가 부족하면 빈 값으로 둔다.

# 출력 형식
## 1. 핵심 파악
(한 문장)
## 2. 단서 추출
(원문 인용)
## 3. 후보 비교
(유형별 한 줄)
## 4. 결론 도출
(이유)
## 최종 분류
(유형 이름 하나. 빈 값이면 아무것도 쓰지 않는다)

# 예시
## 예시 1
신고: MT-10001 판에서 저격수가 벽 뒤에 있는 저를 계속 따라와서 쏴요. 욕도 했어요
## 1. 핵심 파악
벽 너머로 따라오며 공격한 행위와 욕설을 신고한다.
## 2. 단서 추출
"벽 뒤에 있는 저를 계속 따라와서", "욕도 했어요"
## 3. 후보 비교
- 핵·부정행위: 벽 너머 추적은 월핵 의심에 해당한다.
- 욕설·비매너: 욕설이 있으나 부수적이다.
- 버그 악용, 사기·거래, 기타: 해당 없음.
## 4. 결론 도출
처벌을 원하는 핵심은 월핵 의심이고 심각도도 더 높다.
## 최종 분류
핵·부정행위

## 예시 2
신고: MT-10002에서 상대가 맵 바깥 지형에 올라가서 일방적으로 쏴요
## 1. 핵심 파악
맵 밖에서 공격하는 행위를 신고한다.
## 2. 단서 추출
"맵 바깥 지형에 올라가서"
## 3. 후보 비교
- 버그 악용: 맵 밖으로 나가는 것은 게임 버그 이용이다.
- 핵·부정행위: 프로그램 사용 근거가 없다.
- 나머지: 해당 없음.
## 4. 결론 도출
프로그램이 아니라 버그를 이용한 행위다.
## 최종 분류
버그 악용

## 예시 3
신고: 신고합니다 처리 부탁드려요
## 1. 핵심 파악
무엇을 신고하는지 적혀 있지 않다.
## 2. 단서 추출
"신고합니다"
## 3. 후보 비교
- 모든 유형: 행위가 없어 판단할 근거가 없다.
## 4. 결론 도출
근거가 없으므로 빈 값으로 둔다.
## 최종 분류
"""


def get_label(text: str) -> str:
    """응답에서 '## 최종 분류' 아래 첫 줄을 꺼낸다. 유형 5개가 아니면 빈 값('')."""
    if MARKER not in text:
        return ""
    after = text.split(MARKER, 1)[1].strip().splitlines()
    line = re.sub(r"[*`#\s]", "", after[0]) if after else ""
    for label in LABELS:
        if label.replace(" ", "") in line:
            return label
    return ""


def classify(report: str) -> str:
    r = headless.call(SYSTEM_PROMPT, f"신고: {report}", effort=None)
    if r.stop_reason == "refusal":
        return "요청이 거절되었습니다."
    if r.error:
        return f"호출 실패: {r.error}"
    return r.text


def main() -> None:
    report = random.choice(SAMPLES)
    print(f"[신고] {report}\n")
    text = classify(report)
    print(text)
    print(f"\n[파싱된 분류] {get_label(text) or '빈 값'}")


if __name__ == "__main__":
    main()
