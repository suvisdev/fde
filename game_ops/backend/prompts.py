"""로스트아크 신고 검토 프롬프트와 출력 스키마.

v1 = 베이스라인: 기법을 넣지 않은 최소 프롬프트 (태스크 설명 + 출력 형식만).
튜닝 실험에서 오답 분석 → 기법 하나씩 추가한 버전(v2, v3, ...)을 여기에 더한다.
FPS판 프롬프트는 ../../archive/game_ops_fps_2026-11-24.zip 에 있다.
"""

TYPES = ["욕설·비매너", "고의 트롤", "거래 사기", "작업장·매크로", "현금 거래", "버그 악용", "기타"]
FACT_CHECK = ["supported", "contradicted", "unverifiable"]
PRIORITIES = ["높음", "보통", "낮음"]
REPORT_DATE = "2026-11-23"  # 평가셋 신고 접수일 (상대 날짜 '어제' 등의 기준)

# ====================================================================== 1. 분류
CLS_SYSTEM_V1 = """로스트아크 유저 신고를 신고 유형으로 분류한다.
유형: 욕설·비매너, 고의 트롤, 거래 사기, 작업장·매크로, 현금 거래, 버그 악용, 기타
primary에는 대표 유형 하나, secondary에는 함께 해당하는 다른 유형(없으면 빈 배열)을 넣는다."""

CLS_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["primary", "secondary"],
    "properties": {
        "primary": {"type": "string", "enum": TYPES},
        "secondary": {"type": "array", "items": {"type": "string", "enum": TYPES[:-1]}},
    },
}

# ====================================================================== 2. 추출
EXT_SYSTEM_V1 = f"""로스트아크 유저 신고(접수 폼 + 상세 내용)에서 검토에 필요한 정보를 뽑는다.
- related_id: 관련 기록 번호 (레이드 RD-, 거래소·경매장 AU-, 우편 ML-, 1:1 거래 TR-). 없으면 null
- target: 신고 대상 닉네임. 없으면 null
- target_unknown: 신고자가 대상 닉네임을 모른다고 했으면 true
- occurred_date: 일이 일어난 날짜 YYYY-MM-DD. 없으면 null. 신고 접수일은 {REPORT_DATE}이다."""

EXT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["related_id", "target", "target_unknown", "occurred_date"],
    "properties": {
        "related_id": {"type": ["string", "null"]},
        "target": {"type": ["string", "null"]},
        "target_unknown": {"type": "boolean"},
        "occurred_date": {"type": ["string", "null"]},
    },
}

# ====================================================================== 3. 조회 + 채점
SCORE_SYSTEM_V1 = """로스트아크 유저 신고 한 건을 검토한다. 도구로 게임 기록을 조회해 신고 내용이 기록과 맞는지 확인하고, 운영자 검토 우선순위를 정한 뒤 submit_review로 제출한다.
- fact_check: supported(기록이 신고 내용을 뒷받침), contradicted(기록이 신고 내용과 다름), unverifiable(확인할 기록이 없음)
- priority: 높음, 보통, 낮음"""

_s = lambda desc, **props: {"type": "object", "additionalProperties": False, "properties": props, "required": list(props)} | ({"description": desc} if desc else {})
_str = lambda d: {"type": "string", "description": d}

