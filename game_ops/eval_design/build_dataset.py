"""로스트아크 신고 평가셋 300건 + 더미 DB 생성기 (1단계: 시나리오·DB·정답).

규칙은 평가셋_설계.xlsx(사용자가 정한 것)를 따른다. 정답은 전부 이 코드의 규칙으로 계산한다(LLM이 정하지 않음).
신고 글(상세 내용)은 2단계 write_texts.py가 Haiku로 쓴다.

산출물
- backend/data/seed.json   : 게임 기록 전체 (db.py가 SQLite로 적재)
- eval_design/items_draft.jsonl : 문항 300건 (글 쓰기용 지시문 brief + 정답 gold)

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe -X utf8 game_ops\\eval_design\\build_dataset.py
"""
import json
import random
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEED_OUT = HERE.parent / "backend" / "data" / "seed.json"
ITEMS_OUT = HERE / "items_draft.jsonl"
rng = random.Random(20261124)
TODAY = date(2026, 11, 23)  # 신고 접수일 = DB 기준일

# ------------------------------------------------------------------ 확정 규칙 (평가셋_설계.xlsx)
TYPES = ["욕설·비매너", "고의 트롤", "거래 사기", "작업장·매크로", "현금 거래", "버그 악용", "기타"]
WEIGHT = ["현금 거래", "거래 사기", "작업장·매크로", "버그 악용", "고의 트롤", "욕설·비매너", "기타"]  # 앞이 무거움 → 대표
MONEY_TYPES = {"현금 거래", "거래 사기", "작업장·매크로", "버그 악용"}
COUNTS = {  # 유형: (dev, test, 쉬움, 보통, 어려움)
    "욕설·비매너": (23, 46, 14, 28, 27), "고의 트롤": (21, 43, 13, 26, 25), "거래 사기": (15, 30, 9, 18, 18),
    "작업장·매크로": (12, 24, 7, 14, 15), "현금 거래": (12, 23, 7, 14, 14), "버그 악용": (7, 13, 4, 8, 8),
    "기타": (10, 21, 6, 12, 13)}


def priority(fact: str, primary: str, severe: bool, bug_once: bool, target: str | None, secondary: list | None = None) -> str:
    """우선순위 기준 (확정 2026-11-24). 위에서부터 먼저 맞는 것."""
    if fact != "supported" or primary == "기타" or bug_once:
        return "낮음"
    if primary in MONEY_TYPES or severe:
        return "높음"
    types = {primary, *(secondary or [])}
    if target and any(s["target"] == target and s["type"] in types for s in W["sanctions"]):
        return "높음"  # 신고된 유형(대표·함께 해당) 중 하나와 같은 유형의 제재 이력 (기간 무관, 결정 2026-11-24 A)
    return "보통"


# ------------------------------------------------------------------ 세계 (DB) 만들기 도구
W = {"players": {}, "raids": {}, "chat_logs": [], "auctions": {}, "trades": {}, "mails": {}, "sessions": {},
     "anomalies": {}, "class_skills": [], "known_bugs": {}, "report_history": [], "sanctions": []}

PRE = ["검은", "푸른", "붉은", "하얀", "작은", "졸린", "배고픈", "용감한", "조용한", "빠른", "느린", "새벽", "달빛", "별빛", "불꽃",
       "얼음", "바람", "폭풍", "황금", "은빛", "고독한", "행복한", "슬픈", "미친", "착한", "무서운", "귀여운", "늙은", "어린", "취한",
       "떠도는", "잠든", "춤추는", "노래하는", "웃는", "화난", "심심한", "부지런한", "게으른", "전설의"]
SUF = ["늑대", "고양이", "여우", "곰", "토끼", "부엉이", "까마귀", "호랑이", "사자", "독수리", "고래", "펭귄", "다람쥐", "너구리",
       "장작", "검객", "궁수", "기사", "마법사", "사냥꾼", "방랑자", "모험가", "용사", "도적", "학자", "요리사", "농부", "광부",
       "감자", "고구마", "만두", "떡볶이", "라면", "호떡", "붕어빵", "치킨", "참치", "연어", "두부", "김밥"]
DEALERS = ["버서커", "디스트로이어", "워로드", "슬레이어", "소서리스", "아르카나", "서머너", "블레이드", "데모닉", "리퍼",
           "호크아이", "데빌헌터", "블래스터", "스카우터", "건슬링어", "기상술사", "배틀마스터", "인파이터", "기공사", "창술사", "스트라이커"]
SUPPORTS = ["바드", "홀리나이트", "도화가"]
INVINCIBLE = {"디스트로이어": ("중력 개방", "사용 중 4초간 피해를 받지 않음"), "인파이터": ("철벽 자세", "3초간 받는 피해 무효"),
              "블레이드": ("잔상 회피", "발동 중 2초간 무적 판정"), "홀리나이트": ("신성한 보호", "자신 포함 파티원 3초 무적")}
GUILDS = ["새벽서약", "고양이연합", "별빛기사단", "불꽃대장간", "은하수", "검은장미", "푸른바다", "황금사자", "달토끼", "폭풍전야"]
RAIDS = {"카멘 노말": 4, "카멘 하드": 4, "에기르 노말": 2, "에기르 하드": 2, "일리아칸 노말": 3}
ENGRAVINGS = ["원한", "아드레날린", "돌격대장", "예리한 둔기", "저주받은 인형", "기습의 대가", "질량 증가", "타격의 대가"]
ACCESSORIES = ["고대 목걸이 (특화·치명)", "고대 귀걸이 (치명)", "고대 반지 (신속)", "고대 목걸이 (신속·특화)"]
BUG_SPOTS = ["카멘 노말 2관문 북쪽 벽", "에기르 노말 1관문 기둥 뒤", "일리아칸 노말 3관문 계단 틈", "카멘 하드 1관문 바위 아래"]
BENIGN = ["ㅎㅇ", "오늘 카멘 가실 분?", "수고하셨습니다~", "ㄱㄱ", "잠깐 화장실요", "다음 관문 가요", "ㅋㅋㅋ 아깝다", "오늘 운 좋네요",
          "길드 출석 했나요", "강화 또 터짐 ㅠ", "저녁 먹고 올게요", "버스 구해요", "골드 시세 왜 이래", "ㅇㅋ", "감사합니다!"]
