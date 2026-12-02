"""게임 신고 정보 추출 v2: 시스템 프롬프트 고도화 + 분류 결과 chaining.

실습 문서 「LLM 정보 추출 고도화 실습」의 게임판. 적용 기법:
- Markdown 구조화, CoT 추론 단계, few-shot 예시(추론 과정 포함)
- 없는 정보 판단: 원문에 없으면 "없음". 신고자·목격자를 대상으로 착각하지 않는다 (강의 p29)
- Chaining: 먼저 game_cls_v2로 분류하고, 그 결과를 추출 프롬프트에 넣는다 (p26)
  분류를 알면 "사기·거래면 TR- 번호, 대전 신고면 MT- 번호"처럼 무엇을 찾을지 좁힐 수 있다.

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe game_lab\\game_extract_v2.py
"""
import os
import random
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from game_cls import SAMPLES  # noqa: E402
from game_cls_v2 import classify, get_label  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

MODEL = "claude-haiku-5-5"
FIELDS = ["game_id", "대상", "내용", "시점", "증거"]

SYSTEM_PROMPT = """# 역할
너는 게임 운영팀의 신고 정보 정리 담당자다. 신고 글과 선행 분류 결과를 받아 운영자가 기록을 조회하는 데 필요한 정보를 뽑는다.

# 입력
- **선행 분류 결과**: 욕설·비매너, 핵·부정행위, 버그 악용, 사기·거래, 기타 중 하나. 확정되지 않았으면 빈 값
- **신고 글**: 유저가 쓴 원문

# 추출할 필드
| 필드 | 뜻 | 규칙 |
|---|---|---|
| game_id | 매치 번호(MT-숫자 5자리) 또는 거래 번호(TR-숫자 4자리) | 원문에 있는 형식 그대로. 분류가 사기·거래면 TR-, 대전 중 행위면 MT- 번호를 우선 찾는다 |
| 대상 | 신고당한 유저의 닉네임 | 조사·호칭("가", "이", "님", "한테")은 뗀다. 신고자 본인과 목격자는 대상이 아니다 |
| 내용 | 대상이 한 행위 | 한 문장으로 요약 |
| 시점 | 발생 시각·날짜 | 원문 표현 그대로("저녁 7시 반쯤") |
| 증거 | 신고자가 가진 증거 | 스크린샷, 영상(리플레이), 채팅 로그 등 원문에 언급된 것만 |

# 제약 조건 (반드시 지킨다)
- **원문에 없는 값은 지어내지 말고 "없음"으로 쓴다.** 그럴듯해 보여도 추측하지 않는다.
- "닉은 기억 안 나요"처럼 대상을 모른다고 하면 대상은 "없음"이다.
- 선행 분류 결과는 무엇을 찾을지 좁히는 데만 쓴다. 분류와 원문이 다르면 원문을 따른다.

# 추론 단계
1. 분류 확인: 선행 분류 결과에 따라 어떤 번호와 정보를 찾을지 정한다.
2. 후보 찾기: 원문에서 번호·닉네임·시각·증거 후보를 인용한다.
3. 검증: 형식이 맞는지, 신고자·목격자가 아닌지, 원문에 실제로 있는지 확인한다.

# 출력 형식
## 1. 분류 확인
## 2. 후보 찾기
## 3. 검증
## 최종 결과
- game_id: (값 또는 없음)
- 대상: (값 또는 없음)
- 내용: (한 문장)
- 시점: (값 또는 없음)
- 증거: (값 또는 없음)

# 예시
## 예시 1
선행 분류 결과: 욕설·비매너
신고 글: MT-10003 판에서 같은 팀 먹구름님이 계속 욕했어요. 핑크곰님도 봤어요. 어제 밤 10시쯤
## 1. 분류 확인
욕설·비매너이므로 매치 번호(MT-)와 욕한 유저를 찾는다.
## 2. 후보 찾기
번호 "MT-10003", 닉네임 "먹구름님", "핑크곰님", 시점 "어제 밤 10시쯤"
## 3. 검증
- 핑크곰은 "봤어요"라고 했으므로 목격자다. 대상은 먹구름이고 호칭 "님"을 뗀다.
- 증거 자료 언급은 없다.
## 최종 결과
- game_id: MT-10003
- 대상: 먹구름
- 내용: 경기 중 계속 욕설을 했다
- 시점: 어제 밤 10시쯤
- 증거: 없음

## 예시 2
선행 분류 결과: 사기·거래
신고 글: 거래로 3만 골드 줬는데 아이템을 안 보내요. 상대 닉은 기억이 안 나고 거래 번호는 TR-1234요
## 1. 분류 확인
사기·거래이므로 거래 번호(TR-)를 찾는다.
## 2. 후보 찾기
번호 "TR-1234", 닉네임은 "기억이 안 나고"
## 3. 검증
- 대상 닉네임을 모른다고 했으므로 지어내지 않는다.
## 최종 결과
- game_id: TR-1234
- 대상: 없음
- 내용: 골드를 받고 아이템을 보내지 않았다
- 시점: 없음
- 증거: 없음
"""


def parse_result(text: str) -> dict:
    """'## 최종 결과' 아래 '- 필드: 값' 줄을 dict로. '없음'은 None."""
    out = {f: None for f in FIELDS}
    body = text.split("## 최종 결과", 1)[1] if "## 최종 결과" in text else ""
    for line in body.splitlines():
        m = re.match(r"^\s*[-*]\s*\**([^:：*]+)\**\s*[:：]\s*(.*)$", line)
        if m and m.group(1).strip() in out:
            v = m.group(2).strip().strip("*`")
            out[m.group(1).strip()] = None if v in ("", "없음", "-") else v
    return out


def extract(report: str, label: str) -> str:
    user = f"선행 분류 결과: {label or '빈 값'}\n신고 글: {report}"
    r = headless.call(SYSTEM_PROMPT, user, effort=None)
    if r.stop_reason == "refusal":
        return "요청이 거절되었습니다."
    if r.error:
        return f"호출 실패: {r.error}"
    return r.text


def run(report: str) -> tuple[str, dict, str]:
    """분류 → 추출 chaining. 반환: (분류, 추출 dict, 추출 원문)"""
    label = get_label(classify(report))
    text = extract(report, label)
    return label, parse_result(text), text


def main() -> None:
    report = random.choice(SAMPLES)
    print(f"[신고] {report}\n")
    label, fields, text = run(report)
    print(f"[1단계 분류] {label or '빈 값'}\n")
    print(f"[2단계 추출]\n{text}\n")
    print("[파싱된 추출 결과]", fields)


if __name__ == "__main__":
    main()