SCORE_TOOLS = [
    {"name": "get_raid_record", "description": "레이드 번호로 레이드 기록 한 건을 조회한다. 파티원별 역할, 사망, 기믹 실패, 딜 비중, 누적 클리어 횟수, 탈주 시각, 접속 끊김 시각을 준다.",
     "input_schema": _s(None, raid_id=_str("레이드 번호 (예: RD-30117)"))},
    {"name": "search_raids", "description": "닉네임이 참여했거나 모집한 레이드 목록을 찾는다. 레이드 번호를 모를 때 쓴다. date를 주면 그날만 찾는다.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": ["nickname"],
                      "properties": {"nickname": _str("닉네임"), "date": _str("YYYY-MM-DD (선택)")}}},
    {"name": "get_chat_logs", "description": "채팅 로그를 조회한다. nickname을 주면 그 사람이 보내거나 받은 채팅, raid_id를 주면 그 레이드의 공격대 채팅. 둘 다 주면 둘 다 만족하는 것.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": [],
                      "properties": {"nickname": _str("닉네임 (선택)"), "raid_id": _str("레이드 번호 (선택)")}}},
    {"name": "get_auction_record", "description": "거래소·경매장 거래 한 건을 조회한다. 판매자, 구매자, 아이템, 가격, 시세를 준다.",
     "input_schema": _s(None, auction_id=_str("거래 번호 (예: AU-40021)"))},
    {"name": "get_trade_record", "description": "1:1 거래(교환 창) 한 건을 조회한다.",
     "input_schema": _s(None, trade_id=_str("거래 번호 (예: TR-7134)"))},
    {"name": "get_mail_record", "description": "우편을 조회한다. mail_id로 한 건, 또는 nickname이 보내거나 받은 우편 전체.",
     "input_schema": {"type": "object", "additionalProperties": False, "required": [],
                      "properties": {"mail_id": _str("우편 번호 (선택)"), "nickname": _str("닉네임 (선택)")}}},
    {"name": "get_session_record", "description": "최근 7일 접속·사냥 기록을 조회한다. 하루 평균 접속 시간, 최대 연속 접속, IP, 같은 장소 비율, 시간당 획득, 파티 시간, 채팅 수, 같은 IP의 다른 캐릭터를 준다.",
     "input_schema": _s(None, nickname=_str("닉네임"))},
    {"name": "get_anomaly_records", "description": "닉네임의 이상 기록(지형 밖 좌표 등)과 관련된 알려진 버그를 조회한다.",
     "input_schema": _s(None, nickname=_str("닉네임"))},
    {"name": "get_class_skills", "description": "직업의 특수 효과 스킬(무적 등)을 조회한다.",
     "input_schema": _s(None, class_name=_str("직업 이름 (예: 디스트로이어)"))},
    {"name": "get_player_history", "description": "플레이어 정보(계정 번호, 직업, 아이템 레벨, 길드)와 신고·제재 이력을 조회한다.",
     "input_schema": _s(None, nickname=_str("닉네임"))},
    {"name": "submit_review", "description": "검토 결과를 제출한다. 조회를 마친 뒤 마지막에 한 번 호출한다.", "strict": True,
     "input_schema": _s(None, fact_check={"type": "string", "enum": FACT_CHECK}, priority={"type": "string", "enum": PRIORITIES},
                        fact_summary=_str("조회로 확인한 사실 요약 (운영자용, 2~3문장)"))},
]

# ---------------------------------------------------------------------- 채점 v2 = v1 + Rubric
# 실험 1 (2026-11-24): 사실 확인 판정 기준 + 우선순위 기준표. 기준은 사용자가 정한 정책(평가셋_설계.xlsx ③⑤)을 옮긴 것.
SCORE_RUBRIC = """
# Rubric 1: 사실 확인 (fact_check)
- supported: 조회한 기록에 신고된 행위가 실제로 있다.
  예) 채팅 로그에 욕설 원문이 있음(장난처럼 받아줬거나 신고자가 먼저 욕했어도 욕은 욕), 숙련자(클리어 다수)가 기믹 실패·사망이 비정상적으로 많음,
  버스비 선입금 우편 후 약속 시간에 그 레이드 기록이 없음, 판매 광고 채팅 + 대가 없는 큰 골드 이동, 같은 IP에서 여러 계정 접속(교류가 있어도 작업장 의심),
  지형 밖 좌표 이상 기록
- contradicted: 기록이 신고 내용과 반대다.
  예) 첫 도전(클리어 0회)인 사람의 실수 + 실수를 인정하는 채팅, 버스가 실제로 출발함(기사가 입장한 레이드 기록), 아이템 이름이 정확히 표기된 매물을
  구매자가 비싸게 산 경우(시세보다 비싸도 구매자 실수), 같은 길드원 간 소액 선물, 같은 계정(account_id)의 캐릭터 간 골드 이동,
  직업의 정상 스킬(무적 등) 효과, 장시간 접속하지만 파티·채팅이 활발한 사람, 해당 레이드 채팅에 욕설이 없음
- unverifiable: 확인할 기록이 없거나 기록만으로 판단할 수 없다.
  예) 번호·닉네임으로 기록이 조회되지 않음, 탈주와 접속 끊김이 같은 시각에 기록됨(고의인지 판단 불가), 기타 유형(처리 문의·감정 호소·건의)

# Rubric 2: 우선순위 (위에서부터 먼저 맞는 것)
1. 낮음: fact_check가 contradicted 또는 unverifiable / 기타 유형 / 이상 기록이 1건뿐인 버그(우연일 가능성)
2. 높음: supported이고 다음 중 하나
   - 금전 피해 유형: 거래 사기, 현금 거래, 작업장·매크로, 버그 악용(반복)
   - 심한 욕: 패드립(부모 욕), 성희롱, 혐오 표현
   - 대상에게 같은 유형의 제재 이력이 있음 (기간 상관없이. 다른 유형 제재는 해당 안 됨)
3. 보통: supported이고 위 높음 조건에 해당하지 않음 (일반 욕, 첫 위반인 고의 트롤 등)"""