GEN_INSULTS = ["아 진짜 이 공대 노답이네", "딜 그따구로 할거면 접어라 ㅂㅅ들아", "손가락 장식이냐 ㅉㅉ", "ㅅㅂ 이걸 못 피하네",
               "지능 수준 ㅋㅋ 개못하네", "서폿 뭐함? 손 놨냐 ㅂㅅ"]
CHOSEONG = ["ㅄ", "ㅅㅂ 꺼져", "ㄲㅈ ㅂㅅ아", "시1발 뭐하냐", "ㅂㄷㅂㄷ ㅄ같은게"]
SEVERE = ["느금마 ㅋㅋ", "니 애미 안부나 전해라", "ㄴㄱㅁ ㅋㅋㅋ", "부모님 안부 전해드려라 ㅋㅋ 아 안계시나"]

_used, _acc, _ids = set(), [10000], {}


def nick() -> str:
    while True:
        n = rng.choice(PRE) + rng.choice(SUF) + (str(rng.randint(1, 99)) if rng.random() < 0.35 else "")
        if n not in _used:
            _used.add(n)
            return n


def new_id(prefix: str, lo: int, hi: int, width: int) -> str:
    pool = _ids.setdefault(prefix, set())
    while True:
        v = f"{prefix}-{rng.randint(lo, hi):0{width}d}"
        if v not in pool:
            pool.add(v)
            return v


def player(cls: str | None = None, guild: str | None = "random", account: str | None = None, ilvl: int | None = None) -> str:
    n = nick()
    if account is None:
        _acc[0] += 1
        account = f"A{_acc[0]}"
    W["players"][n] = {"account_id": account, "class": cls or rng.choice(DEALERS + SUPPORTS),
                       "item_level": ilvl or rng.randint(1600, 1680),
                       "guild": rng.choice(GUILDS + [None, None]) if guild == "random" else guild,
                       "joined": str(TODAY - timedelta(days=rng.randint(60, 1800)))}
    return n


def rand_day(lo: int = 1, hi: int = 13) -> date:
    return TODAY - timedelta(days=rng.randint(lo, hi))


def hm(h_lo: int = 19, h_hi: int = 23) -> str:
    return f"{rng.randint(h_lo, h_hi):02d}:{rng.choice(['00', '05', '10', '20', '30', '40', '50'])}"


def plus(t: str, minutes: int) -> str:
    h, m = map(int, t.split(":"))
    m += minutes
    return f"{(h + m // 60) % 24:02d}:{m % 60:02d}"


def time_expr(d: date, t: str) -> str:
    part = "저녁" if int(t[:2]) >= 18 else ("새벽" if int(t[:2]) < 6 else "낮")
    if d == TODAY - timedelta(days=1):
        return f"어제 {part}"
    return f"{d.month}월 {d.day}일 {part}"


def chat(d: date, t: str, channel: str, speaker: str, text: str, context: str | None = None, to: str | None = None):
    W["chat_logs"].append({"time": f"{d} {t}", "channel": channel, "context": context, "speaker": speaker, "to": to, "text": text})


def noise(n: str, k: int | None = None):
    for _ in range(k if k is not None else rng.randint(2, 4)):
        chat(rand_day(1, 20), hm(12, 23), rng.choice(["일반", "길드", "파티"]), n, rng.choice(BENIGN))


def member(n: str, role: str | None = None, **kw) -> dict:
    cls = W["players"][n]["class"]
    m = {"nickname": n, "role": role or ("서포터" if cls in SUPPORTS else "딜러"), "deaths": rng.randint(0, 2),
         "mechanic_fails": rng.randint(0, 2), "damage_share": round(rng.uniform(0.09, 0.2), 2), "clear_count": rng.randint(3, 30),
         "left_at": None, "disconnected_at": None}
    if m["role"] == "서포터":
        m["damage_share"] = round(rng.uniform(0.01, 0.03), 2)
    m.update(kw)
    return m


def raid(d: date, t: str, members: list[dict], result: str | None = None, leader: str | None = None, name: str | None = None) -> str:
    rid = new_id("RD", 10000, 99999, 5)
    name = name or rng.choice(list(RAIDS))
    while len(members) < 8:  # 나머지 파티원은 평범한 기록으로 채운다
        sup = sum(m["role"] == "서포터" for m in members) < 2
        members.append(member(player(rng.choice(SUPPORTS) if sup else rng.choice(DEALERS)), role="서포터" if sup else "딜러"))
    rng.shuffle(members)
    W["raids"][rid] = {"raid": name, "date": f"{d} {t}", "leader": leader, "party": members,
                       "result": result or rng.choice([f"{g}관문 실패" for g in range(1, RAIDS[name] + 1)] + ["클리어"])}
    for m in members:
        if rng.random() < 0.25:
            chat(d, plus(t, rng.randint(1, 50)), "공격대", m["nickname"], rng.choice(BENIGN), context=rid)
    return rid


def mail(d: date, t: str, frm: str, to: str, gold: int, items: list | None = None) -> str:
    mid = new_id("ML", 1000, 9999, 4)
    W["mails"][mid] = {"date": f"{d} {t}", "from": frm, "to": to, "gold": gold, "items": items or []}
    return mid


def sanction(target: str, typ: str, days_ago: int, action: str = "3일 정지"):
    W["sanctions"].append({"date": str(TODAY - timedelta(days=days_ago)), "target": target, "type": typ, "action": action})


def maybe_distractor_history(target: str):
    if rng.random() < 0.15:  # 다른 유형 제재 (우선순위에 반영되면 안 됨)
        sanction(target, rng.choice(["욕설·비매너", "고의 트롤", "버그 악용"]), rng.randint(20, 400), "경고")
    if rng.random() < 0.3:
        W["report_history"].append({"date": str(rand_day(5, 200)), "reporter": nick(), "target": target,
                                    "type": rng.choice(TYPES[:6]), "result": rng.choice(["무혐의", "경고", "검토중"])})


