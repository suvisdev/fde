"""게임 신고 스코어링 v2: 분류 → 추출 → 채점 chaining + 상세 Rubric 다지표 채점.

실습 문서 「LLM 스코어링 고도화 실습」의 게임판. 적용 기법:
- 앞 단계 기법 전부: Markdown 구조화, CoT, few-shot, 근거 없으면 빈 값
- Chaining: game_cls_v2(분류) → game_extract_v2(추출) 결과를 채점 입력으로 쓴다
- Rubric (강의 p28): "정보가 충분한가" 하나 대신 운영자 처리에 필요한 지표 7개를 0/1/2점 기준표로 채점한다
- 종합 점수는 모델의 감이 아니라 지표 점수로 규칙 계산한다

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe game_lab\\game_scoring_v2.py
"""
import os
import random
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent))
from game_cls import SAMPLES  # noqa: E402
from game_extract_v2 import run as classify_and_extract  # noqa: E402

load_dotenv(Path(__file__).resolve().parents[2] / ".env")
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

MODEL = "claude-haiku-5-5"

SYSTEM_PROMPT = """# 역할
너는 게임 운영팀의 신고 품질 평가 담당자다. 신고 글이 운영자가 바로 조사할 수 있을 만큼 정보를 갖췄는지 지표별로 채점한다.

# 입력
- **선행 분류 결과**: 욕설·비매너, 핵·부정행위, 버그 악용, 사기·거래, 기타 중 하나. 확정되지 않았으면 빈 값
- **정보 추출 결과**: game_id, 대상, 내용, 시점, 증거 (없으면 "없음")
- **신고 글**: 원문. 점수의 근거는 반드시 원문에서 인용한다

# 채점 지표 (Rubric)
## S1 대상 특정 (적용: 모든 분류)
- 2점: 신고 대상 닉네임이 하나로 특정된다
- 1점: 대상을 짐작할 단서는 있으나 닉네임이 없다("상대팀 저격수")
- 0점: 대상 정보가 전혀 없다

## S2 매치·거래 식별 (적용: 기타를 뺀 모든 분류)
- 2점: 매치 번호(MT-) 또는 거래 번호(TR-)가 있다
- 1점: 번호는 없지만 판을 좁힐 단서가 있다("어제 마지막 랭크 판")
- 0점: 기록을 찾을 단서가 없다

## S3 행위의 구체성 (적용: 모든 분류)
- 2점: 무슨 행위를 했는지 구체적이다("벽 너머로 따라와 헤드샷")
- 1점: 행위의 종류만 있다("핵 같아요", "욕했어요")
- 0점: 행위가 없다("신고합니다"). **S3이 0점이면 종합 점수는 무조건 0점이다**

## S4 발생 시점 (적용: 기타를 뺀 모든 분류)
- 2점: 날짜나 시각이 있다
- 1점: 대략적인 시점만 있다("아까", "어제")
- 0점: 시점 정보가 없다

## S5 증거 자료 (적용: 기타를 뺀 모든 분류)
- 2점: 스크린샷·영상·채팅 로그 등 증거를 가지고 있다고 밝힌다
- 1점: 목격자나 정황만 있다("다른 팀원도 봤어요")
- 0점: 증거 언급이 없다

## S6 유형별 필수 정보 (적용: 분류가 있을 때. 분류가 빈 값이면 빈 값)
| 분류 | 필수 정보 |
|---|---|
| 핵·부정행위 | 의심 근거가 된 구체적 장면(벽 너머 추적, 비정상 조준 등) |
| 욕설·비매너 | 발언 내용이나 행위 장면, 채팅·음성 구분 |
| 버그 악용 | 버그의 위치나 방식(맵 밖, 벽 통과 등) |
| 사기·거래 | 거래 물품, 금액, 받지 못한 것 |
| 기타 | 무엇을 요청하거나 문의하는지 |
- 2점: 필수 정보가 모두 있다 / 1점: 일부만 있다 / 0점: 없다

## S7 신고 명확성 (적용: 모든 분류)
- 2점: 한 건의 신고로 명확하게 읽히고 모호한 지시어가 없다
- 1점: 여러 건이 섞였거나 "그 사람", "저번 그거" 같은 지시어가 있다
- 0점: 무엇을 원하는지 읽히지 않는다

# 제약 조건 (반드시 지킨다)
- 지표가 분류에 적용되지 않으면 점수를 매기지 말고 **빈 값**으로 둔다. 빈 값은 '점수' 뒤에 아무것도 쓰지 않는 것이다.
- 정보가 아예 없는 것은 근거가 불분명한 것이 아니라 **0점의 근거**다.
- 추출 결과가 원문과 다르면 원문을 따른다. 원문에 없는 내용으로 점수를 올리지 않는다.

# 종합 점수 규칙
n = 점수를 매긴 지표 수, S = 점수 합, R = S ÷ (2 × n)
- S3 = 0이면 0점
- R ≥ 0.75이면 2점 (바로 조사 가능)
- R < 0.3이면 0점 (조사 불가, 재문의 필요)
- 나머지는 1점 (보완하면 조사 가능)

# 추론 단계
1. 입력 확인: 분류에 따라 적용할 지표와 빈 값 지표를 가른다.
2. 지표별 채점: 원문을 인용하고 기준표에 맞춰 점수를 정한다.
3. 합산: n, S, R을 계산하고 규칙을 적용한다.
4. 검증: 원문에 없는 근거를 쓰지 않았는지, 계산이 맞는지 확인한다.

# 출력 형식
## 1. 입력 확인
## 2. 지표별 채점
- S1 대상 특정: (근거 인용) → 점수 (숫자 또는 빈 값)
- S2 매치·거래 식별: ... → 점수
- S3 행위의 구체성: ... → 점수
- S4 발생 시점: ... → 점수
- S5 증거 자료: ... → 점수
- S6 유형별 필수 정보: ... → 점수
- S7 신고 명확성: ... → 점수
## 3. 합산
## 4. 검증
## 최종 결과
종합 점수: (0, 1, 2 중 하나)
보완 요청: (운영자가 신고자에게 추가로 물어볼 것. 없으면 "없음")

# 예시
선행 분류 결과: 욕설·비매너
정보 추출 결과: game_id=MT-10003, 대상=먹구름, 내용=경기 중 계속 욕설, 시점=어제 밤 10시쯤, 증거=없음
신고 글: MT-10003 판에서 같은 팀 먹구름님이 계속 욕했어요. 핑크곰님도 봤어요. 어제 밤 10시쯤
## 1. 입력 확인
분류가 욕설·비매너이므로 S1~S7 모두 적용한다.
## 2. 지표별 채점
- S1 대상 특정: "먹구름님"으로 특정된다. → 점수 2
- S2 매치·거래 식별: "MT-10003"이 있다. → 점수 2
- S3 행위의 구체성: "계속 욕했어요"는 행위 종류만 있고 발언 내용이 없다. → 점수 1
- S4 발생 시점: "어제 밤 10시쯤"이 있다. → 점수 2
- S5 증거 자료: "핑크곰님도 봤어요"로 목격자만 있다. → 점수 1
- S6 유형별 필수 정보: 발언 내용과 채팅·음성 구분이 없다. → 점수 0
- S7 신고 명확성: 한 건의 신고로 명확하다. → 점수 2
## 3. 합산
n = 7, S = 2+2+1+2+1+0+2 = 10, R = 10 ÷ 14 = 0.71. S3이 0이 아니고 0.3 ≤ R < 0.75이므로 1점이다.
## 4. 검증
모든 점수는 원문 인용에 근거했고 계산이 맞다.
## 최종 결과
종합 점수: 1
보완 요청: 어떤 욕설을 했는지(발언 내용), 채팅인지 음성인지, 채팅 스크린샷이 있는지 물어본다.
"""