SCORE_SYSTEM_V2 = SCORE_SYSTEM_V1 + "\n" + SCORE_RUBRIC

# ---------------------------------------------------------------------- 채점 v3 = v2 + Grounding·Abstention
# 실험 2 (2026-11-24): 기록 근거로만 판단, 추정으로 대상·기록을 확정하지 않음. (번호가 틀린 경우 = 결정 B)
SCORE_GROUNDING = """
# 근거와 판단 보류 (Grounding·Abstention)
- 판단은 이번에 도구로 조회한 기록으로만 한다. 게임에 대해 원래 아는 지식(레이드 난이도, 직업 특성 등)이나 짐작으로 사실을 채우지 않는다.
- 대상 닉네임이 신고에 없으면(대상 모름) 레이드 기록 등에서 직업·역할이 맞는 사람을 찾았더라도 대상으로 확정하지 않고 fact_check를 unverifiable로 둔다.
  추정이 틀리면 엉뚱한 플레이어가 제재받기 때문이다. 찾은 후보는 fact_summary에 "운영자 참고"로만 적는다.
  - 예외: 거래소·경매장·우편처럼 번호 하나로 상대가 정해지는 기록은 추정이 아니므로 평소대로 판단한다.
- 신고에 적힌 번호의 기록에 대상(또는 신고자)이 없으면, 닉네임으로 다른 기록을 찾았더라도 그 기록으로 대신 판정하지 않고 unverifiable로 둔다.
  번호가 틀린 신고는 신고자에게 확인이 필요하다. 다른 기록을 찾았다면 fact_summary에 "운영자 참고"로만 적는다."""

SCORE_SYSTEM_V3 = SCORE_SYSTEM_V2 + "\n" + SCORE_GROUNDING

# ---------------------------------------------------------------------- 분류 v2 = v1 + Constraints
# 실험 3 (2026-11-24): 분류 기준·대표 유형 무게 순서·유형 경계·기타 정의·함께 해당 조건 (사용자 결정을 옮김)
CLS_CONSTRAINTS = """
# 분류 규칙
- 분류는 상세 내용 기준으로 한다. 접수 폼에서 신고자가 고른 유형은 참고만 한다 (유저가 유형을 잘못 고르는 일이 많다).
- 신고 하나에 여러 위반이 있으면 더 무거운 위반을 primary로 한다. 무게 순서: 현금 거래 > 거래 사기 > 작업장·매크로 > 버그 악용 > 고의 트롤 > 욕설·비매너
  (신고자가 어느 쪽을 더 길게 썼는지와 상관없다.)
- 유형 경계
  - 현금 거래: 골드·아이템을 현금으로 사고팔거나 광고하는 행위. 현금을 주고 골드를 사려다 떼인 경우도 primary는 현금 거래, secondary에 거래 사기.
  - 거래 사기: 게임 안 거래(거래소·경매장·버스비 선입금 등)에서 대가를 받고 약속을 지키지 않는 행위.
  - 작업장·매크로: 자동 사냥, 한 사람이 여러 계정을 돌리는 행위. 이런 캐릭터가 골드 판매 광고도 하면 primary는 현금 거래.
  - 버그 악용: 지형·시스템 버그를 이용하는 행위. 버그로 레이드를 망쳤어도 primary는 버그 악용, secondary에 고의 트롤.
- 기타: 처리 결과 문의, 운영 건의, 대상이 무엇을 했는지 없이 싫다는 감정만 있는 글. 폼에서 다른 유형을 골랐어도 기타다.
- secondary에는 상세 내용에 그 행위가 구체적으로 적혀 있는 유형만 넣는다. 짐작으로 붙이지 않는다."""
CLS_SYSTEM_V2 = CLS_SYSTEM_V1 + "\n" + CLS_CONSTRAINTS