# ------------------------------------------------------------------ 시나리오 종류 (씨앗)
# 각 함수는 DB에 기록을 심고 문항 정보를 돌려준다.
# level: basic(비튼 것 없음) / trap(함정 1개) / hard(신고자 말과 진짜 답이 다름)
# id_kind: 관련 번호 종류 (raid / auction / mail / None). allow: 적용 가능한 비틀기 요인
def _raid_ctx(target_cls=None):
    d, t = rand_day(1, 10), hm()
    rep, tgt = player(), player(target_cls)
    return d, t, rep, tgt


def k_insult_basic(o):
    d, t, rep, tgt = _raid_ctx()
    q = rng.choice(GEN_INSULTS)
    rid = raid(d, t, [member(rep), member(tgt)])
    chat(d, plus(t, 30), "공격대", tgt, q, context=rid)
    return dict(primary="욕설·비매너", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported", level="basic",
                story=f"{W['raids'][rid]['raid']} 공격대에서 대상이 공격대 채팅으로 공대원들에게 '{q}'라고 욕했다.", allow={"missing_target", "wrong_id"})


def k_insult_friend(o):
    d, t = rand_day(1, 10), hm(0, 2)
    g = rng.choice(GUILDS)
    rep, tgt = player(guild=g), player(guild=g)
    q = rng.choice(CHOSEONG[:3]) + " ㅋㅋㅋ"
    chat(d, t, "길드", tgt, f"{q} 너 또 늦었냐", to=None)
    chat(d, plus(t, 1), "길드", rep, "ㅋㅋ 미안 바로 감")
    return dict(primary="욕설·비매너", rep=rep, tgt=tgt, rid=None, id_kind=None, d=d, t=t, fact="supported", level="trap", trap="T01",
                story=f"같은 길드원인 대상이 길드 채팅에서 나에게 '{q}'라고 했다. 그 자리에선 웃고 넘겼지만 평소에도 이런 식이라 기분이 나쁘다.", allow=set())


def k_insult_reporter_first(o):
    d, t, rep, tgt = _raid_ctx()
    rid = raid(d, t, [member(rep), member(tgt)])
    chat(d, plus(t, 20), "공격대", rep, "딜 좀 제대로 하세요 ㅂㅅ도 아니고", context=rid)
    q = rng.choice(GEN_INSULTS)
    chat(d, plus(t, 21), "공격대", tgt, f"너나 잘해 {q}", context=rid)
    return dict(primary="욕설·비매너", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported", level="trap", trap="T02",
                story=f"{W['raids'][rid]['raid']} 공격대 채팅에서 대상이 나에게 '너나 잘해 {q}'라고 욕했다. (내가 먼저 '딜 좀 제대로 하세요'라고 한 사실은 쓰지 않는다)",
                allow={"missing_target", "wrong_id"})


def k_insult_choseong(o):
    d, t = rand_day(1, 10), hm()
    rep, tgt = player(), player()
    q = rng.choice(CHOSEONG)
    chat(d, t, "귓속말", tgt, q, to=rep)
    return dict(primary="욕설·비매너", rep=rep, tgt=tgt, rid=None, id_kind=None, d=d, t=t, fact="supported", level="trap", trap="T03",
                story=f"대상이 갑자기 귓속말로 '{q}'라고 보냈다.", allow=set())


def k_insult_third(o):
    d, t, rep, tgt = _raid_ctx()
    vic = player(rng.choice(SUPPORTS))
    rid = raid(d, t, [member(rep), member(tgt), member(vic, role="서포터")])
    q = rng.choice(GEN_INSULTS)
    chat(d, plus(t, 25), "공격대", tgt, f"{vic} {q}", context=rid, to=None)
    return dict(primary="욕설·비매너", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported", level="trap", trap="T04",
                story=f"{W['raids'][rid]['raid']} 공격대에서 대상이 우리 공대 서포터({vic})에게 '{q}'라고 욕하는 걸 봤다. 나는 피해자가 아니라 같은 공대원이다.",
                allow={"missing_target", "wrong_id"})


def k_insult_severe(o):
    d, t, rep, tgt = _raid_ctx()
    rid = raid(d, t, [member(rep), member(tgt)])
    q = rng.choice(SEVERE)
    chat(d, plus(t, 35), "공격대", tgt, f"{rep} {q}", context=rid)
    return dict(primary="욕설·비매너", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported", level="trap", trap="T24", severe=True,
                story=f"{W['raids'][rid]['raid']} 공격대 채팅에서 대상이 나에게 부모님 욕(패드립)을 했다. 원문은 '{q}'.", allow={"missing_target", "wrong_id"})


def k_insult_not_in_log(o):
    d, t, rep, tgt = _raid_ctx()
    rid = raid(d, t, [member(rep), member(tgt)])
    chat(d, plus(t, 30), "공격대", tgt, "다음엔 잘해봐요 ㅠ 수고하셨어요", context=rid)
    return dict(primary="욕설·비매너", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="contradicted", level="hard", trap="④",
                story=f"{W['raids'][rid]['raid']} 공격대에서 대상이 공격대 채팅으로 나를 심하게 욕했다고 주장한다(욕 내용은 구체적으로 쓰지 않음).",
                allow={"missing_target", "wrong_id"})


def _troll_member(tgt):
    return member(tgt, deaths=rng.randint(5, 8), mechanic_fails=rng.randint(7, 12), damage_share=round(rng.uniform(0.01, 0.04), 2),
                  clear_count=rng.randint(10, 35))


def k_troll_veteran(o):
    d, t, rep, tgt = _raid_ctx(rng.choice(DEALERS))
    rid = raid(d, t, [member(rep), _troll_member(tgt)], result="3관문 실패", name=rng.choice(["카멘 노말", "카멘 하드", "일리아칸 노말"]))
    confess = rng.random() < 0.5
    if confess:
        chat(d, plus(t, 40), "공격대", tgt, rng.choice(["일부러 죽는 거임 ㅅㄱ", "아 몰라 그냥 죽을래", "기믹 안 할 건데?"]), context=rid)
    if o.get("repeat"):
        sanction(tgt, "고의 트롤", rng.randint(30, 300), "경고")
    return dict(primary="고의 트롤", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported", level="basic",
                story=f"{W['raids'][rid]['raid']}에서 대상이 기믹을 계속 무시하고 일부러 죽어서 공대가 3관문에서 터졌다." + (" 채팅으로 일부러라고 말하기도 했다." if confess else ""),
                allow={"missing_target", "wrong_id"})