def get_total(text: str):
    m = re.search(r"종합\s*점수\s*[:：]\s*\**\s*([0-2])", text.split("## 최종 결과")[-1])
    return int(m.group(1)) if m else None


def format_extraction(fields: dict) -> str:
    return ", ".join(f"{k}={v or '없음'}" for k, v in fields.items())


def score(report: str, label: str, fields: dict) -> str:
    user = f"선행 분류 결과: {label or '빈 값'}\n정보 추출 결과: {format_extraction(fields)}\n신고 글: {report}"
    r = headless.call(SYSTEM_PROMPT, user, effort=None)
    if r.stop_reason == "refusal":
        return "요청이 거절되었습니다."
    if r.error:
        return f"호출 실패: {r.error}"
    return r.text


def run(report: str) -> dict:
    """분류 → 추출 → 채점. game_fc.py가 이 결과를 이어받는다."""
    label, fields, _ = classify_and_extract(report)
    text = score(report, label, fields)
    return {"label": label, "fields": fields, "score_text": text, "total": get_total(text)}


def main() -> None:
    report = random.choice(SAMPLES)
    print(f"[신고] {report}\n")
    r = run(report)
    print(f"[1단계 분류] {r['label'] or '빈 값'}")
    print(f"[2단계 추출] {format_extraction(r['fields'])}\n")
    print(f"[3단계 채점]\n{r['score_text']}\n")
    print(f"[파싱된 종합 점수] {r['total']}")


if __name__ == "__main__":
    main()