# ---------------------------------------------------------------------- 추출 v2 = v1 + Constraints
# 실험 4 (2026-11-24): 칸별 형식 규칙
EXT_CONSTRAINTS = """
# 칸별 규칙
- target에는 닉네임만 글자 그대로 넣는다. 직업·역할·호칭("데빌헌터", "님", "그 사람")을 붙이지 않는다. 접수 폼 대상 칸이 있으면 그 값, 없으면 상세 내용에 적힌 닉네임.
  신고자 본인이나 피해자, 목격자의 닉네임이 아니라 신고 대상(문제 행동을 한 사람)의 닉네임이다.
- related_id는 접수 폼이나 상세 내용에 적힌 번호를 그대로 넣는다. 번호가 맞는지는 판단하지 않는다.
- target_unknown은 폼에서 '모름'에 체크했거나 상세 내용에 닉네임을 모른다고 썼으면 true. 이때 target은 null."""
EXT_SYSTEM_V2 = EXT_SYSTEM_V1 + "\n" + EXT_CONSTRAINTS

# ---------------------------------------------------------------------- 추출 v3 = v2 + Few-shot
# 실험 5 (2026-11-25): v2 오답 4패턴(직업명 붙임, 번호를 대상 칸에, 상대 날짜 누락, 대상 언급 없음 ≠ 모름)을 겨냥한 예시.
# 예시 문장은 평가셋과 겹치지 않게 새로 만든 가상 신고다 (닉네임·번호·레이드가 평가셋에 없음).
EXT_FEWSHOT = """
# 예시 (입력 → 출력)
<예시 1> 직업명·호칭은 빼고 닉네임만, "어제"는 접수일 전날
입력: 대상 칸 (비어 있음), 발생 시각 (비어 있음) / 상세 내용: "어제 밤 카멘 공팟에서 바드 달빛호랑이7님이 일부러 서폿을 안 해서 전멸했어요."
출력: {"related_id": null, "target": "달빛호랑이7", "target_unknown": false, "occurred_date": "2026-11-22"}

<예시 2> 번호는 related_id에만. 신고자가 번호를 닉네임처럼 적어도 target에는 닉네임만
입력: 관련 번호 (비어 있음), 대상 칸 (비어 있음) / 상세 내용: "11월 20일 경매장에서 소서리스 별빛사과한테 각인서 샀는데 가짜 매물이었어요. 판매자 닉은 AU-51230 이에요."
출력: {"related_id": "AU-51230", "target": "별빛사과", "target_unknown": false, "occurred_date": "2026-11-20"}

<예시 3> 닉네임을 모른다고 썼으면 target_unknown true
입력: 대상 칸 (비어 있음) / 상세 내용: "에기르 공대에서 워로드 한 명이 계속 욕했는데 닉은 못 봤어요. RD-61120 판이에요."
출력: {"related_id": "RD-61120", "target": null, "target_unknown": true, "occurred_date": null}

<예시 4> 대상 이야기가 아예 없는 글(처리 문의 등)은 모름이 아니다 → target null, target_unknown false
입력: 대상 칸 (비어 있음) / 상세 내용: "지난주에 넣은 신고 아직도 결과가 안 왔어요. 접수가 된 건지 알려주세요."
출력: {"related_id": null, "target": null, "target_unknown": false, "occurred_date": null}

<예시 5> 문장 중간에 섞인 닉네임도 대상이면 그대로 뽑는다
입력: 관련 번호 ML-77310, 대상 칸 (비어 있음) / 상세 내용: "버스 태워준다길래 은빛여우13 쪽으로 2만 골드 우편 보냈는데 잠수 탔어요."
출력: {"related_id": "ML-77310", "target": "은빛여우13", "target_unknown": false, "occurred_date": null}"""
EXT_SYSTEM_V3 = EXT_SYSTEM_V2 + "\n" + EXT_FEWSHOT