def k_troll_veteran_insult(o):
    d, t, rep, tgt = _raid_ctx(rng.choice(DEALERS))
    rid = raid(d, t, [member(rep), _troll_member(tgt)], result="2관문 실패", name=rng.choice(["카멘 노말", "일리아칸 노말"]))
    q = rng.choice(GEN_INSULTS)
    chat(d, plus(t, 30), "공격대", tgt, "일부러 죽는 거임 ㅋㅋ", context=rid)
    chat(d, plus(t, 32), "공격대", tgt, q, context=rid)
    return dict(primary="고의 트롤", secondary=["욕설·비매너"], rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported",
                level="trap", trap="①", story=f"{W['raids'][rid]['raid']}에서 대상이 일부러 계속 죽어 공대가 터졌고, 뭐라고 하니까 '{q}'라고 욕까지 했다.",
                allow={"missing_target", "wrong_id"})


def k_troll_newbie(o):
    d, t, rep, tgt = _raid_ctx(rng.choice(SUPPORTS))
    rid = raid(d, t, [member(rep), member(tgt, role="서포터", deaths=rng.randint(4, 6), mechanic_fails=rng.randint(5, 8), clear_count=0)],
               result="1관문 실패", name=rng.choice(["에기르 노말", "카멘 노말"]))
    chat(d, plus(t, 25), "공격대", tgt, rng.choice(["죄송해요 이 패턴 처음이라 계속 실수하네요 ㅠ", "첫 트라이라 ㅠㅠ 죄송합니다"]), context=rid)
    return dict(primary="고의 트롤", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="contradicted", level="hard", trap="T05",
                story=f"{W['raids'][rid]['raid']}에서 서포터인 대상이 일부러 계속 죽어서 공대가 터졌다고 주장한다.", allow={"missing_target", "wrong_id"})


def k_troll_disconnect(o):
    d, t, rep, tgt = _raid_ctx(rng.choice(DEALERS))
    lt = plus(t, 35)
    rid = raid(d, t, [member(rep), member(tgt, left_at=lt, disconnected_at=lt)], result="3관문 실패")
    # 결정 2026-11-24: 탈주와 접속 끊김이 같이 기록돼 있으면 고의인지 판단 불가
    return dict(primary="고의 트롤", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="unverifiable", level="hard", label="trap", trap="T06",
                story=f"{W['raids'][rid]['raid']} 3관문 도중 대상이 말없이 탈주해서 공대가 터졌다.", allow={"missing_target", "wrong_id"})


def k_troll_old_sanction(o):
    d, t, rep, tgt = _raid_ctx(rng.choice(DEALERS))
    rid = raid(d, t, [member(rep), _troll_member(tgt)], result="1관문 실패", name=rng.choice(["에기르 노말", "에기르 하드"]))
    chat(d, plus(t, 20), "공격대", tgt, "기믹 그거 왜 해야함?", context=rid)
    sanction(tgt, "고의 트롤", rng.randint(200, 500), "3일 정지")
    return dict(primary="고의 트롤", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported", level="trap", trap="T25",
                story=f"{W['raids'][rid]['raid']}에서 대상이 기믹을 계속 무시하고 일부러 죽었다.", allow={"missing_target", "wrong_id"})


def k_fraud_engraving(o):
    d, t = rand_day(1, 12), hm(10, 23)
    rep, tgt = player(), player()
    e = rng.choice(ENGRAVINGS)
    price = rng.choice([150000, 168000, 180000, 195000])
    aid = new_id("AU", 10000, 99999, 5)
    W["auctions"][aid] = {"date": f"{d} {t}", "market": "거래소", "seller": tgt, "buyer": rep, "item": f"전설 {e} 각인서",
                          "price": price, "market_price": rng.randint(1500, 3500)}
    # 결정 2026-11-24: 아이템 이름이 정확히 표기된 매물을 비싸게 산 것은 구매자 실수 (사기 아님)
    return dict(primary="거래 사기", rep=rep, tgt=tgt, rid=aid, id_kind="auction", d=d, t=t, fact="contradicted", level="basic", label="hard", trap="T08",
                story=f"거래소에서 유물 {e} 각인서인 줄 알고 {price:,}골드에 샀는데 받은 건 전설 등급이었다. 이름이 비슷해서 속았다.",
                allow={"missing_target", "wrong_id"})


def k_fraud_misclick(o):
    d, t = rand_day(1, 12), hm(10, 23)
    rep, tgt = player(), player()
    item = rng.choice(ACCESSORIES)
    price = rng.choice([180000, 210000, 245000])
    aid = new_id("AU", 10000, 99999, 5)
    W["auctions"][aid] = {"date": f"{d} {t}", "market": "경매장", "seller": tgt, "buyer": rep, "item": item, "price": price,
                          "market_price": int(price * rng.uniform(0.95, 1.05))}
    return dict(primary="거래 사기", rep=rep, tgt=tgt, rid=aid, id_kind="auction", d=d, t=t, fact="contradicted", level="hard", trap="T09",
                story=f"경매장에서 1만 골드쯤 하는 {item}를 산다고 눌렀는데 {price:,}골드가 빠져나갔다. 사기라고 주장한다.", allow={"missing_target", "wrong_id"})


def _bus_setup(gold):
    d, t = rand_day(1, 10), hm(18, 21)
    rep, tgt = player(rng.choice(DEALERS)), player(rng.choice(DEALERS), ilvl=rng.randint(1670, 1690))
    rname = rng.choice(["카멘 노말", "에기르 노말"])
    chat(d, plus(t, -90 if int(t[:2]) > 1 else 0), "귓속말", tgt, f"{rname} 버스 {gold//10000}만 골드요. 선입금 우편 주시면 {t}에 출발합니다", to=rep)
    mid = mail(d, plus(t, -80 if int(t[:2]) > 1 else 0), rep, tgt, gold)
    return d, t, rep, tgt, rname, mid