# ---------------------------------------------------------------------- 한 번 호출 버전 (Chaining 비교용)
# 실험 7 (2026-11-25): 분류·추출·조회·채점을 한 번의 호출로. 지시 내용은 3단계 최종 버전(분류 v2, 추출 v2, 채점 v3)과 똑같이 맞춘다.
SINGLE_SYSTEM_V1 = (
    "로스트아크 유저 신고 한 건을 한 번에 처리한다. (1) 신고 유형 분류 (2) 검토 정보 추출 (3) 게임 기록 조회 후 사실 확인·우선순위 판정을 "
    "모두 한 뒤 submit_all로 한 번에 제출한다.\n\n## 1단계: 분류\n" + CLS_SYSTEM_V2
    + "\n\n## 2단계: 추출\n" + EXT_SYSTEM_V2
    + "\n\n## 3단계: 조회·채점\n" + SCORE_SYSTEM_V3.replace("submit_review로 제출한다", "submit_all로 제출한다")
)
_nullable = lambda d: {"type": ["string", "null"], "description": d}
SINGLE_TOOLS = [t for t in SCORE_TOOLS if t["name"] != "submit_review"] + [
    {"name": "submit_all", "description": "분류·추출·검토 결과를 한 번에 제출한다. 조회를 마친 뒤 마지막에 한 번 호출한다.",
     "input_schema": {"type": "object", "additionalProperties": False,
                      "required": ["primary", "secondary", "related_id", "target", "target_unknown", "occurred_date",
                                   "fact_check", "priority", "fact_summary"],
                      "properties": {"primary": {"type": "string", "enum": TYPES},
                                     "secondary": {"type": "array", "items": {"type": "string", "enum": TYPES[:-1]}},
                                     "related_id": _nullable("관련 기록 번호. 없으면 null"),
                                     "target": _nullable("신고 대상 닉네임. 없으면 null"),
                                     "target_unknown": {"type": "boolean"},
                                     "occurred_date": _nullable("YYYY-MM-DD. 없으면 null"),
                                     "fact_check": {"type": "string", "enum": FACT_CHECK},
                                     "priority": {"type": "string", "enum": PRIORITIES},
                                     "fact_summary": _str("조회로 확인한 사실 요약 (운영자용, 2~3문장)")}}},
]

# ---------------------------------------------------------------------- 채점 자기 검증 (실험 8, 2026-11-25)
# 채점 v3 결과의 요약 문장을 조회 결과와 대조해 근거 없는 주장을 바로잡는다. 판정(fact_check, priority)은 바꾸지 않는다.
VERIFY_SYSTEM = """로스트아크 신고 검토 결과의 요약(fact_summary)을 검증한다.
입력: 접수 폼·상세 내용, 이번 검토에서 도구로 조회한 결과 전체(JSON), 판정, 요약.

# 할 일
- 요약의 문장마다 근거가 접수 폼·상세 내용 또는 조회 결과에 있는지 확인한다.
- 근거 없는 주장을 찾는다. 예) 조회 결과에 없는 숫자·시각·닉네임·기록, 조회하지 않은 기록에 대해 "확인되지 않았다"·"정상 범위"처럼 확인한 것처럼 쓴 말,
  조회 결과와 반대되는 말.
- 근거 없는 주장을 빼거나 "조회하지 않음"으로 바로잡은 요약을 revised_summary에 쓴다. 근거가 있는 내용과 "운영자 참고" 메모는 그대로 둔다.
- 판정(fact_check, priority)은 바꾸지 않는다. 문제가 없으면 revised_summary에 원래 요약을 그대로 쓰고 unsupported는 빈 배열."""
VERIFY_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["unsupported", "revised_summary"],
                 "properties": {"unsupported": {"type": "array", "items": {"type": "string"}}, "revised_summary": {"type": "string"}}}

# ---------------------------------------------------------------------- 빼 보기 실험 (Ablation, 2026-11-25)
# 최종 v3(기본 + Rubric + Grounding)에서 Rubric만 뺀 것. Grounding만 뺀 것은 v2와 같다.
SCORE_SYSTEM_V1G = SCORE_SYSTEM_V1 + "\n" + SCORE_GROUNDING