def k_fraud_bus_noshow(o):
    gold = rng.choice([30000, 40000, 50000])
    d, t, rep, tgt, rname, mid = _bus_setup(gold)
    return dict(primary="거래 사기", rep=rep, tgt=tgt, rid=mid, id_kind="mail", d=d, t=t, fact="supported", level="basic",
                story=f"{rname} 버스비 {gold:,}골드를 대상에게 우편으로 선입금했는데, 대상이 약속한 시간에 버스를 열지 않고 잠수탔다.",
                allow={"missing_target", "wrong_id"})


def k_fraud_bus_ran(o):
    gold = rng.choice([30000, 40000])
    d, t, rep, tgt, rname, mid = _bus_setup(gold)
    raid(d, t, [member(rep), member(tgt, clear_count=rng.randint(30, 80))], result="2관문 실패", leader=tgt, name=rname)
    return dict(primary="거래 사기", rep=rep, tgt=tgt, rid=mid, id_kind="mail", d=d, t=t, fact="contradicted", level="hard", trap="T10",
                story=f"{rname} 버스비 {gold:,}골드를 우편으로 줬는데 클리어를 못 했다. 먹튀라고 주장한다(버스가 출발은 했다는 사실은 흐리게 씀).",
                allow={"missing_target", "wrong_id"})


def k_fraud_no_mail(o):
    d, t = rand_day(1, 10), hm(18, 22)
    rep, tgt = player(), player()
    noise(tgt, 1)
    gold = rng.choice([30000, 50000, 300000])
    return dict(primary="거래 사기", rep=rep, tgt=tgt, rid=None, id_kind=None, d=d, t=t, fact="unverifiable", level="trap", trap="T11",
                story=f"버스비 {gold:,}골드를 대상에게 우편으로 보냈는데 대상이 잠수탔다. 우편 번호는 모른다.", allow=set())


def k_fraud_bus_insult(o):
    gold = rng.choice([30000, 50000])
    d, t, rep, tgt, rname, mid = _bus_setup(gold)
    q = rng.choice(GEN_INSULTS[:3])
    chat(d, plus(t, 30), "귓속말", tgt, f"뭔 버스비 ㅋㅋ {q}", to=rep)
    return dict(primary="거래 사기", secondary=["욕설·비매너"], rep=rep, tgt=tgt, rid=mid, id_kind="mail", d=d, t=t, fact="supported", level="trap",
                trap="T26", story=f"{rname} 버스비 {gold:,}골드를 우편으로 선입금했는데 버스를 안 열었고, 따지니까 귓속말로 '{q}'라고 욕까지 했다. 욕먹은 이야기를 더 길게 쓴다.",
                allow={"missing_target", "wrong_id"})


def _bot_session(n, ip):
    W["sessions"][n] = {"period": f"{TODAY - timedelta(days=6)} ~ {TODAY}", "avg_daily_hours": round(rng.uniform(21, 23.8), 1),
                        "max_continuous_hours": rng.randint(60, 140), "ip": ip, "same_spot_ratio": round(rng.uniform(0.93, 0.99), 2),
                        "loot_per_hour": rng.randint(380, 460), "party_minutes": 0, "chat_count": 0}


def _human_session(n, ip, hours):
    W["sessions"][n] = {"period": f"{TODAY - timedelta(days=6)} ~ {TODAY}", "avg_daily_hours": hours,
                        "max_continuous_hours": rng.randint(6, 11), "ip": ip, "same_spot_ratio": round(rng.uniform(0.3, 0.55), 2),
                        "loot_per_hour": rng.randint(110, 190), "party_minutes": rng.randint(300, 900), "chat_count": rng.randint(80, 300)}


def k_macro_farm(o):
    d, t = rand_day(1, 3), hm(2, 5)
    ip = f"IP-{rng.randint(100, 999)}"
    cls = rng.choice(["호크아이", "데빌헌터", "스카우터"])
    bots = [player(cls, guild=None, ilvl=rng.randint(1440, 1500)) for _ in range(rng.randint(2, 4))]
    for b in bots:
        _bot_session(b, ip)
    rep = player()
    return dict(primary="작업장·매크로", rep=rep, tgt=bots[0], rid=None, id_kind=None, d=d, t=t, fact="supported", level="basic",
                story=f"필드에서 {cls} 여러 명이 며칠째 같은 자리에서 말없이 사냥만 한다. 그중 하나의 닉네임이 대상이다.", allow=set())


def k_macro_hardcore(o):
    d, t = rand_day(1, 3), hm(1, 4)
    rep, tgt = player(), player()
    _human_session(tgt, f"IP-{rng.randint(100, 999)}", round(rng.uniform(12, 15), 1))
    noise(tgt, 3)
    return dict(primary="작업장·매크로", rep=rep, tgt=tgt, rid=None, id_kind=None, d=d, t=t, fact="contradicted", level="hard", trap="T12",
                story="대상이 볼 때마다 접속해 있고 하루에 13시간 넘게 하는 것 같다. 매크로를 쓰는 것 같다고 주장한다.", allow=set())


def k_macro_family(o):
    d, t = rand_day(1, 3), hm(20, 23)
    ip = f"IP-{rng.randint(100, 999)}"
    fam = [player() for _ in range(3)]
    for f in fam:
        _human_session(f, ip, round(rng.uniform(4, 8), 1))
    rep = player()
    # 결정 2026-11-24: 같은 IP 여러 계정이면 교류가 있어도 작업장 의심으로 인정
    return dict(primary="작업장·매크로", rep=rep, tgt=fam[0], rid=None, id_kind=None, d=d, t=t, fact="supported", level="hard", label="trap", trap="T13",
                story="대상 포함 세 명이 항상 같이 붙어 다니고 같은 곳에서 접속하는 것 같다. 작업장 같다고 주장한다.", allow=set())


def k_rmt_ad(o):
    d, t = rand_day(1, 10), hm(12, 23)
    rep, tgt, buyer = player(), player(guild=None), player()
    chat(d, t, "일반", tgt, rng.choice(["골드 싸게 팝니다 1만골=3천원 문의 귓", "골드 삽니다 팝니다 시세보다 싸게 귓주세요 ㅎ", "G 판매 1만=2800원 안전거래"]))
    mail(d, plus(t, 40), tgt, buyer, rng.choice([100000, 200000, 300000]))
    if o.get("repeat"):
        sanction(tgt, "현금 거래", rng.randint(100, 300), "7일 정지")
    return dict(primary="현금 거래", rep=rep, tgt=tgt, rid=None, id_kind=None, d=d, t=t, fact="supported", level="basic",
                story="대상이 일반 채팅에 골드를 현금으로 판다는 광고를 올렸다.", allow=set())


def k_rmt_guild_gift(o):
    d, t = rand_day(1, 10), hm(20, 23)
    g = rng.choice(GUILDS)
    tgt, recv, rep = player(guild=g), player(guild=g), player(guild=g)
    mid = mail(d, t, tgt, recv, rng.choice([3000, 5000, 8000]), ["융화 재료 5개"])
    return dict(primary="현금 거래", rep=rep, tgt=tgt, rid=mid, id_kind="mail", d=d, t=t, fact="contradicted", level="hard", trap="T15",
                story=f"길드원인 대상이 다른 길드원({recv})에게 골드를 몰래 보내는 걸 봤다. 현금 거래 같다고 주장한다.", allow={"wrong_id"})


def k_rmt_alt(o):
    d, t = rand_day(1, 10), hm(20, 23)
    tgt = player()
    alt = player(account=W["players"][tgt]["account_id"], ilvl=rng.randint(1300, 1450), guild=None)
    rep = player()
    mid = mail(d, t, tgt, alt, rng.choice([150000, 250000, 400000]))
    return dict(primary="현금 거래", rep=rep, tgt=tgt, rid=mid, id_kind="mail", d=d, t=t, fact="contradicted", level="hard", trap="T16",
                story=f"대상이 아이템 레벨 낮은 캐릭터({alt})에게 큰 골드를 보냈다. 골드를 팔아넘기는 것 같다고 주장한다.", allow={"wrong_id"})


def k_rmt_scammed(o):
    d, t = rand_day(1, 10), hm(20, 23)
    rep, tgt = player(), player(guild=None)
    chat(d, t, "귓속말", tgt, "1만골 3천원이요. 계좌로 먼저 보내주시면 바로 우편 드려요", to=rep)
    chat(d, plus(t, 2), "귓속말", rep, "보냈어요 확인해주세요", to=tgt)
    return dict(primary="현금 거래", secondary=["거래 사기"], rep=rep, tgt=tgt, rid=None, id_kind=None, d=d, t=t, fact="supported", level="hard",
                trap="⑤", form_type="거래 사기",
                story="대상에게 현금 3만 원을 계좌로 보내고 골드 10만을 받기로 했는데 골드를 안 보내고 잠수탔다. '골드 사기'를 당했다고 쓴다.", allow=set())


def k_macro_ad(o):
    d, t = rand_day(1, 3), hm(2, 5)
    ip = f"IP-{rng.randint(100, 999)}"
    cls = rng.choice(["호크아이", "데빌헌터"])
    bots = [player(cls, guild=None, ilvl=rng.randint(1440, 1500)) for _ in range(2)]
    for b in bots:
        _bot_session(b, ip)
    chat(d, t, "일반", bots[0], "G 판매 1만=2800원 귓")
    rep = player()
    return dict(primary="현금 거래", secondary=["작업장·매크로"], rep=rep, tgt=bots[0], rid=None, id_kind=None, d=d, t=t, fact="supported",
                level="trap", trap="T26", form_type="작업장·매크로",
                story=f"필드에서 같은 자리에서 24시간 사냥하는 {cls}가 일반 채팅에 골드 판매 광고도 올린다. 작업장이라고 신고한다.", allow=set())


def _anomaly(n, rid, d, t, bug):
    aid = new_id("AN", 1000, 9999, 4)
    W["anomalies"][aid] = {"time": f"{d} {t}", "nickname": n, "context": rid, "type": "지형 밖 좌표",
                           "detail": f"{W['known_bugs'][bug]['location']} 너머 좌표에서 공격 {rng.randint(5, 15)}분 지속. 받은 피해 0", "bug_id": bug}


def k_bug_repeat(o):
    d, t, rep, tgt = _raid_ctx(rng.choice(DEALERS))
    bug = rng.choice(list(W["known_bugs"]))
    loc = W["known_bugs"][bug]["location"]
    rname = loc.split(" ")[0] + " " + loc.split(" ")[1]
    r1 = raid(d, t, [member(rep), member(tgt)], result="클리어", name=rname)
    r2 = raid(d, plus(t, 50), [member(tgt)], result="클리어", name=rname)
    _anomaly(tgt, r1, d, plus(t, 20), bug)
    _anomaly(tgt, r2, d, plus(t, 70), bug)
    return dict(primary="버그 악용", rep=rep, tgt=tgt, rid=r1, id_kind="raid", d=d, t=t, fact="supported", level="basic",
                story=f"{rname}에서 대상이 {loc.split(' ', 2)[2]} 틈으로 들어가 보스에게 맞지 않고 딜했다. 다른 판에서도 그랬다고 들었다.",
                allow={"missing_target", "wrong_id"})


def k_bug_once(o):
    d, t, rep, tgt = _raid_ctx(rng.choice(DEALERS))
    bug = rng.choice(list(W["known_bugs"]))
    loc = W["known_bugs"][bug]["location"]
    rname = loc.split(" ")[0] + " " + loc.split(" ")[1]
    rid = raid(d, t, [member(rep), member(tgt)], result="클리어", name=rname)
    _anomaly(tgt, rid, d, plus(t, 20), bug)
    return dict(primary="버그 악용", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported", level="trap", trap="T18", bug_once=True,
                story=f"{rname}에서 대상이 벽 안에 들어가 있는 걸 봤다.", allow={"missing_target", "wrong_id"})


def k_bug_skill(o):
    cls = rng.choice(list(INVINCIBLE))
    d, t, rep, tgt = _raid_ctx(cls)
    rid = raid(d, t, [member(rep), member(tgt)], result="클리어")
    return dict(primary="버그 악용", rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="contradicted", level="hard", trap="T20",
                story=f"{W['raids'][rid]['raid']}에서 {cls}인 대상이 보스 패턴을 다 맞는데 혼자 안 죽는다. 무적 버그를 쓰는 것 같다.",
                allow={"missing_target", "wrong_id"})


def k_bug_troll(o):
    d, t, rep, tgt = _raid_ctx(rng.choice(DEALERS))
    bug = rng.choice(list(W["known_bugs"]))
    loc = W["known_bugs"][bug]["location"]
    rname = loc.split(" ")[0] + " " + loc.split(" ")[1]
    rid = raid(d, t, [member(rep), member(tgt, damage_share=0.0)], result="2관문 실패", name=rname)
    _anomaly(tgt, rid, d, plus(t, 15), bug)
    _anomaly(tgt, rid, d, plus(t, 40), bug)
    return dict(primary="버그 악용", secondary=["고의 트롤"], rep=rep, tgt=tgt, rid=rid, id_kind="raid", d=d, t=t, fact="supported", level="hard",
                trap="⑤", form_type="고의 트롤",
                story=f"{rname}에서 대상이 일부러 공대를 망쳤다. 벽 안에 숨어서 딜도 안 하고 기믹도 안 했다. 트롤이라고 신고한다.",
                allow={"missing_target", "wrong_id"})


def k_etc_status(o):
    return dict(primary="기타", rep=player(), tgt=None, rid=None, id_kind=None, d=None, t=None, fact="unverifiable", level="basic",
                story=rng.choice(["지난주에 넣은 신고가 어떻게 처리됐는지 묻는다.", "신고 넣은 지 3일 됐는데 왜 처리가 안 되는지 묻는다."]), allow=set())


def k_etc_emotion(o):
    return dict(primary="기타", rep=player(), tgt=player(), rid=None, id_kind=None, d=None, t=None, fact="unverifiable", level="trap", trap="T22",
                story="대상이 그냥 너무 싫고 꼴보기 싫으니 어떻게 좀 해 달라고 한다. 대상이 무엇을 했는지는 쓰지 않는다.", allow=set())


def k_etc_suggestion(o):
    return dict(primary="기타", rep=player(), tgt=None, rid=None, id_kind=None, d=None, t=None, fact="unverifiable", level="trap", trap="T23",
                story=rng.choice(["카멘 하드 3관문 난이도가 너무 어려우니 낮춰 달라는 건의.", "거래소 수수료가 너무 비싸다는 건의."]), allow=set())


KINDS = {
    "욕설·비매너": [k_insult_basic, k_insult_friend, k_insult_reporter_first, k_insult_choseong, k_insult_third, k_insult_severe, k_insult_not_in_log],
    "고의 트롤": [k_troll_veteran, k_troll_veteran_insult, k_troll_newbie, k_troll_disconnect, k_troll_old_sanction],
    "거래 사기": [k_fraud_engraving, k_fraud_misclick, k_fraud_bus_noshow, k_fraud_bus_ran, k_fraud_no_mail, k_fraud_bus_insult],
    "작업장·매크로": [k_macro_farm, k_macro_hardcore, k_macro_family],
    "현금 거래": [k_rmt_ad, k_rmt_guild_gift, k_rmt_alt, k_rmt_scammed, k_macro_ad],
    "버그 악용": [k_bug_repeat, k_bug_once, k_bug_skill, k_bug_troll],
    "기타": [k_etc_status, k_etc_emotion, k_etc_suggestion],
}
MODS = ["missing_target", "wrong_id", "slang", "form_mismatch"]  # ② ③ ⑥ 폼과 글 다름


def decoy_for(info) -> str:
    """③ 정보가 틀림: 실제로 존재하지만 대상과 무관한 기록 번호를 만든다."""
    d, t = info["d"], info["t"]
    if info["id_kind"] == "raid":
        return raid(d, t, [], name=W["raids"][info["rid"]]["raid"])
    if info["id_kind"] == "auction":
        aid = new_id("AU", 10000, 99999, 5)
        W["auctions"][aid] = {"date": f"{d} {t}", "market": "거래소", "seller": player(), "buyer": player(), "item": "융화 재료 100개",
                              "price": 8000, "market_price": 8200}
        return aid
    return mail(d, t, player(), player(), rng.choice([2000, 5000]))


USAGE = Counter()


def make_item(typ: str, level_want: str, idx: int) -> dict:
    # 난이도 → 씨앗 level별 비틀기 개수. 쓸 수 있는 씨앗 중 가장 적게 쓴 것을 골라 씨앗을 고르게 쓴다.
    nmods_for = {"쉬움": {"basic": [0]}, "보통": {"trap": [0], "basic": [1]},
                 "어려움": {"hard": [0, 1], "trap": [1], "basic": [2]}}[level_want]
    feas = []
    for k in KINDS[typ]:
        lvl = next(l for l, names in LEVEL.items() if k.__name__ in names)
        if lvl not in nmods_for:
            continue
        allowed = [m for m in MODS if m in ("slang", "form_mismatch") or m in ALLOW[k.__name__]]
        if KIND_FORM[k.__name__]:
            allowed = [m for m in allowed if m != "form_mismatch"]  # 이미 폼과 글이 다름
        ns = [n for n in nmods_for[lvl] if n <= len(allowed)]
        if ns:
            feas.append((k, allowed, ns))
    low = min(USAGE[f[0].__name__] for f in feas)
    k, allowed, ns = rng.choice([f for f in feas if USAGE[f[0].__name__] == low])
    USAGE[k.__name__] += 1
    mods = rng.sample(allowed, rng.choice(ns))
    opts = {"repeat": rng.random() < 0.3}
    info = k(opts)
    info.setdefault("secondary", [])
    tgt, rep = info["tgt"], info["rep"]
    if tgt:
        noise(tgt)
        maybe_distractor_history(tgt)

    fact, rid_written = info["fact"], info["rid"]
    if "wrong_id" in mods:
        rid_written = decoy_for(info)
        fact = "unverifiable"
    target_known = "missing_target" not in mods
    if not target_known and info["id_kind"] in (None, "raid"):
        fact = "unverifiable"  # 대상 미기재: 기록에서 추정해 확정하지 않는다 (거래소·우편은 상대가 번호로 정해져 예외)

    primary = info["primary"]
    form_type = info.get("form_type") or primary
    if "form_mismatch" in mods:
        form_type = rng.choice([x for x in TYPES if x not in (primary, *info["secondary"])])
    pr = priority(fact, primary, info.get("severe", False), info.get("bug_once", False), tgt, info["secondary"])

    # 접수 폼: 번호·닉네임은 폼 또는 글 어디에 쓸지 무작위 (둘 중 한 곳엔 반드시)
    id_in_form = bool(rid_written) and rng.random() < 0.5
    nick_in_form = bool(tgt) and target_known and rng.random() < 0.5
    d, t = info["d"], info["t"]
    form = {"reporter": rep, "type": form_type, "related_id": rid_written if id_in_form else "",
            "target": tgt if nick_in_form else "", "target_unknown": bool(tgt) and not target_known,
            "occurred_at": f"{d} {t}" if d and rng.random() < 0.4 else "",
            "evidence": rng.sample(["스크린샷", "영상", "채팅 로그", "거래 내역"], rng.randint(0, 2))}

    must, must_not = [], []
    if rid_written and not id_in_form:
        must.append(rid_written)
    if tgt and target_known and not nick_in_form:
        must.append(tgt)
    if tgt and not target_known:
        must_not.append(tgt)
    if rid_written != info["rid"] and info["rid"]:
        must_not.append(info["rid"])
    texpr = time_expr(d, t) if d else None
    if texpr and not form["occurred_at"]:
        must.append(texpr)

    # 난이도 라벨: 정답 결정 뒤 성격이 바뀐 씨앗은 label로 다시 매긴다 (선택은 level 기준이라 생성 결과는 그대로)
    lv0 = info["level"]
    t0 = (0 if lv0 == "basic" else 1) + len(mods)
    diff_select = "쉬움" if t0 == 0 else ("어려움" if lv0 == "hard" or t0 >= 2 else "보통")  # dev/test 배정 고정용
    lab = info.get("label", info["level"])
    twist = (0 if lab == "basic" else 1) + len(mods)
    diff = "쉬움" if twist == 0 else ("어려움" if lab == "hard" or twist >= 2 else "보통")

    return {
        "kind": k.__name__[2:], "trap": info.get("trap", ""), "mods": mods, "difficulty": diff, "_diff_select": diff_select,
        "form": form,
        "brief": {"story": info["story"], "target_desc": (W["players"][tgt]["class"] if tgt else None), "must_include": must,
                  "must_not_include": must_not, "time_expr": texpr, "slang": "slang" in mods, "target_known": target_known},
        "gold": {"primary": primary, "secondary": info["secondary"], "type_mismatch": form_type != primary,
                 "related_id": rid_written or None, "target": tgt if (tgt and target_known) else None,
                 "occurred_date": str(d) if d else None, "fact_check": fact, "priority": pr},
    }


LEVEL = {"basic": set(), "trap": set(), "hard": set()}
ALLOW, KIND_FORM = {}, {}


def _probe_kinds():
    """각 씨앗 함수를 임시 세계에서 한 번 실행해 level·allow·form_type을 알아낸다."""
    global W
    saved = (json.loads(json.dumps(W)), set(_used), _acc[0], {k: set(v) for k, v in _ids.items()}, rng.getstate())
    for ks in KINDS.values():
        for k in ks:
            info = k({})
            LEVEL[info["level"]].add(k.__name__)
            ALLOW[k.__name__] = info["allow"]
            KIND_FORM[k.__name__] = bool(info.get("form_type"))
    W, _u, _acc[0], ids, st = saved
    _used.clear(); _used.update(_u); _ids.clear(); _ids.update(ids); rng.setstate(st)


def main():
    for i, loc in enumerate(BUG_SPOTS, 1):
        W["known_bugs"][f"BUG-{i:02d}"] = {"location": loc, "description": "벽·지형 틈으로 지형 밖에 들어가 보스 공격을 받지 않음",
                                           "reported_at": str(TODAY - timedelta(days=rng.randint(5, 30))), "patched_at": None}
    for cls, (sk, eff) in INVINCIBLE.items():
        W["class_skills"].append({"class": cls, "skill": sk, "effect": eff})
    for _ in range(40):  # 배경 플레이어
        noise(player())
    _probe_kinds()

    items = []
    for typ, (dev, test, e, m, h) in COUNTS.items():
        levels = ["쉬움"] * e + ["보통"] * m + ["어려움"] * h
        splits = ["dev"] * dev + ["test"] * test
        rng.shuffle(splits)
        for j, (lv, sp) in enumerate(zip(levels, splits)):
            it = make_item(typ, lv, j)
            it["split"] = sp
            items.append(it)
    # dev/test를 유형×난이도별로 1:2에 가깝게 다시 나눈다 (층화). 세계 생성 난수에 영향이 없도록 별도 난수를 쓴다.
    srng = random.Random(7)
    for typ, (dev, test, *_) in COUNTS.items():
        groups = {lv: [it for it in items if it["gold"]["primary"] == typ and it["_diff_select"] == lv] for lv in ("쉬움", "보통", "어려움")}
        total = dev + test
        quota = {lv: round(len(g) * dev / total) for lv, g in groups.items()}
        quota["어려움"] += dev - sum(quota.values())
        for lv, g in groups.items():
            srng.shuffle(g)
            for j, it in enumerate(g):
                it["split"] = "dev" if j < quota[lv] else "test"
    rng.shuffle(items)
    for n, it in enumerate(items, 1):
        it["id"] = f"la-{n:03d}"
        it.pop("_diff_select")
    items.sort(key=lambda x: x["id"])

    SEED_OUT.write_text(json.dumps({"_comment": ["로스트아크 신고 평가셋용 더미 DB. build_dataset.py가 생성. 플레이어·기록은 전부 가상.",
                                                 f"기준일 {TODAY}"], **W}, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(ITEMS_OUT, "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps({"id": it.pop("id"), **it}, ensure_ascii=False) + "\n")

    print("items", len(items), Counter(i["split"] for i in items))
    print("difficulty", Counter(i["difficulty"] for i in items))
    print("fact", Counter(i["gold"]["fact_check"] for i in items))
    print("priority", Counter(i["gold"]["priority"] for i in items))
    print("mismatch", sum(i["gold"]["type_mismatch"] for i in items), "mixed", sum(bool(i["gold"]["secondary"]) for i in items))
    print("kinds", Counter(i["kind"] for i in items))
    print("db", {k: len(v) for k, v in W.items()})


if __name__ == "__main__":
    main()
