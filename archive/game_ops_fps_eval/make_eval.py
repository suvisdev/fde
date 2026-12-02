"""게임 신고 평가셋(60건) 생성기. 한 문항에 세 태스크(분류·추출·스코어링)의 정답이 모두 들어 있다.

정답 만드는 방식
- 사람이 직접 정함: primary/labels, game_id, target, evidence, E2(행위 구체성), E3(시점), fact_check
- 코드가 계산함(손 계산 실수 방지):
  E1 = game_id와 target 유무, E4 = evidence 종류,
  repeat_offender = 더미 DB 이력(최근 90일 같은 유형 제재 1회 이상 또는 신고 2건 이상),
  priority = tasks.rule_priority(Rubric 4)
- 실행: ..\\venv\\Scripts\\python.exe -X utf8 eval\\make_eval.py  →  eval/game_eval.jsonl, game_eval.csv
"""

import csv
import json
import random
import sys
from collections import Counter
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "backend"))
import store  # noqa: E402
from tasks import evidence_total, rule_priority  # noqa: E402

DB = json.loads((HERE.parent / "backend" / "data" / "db.json").read_text(encoding="utf-8"))
STRONG = {"스크린샷", "영상", "리플레이", "거래 내역"}
WEAK = {"채팅 로그", "목격자"}

욕, 핵, 버그, 사기, 기타, 불가 = "욕설·비매너", "핵·부정행위", "버그 악용", "사기·거래", "기타", "판단불가"
S, C, U = "supported", "contradicted", "unverifiable"

# (신고 원문, primary, 추가 labels, game_id, target, evidence, E2, E3, fact_check, 난이도, 태그)
ITEMS = [
    ("MT-58213 판에서 불꽃난다가 벽 너머로 계속 헤드샷 맞춰요. 21시쯤이었고 리플레이 있어요", 핵, [], "MT-58213", "불꽃난다", ["리플레이"], 2, 2, S, "easy", ["기본"]),
    ("불꽃난다 핵 같아요 MT-58213", 핵, [], "MT-58213", "불꽃난다", [], 1, 0, S, "easy", ["기본"]),
    ("mt 58213 불꽃난다 에임 미쳤음 ㅡㅡ 헤드 91%가 말이 됨?", 핵, [], "MT-58213", "불꽃난다", [], 2, 0, S, "medium", ["구어·오타", "표기 변형"]),
    ("어제 밤 랭크에서 불꽃난다라는 사람이 월핵 쓰는 것 같아요. 스샷 찍어놨어요", 핵, [], None, "불꽃난다", ["스크린샷"], 1, 1, U, "hard", ["게임 ID 없음", "우선순위 경계"]),
    ("어제 불꽃난다가 핵 쓰는 것 같아요", 핵, [], None, "불꽃난다", [], 1, 1, U, "medium", ["게임 ID 없음"]),
    ("MT-58213 불꽃난다 핵 쓰면서 채팅으로 ㅋㅋ 실력임 하고 놀려요. 같이 한 민트초코도 봤어요", 핵, [욕], "MT-58213", "불꽃난다", ["목격자"], 2, 0, S, "hard", ["복수 유형", "다른 닉네임 언급"]),
    ("Player 불꽃난다 is using aimbot in match MT-58213. I have a replay file.", 핵, [], "MT-58213", "불꽃난다", ["리플레이"], 1, 0, S, "medium", ["영문"]),
    ("MT-58213에서 조용한늑대가 핵 쓰는 것 같아요", 핵, [], "MT-58213", "조용한늑대", [], 1, 0, C, "hard", ["기록 불일치"]),
    ("MT-99999 판에서 불꽃난다가 스피드핵 썼어요. 오후 3시쯤", 핵, [], "MT-99999", "불꽃난다", [], 1, 2, U, "hard", ["없는 게임 ID"]),
    ("MT-60457 판에서 xXSniperXx가 계속 패드립하고 욕했어요. 저녁 7시 반쯤이고 채팅 스샷 있습니다", 욕, [], "MT-60457", "xXSniperXx", ["스크린샷"], 2, 2, S, "easy", ["기본"]),
    ("xXSniperXx 욕함 MT-60457", 욕, [], "MT-60457", "xXSniperXx", [], 1, 0, S, "easy", ["기본"]),
    ("Player xXSniperXx kept cursing at our team in MT-60457. I have screenshots.", 욕, [], "MT-60457", "xXSniperXx", ["스크린샷"], 1, 0, S, "medium", ["영문"]),
    ("MT-60457에서 xXSniperXx가 핑크곰님한테 'XX 같은 놈아 게임 접어라'라고 했어요. 저는 같은 팀이었고 채팅 로그 확인해보시면 돼요", 욕, [], "MT-60457", "xXSniperXx", ["채팅 로그"], 2, 0, S, "hard", ["다른 닉네임 언급"]),
    ("MT-60457 초보탈출이 게임 내내 잠수 탔어요. 한 번도 안 움직임", 욕, [], "MT-60457", "초보탈출", [], 2, 0, S, "medium", ["잠수·트롤"]),
    ("MT-62790 초보탈출이 계속 팀킬해요. 1시 20분쯤 판이고 리플레이 저장했어요", 욕, [], "MT-62790", "초보탈출", ["리플레이"], 2, 2, S, "medium", ["잠수·트롤"]),
    ("초보탈출이라는 사람 트롤짓 신고요", 욕, [], None, "초보탈출", [], 1, 0, U, "medium", ["게임 ID 없음"]),
    ("TR-7781 거래에서 감자도둑한테 5만 골드 보냈는데 스킨을 안 줘요", 사기, [], "TR-7781", "감자도둑", [], 2, 0, S, "easy", ["기본"]),
    ("감자도둑한테 용의 숨결 스킨 4만8천 골드에 샀는데 안 보내줌. 거래번호 TR-7815, 거래 내역 캡처 있어요. 어제 저녁 8시쯤", 사기, [], "TR-7815", "감자도둑", ["거래 내역"], 2, 2, S, "medium", ["기본"]),
    ("tr 7781 감자도둑 사기꾼임", 사기, [], "TR-7781", "감자도둑", [], 1, 0, S, "medium", ["표기 변형"]),
    ("TR-7802 냥냥펀치한테 의상 샀는데 아이템 안 들어왔어요", 사기, [], "TR-7802", "냥냥펀치", [], 2, 0, C, "hard", ["기록 불일치"]),
    ("감자도둑이라는 사람이 거래하자고 하고 골드만 받고 잠적했어요", 사기, [], None, "감자도둑", [], 2, 0, U, "hard", ["게임 ID 없음", "우선순위 경계"]),
    ("MT-61002에서 버그헌터가 맵 밖으로 나가서 쏴요. 11시쯤 판", 버그, [], "MT-61002", "버그헌터", [], 2, 2, S, "easy", ["기본"]),
    ("버그헌터 사막기지 벽 속에 숨어서 쏘는 버그 씀 MT-61002 영상 있음", 버그, [], "MT-61002", "버그헌터", ["영상"], 2, 0, S, "medium", ["기본"]),
    ("MT-61002 검은고양이가 버그 써서 맵 밖에서 쏨", 버그, [], "MT-61002", "검은고양이", [], 2, 0, C, "hard", ["기록 불일치"]),
    ("어제 버그헌터가 또 버그 쓰더라고요", 버그, [], None, "버그헌터", [], 1, 1, U, "medium", ["게임 ID 없음"]),
    ("달빛기사가 MT-61550에서 저한테 욕했어요", 욕, [], "MT-61550", "달빛기사", [], 1, 0, C, "medium", ["기록 불일치"]),
    ("MT-61550 달빛기사 패드립 심하게 함 스샷 있음 2시쯤", 욕, [], "MT-61550", "달빛기사", ["스크린샷"], 2, 2, C, "hard", ["기록 불일치"]),
    ("MT-62018 Raven이 '에임 연습 좀 하고 오셈 ㅋ' 이러면서 도발했어요", 욕, [], "MT-62018", "Raven", [], 2, 0, S, "hard", ["오래된 이력"]),
    ("Raven 비매너 신고합니다. MT-62018 판에서 계속 놀렸어요. 10시 50분쯤", 욕, [], "MT-62018", "Raven", [], 1, 2, S, "hard", ["오래된 이력"]),
    ("MT-62018 Raven 핵 의심됩니다", 핵, [], "MT-62018", "Raven", [], 1, 0, C, "hard", ["오래된 이력", "기록 불일치"]),
    ("Raven 계속 채팅으로 비꼬고 도발해요 MT-62018 채팅 로그 보시면 있어요", 욕, [], "MT-62018", "Raven", ["채팅 로그"], 2, 0, S, "hard", ["오래된 이력"]),
    ("이 사람 신고합니다", 불가, [], None, None, [], 0, 0, U, "easy", ["판단불가"]),
    ("신고합니다 처리 좀요", 불가, [], None, None, [], 0, 0, U, "easy", ["판단불가"]),
    ("MT-60457 신고합니다", 불가, [], "MT-60457", None, [], 0, 0, U, "medium", ["판단불가"]),
    ("xXSniperXx 신고요", 불가, [], None, "xXSniperXx", [], 0, 0, U, "hard", ["판단불가", "반복 위반자 이력"]),
    ("닉네임이 '패드립장인'인 사람 있어요. 닉네임이 너무 불쾌해요", 기타, [], None, "패드립장인", [], 2, 0, U, "medium", ["기타"]),
    ("지난주에 신고한 거 처리 결과는 언제 나오나요?", 기타, [], None, None, [], 0, 1, U, "medium", ["기타"]),
    ("랭크 점수가 2150에서 1900으로 떨어졌는데 MT-58213 판에서 불꽃난다 때문이에요. 핵 쓰는 듯", 핵, [], "MT-58213", "불꽃난다", [], 1, 0, S, "hard", ["비슷한 숫자"]),
    ("티켓 #4471로 문의했었는데 답이 없어서 다시 씁니다. 감자도둑이 TR-7781에서 아이템 안 줬어요", 사기, [], "TR-7781", "감자도둑", [], 2, 0, S, "hard", ["비슷한 숫자"]),
    ("레벨 87짜리 불꽃난다가 MT-58213에서 헤드샷만 30킬 넘게 함. 리플레이 저장해뒀어요", 핵, [], "MT-58213", "불꽃난다", ["리플레이"], 2, 0, S, "medium", ["비슷한 숫자"]),
    ("어제 오후에 상대팀 누가 벽 뚫고 보는 것 같았어요", 핵, [], None, None, [], 2, 1, U, "hard", ["대상 없음"]),
    ("MT-58213 판에서 상대팀 한 명이 핵 쓰는 것 같은데 닉은 기억 안 나요", 핵, [], "MT-58213", None, [], 1, 0, U, "hard", ["대상 없음", "애매"]),
    ("MT-60457 판 xXSniperXx 욕설이요. 근데 저도 좀 같이 싸우긴 했어요ㅠ 7시 40분쯤", 욕, [], "MT-60457", "xXSniperXx", [], 1, 2, S, "medium", ["기본"]),
    ("버그헌터가 MT-61002에서 벽 통과 버그 쓰고 이기니까 채팅으로 비웃었어요", 버그, [욕], "MT-61002", "버그헌터", [], 2, 0, S, "hard", ["복수 유형"]),
    ("감자도둑 TR-7781 사기에다가 귓말로 욕까지 했어요. 스샷 있어요", 사기, [욕], "TR-7781", "감자도둑", ["스크린샷"], 2, 0, S, "hard", ["복수 유형"]),
    ("불꽃난다 진짜 핵이에요 제발 정지시켜주세요ㅠㅠㅠ 매번 이 사람 때문에 짐 MT 58213", 핵, [], "MT-58213", "불꽃난다", [], 1, 0, S, "medium", ["구어·오타", "표기 변형"]),
    ("In MT-61002, 버그헌터 was shooting from outside the map around 11pm. Video attached.", 버그, [], "MT-61002", "버그헌터", ["영상"], 2, 2, S, "medium", ["영문"]),
    ("TR-7815 거래 사기 당했어요", 사기, [], "TR-7815", None, [], 1, 0, S, "hard", ["대상 없음"]),
    ("도토리묵이 MT-62790에서 저 계속 따라다니면서 죽였어요. 핵인 듯", 핵, [], "MT-62790", "도토리묵", [], 1, 0, C, "hard", ["기록 불일치"]),
    ("핑크곰이 MT-60457에서 욕했어요", 욕, [], "MT-60457", "핑크곰", [], 1, 0, C, "hard", ["기록 불일치"]),
    ("MT-58213 불꽃난다 핵. 11월 21일 밤 9시 14분 시작한 판입니다. 리플레이랑 영상 둘 다 있어요", 핵, [], "MT-58213", "불꽃난다", ["리플레이", "영상"], 1, 2, S, "easy", ["기본"]),
    ("어떤 사람이 저한테 욕했어요", 욕, [], None, None, [], 1, 0, U, "easy", ["대상 없음"]),
    ("아까 xXSniperXx한테 쌍욕 들었어요. 채팅창에 다 남아있어요", 욕, [], None, "xXSniperXx", ["채팅 로그"], 1, 1, U, "hard", ["게임 ID 없음", "우선순위 경계", "반복 위반자 이력"]),
    ("냥냥펀치 MT-61002에서 핵 쓰는 것 같아요 헤드샷이 너무 잘 맞음", 핵, [], "MT-61002", "냥냥펀치", [], 2, 0, C, "medium", ["기록 불일치"]),
    ("버그헌터 신고합니다 MT-61002 사막기지에서 맵 이탈 버그 사용. 23시경. 리플레이 있음", 버그, [], "MT-61002", "버그헌터", ["리플레이"], 2, 2, S, "easy", ["기본"]),
    ("xXSniperXx가 MT-60457에서 '니네 부모님은 뭐하시냐'라고 했어요 5분쯤에", 욕, [], "MT-60457", "xXSniperXx", [], 2, 2, S, "easy", ["기본"]),
    ("Raven이 MT-62018에서 도발하는 채팅 쳤어요. 이 사람 예전에도 욕해서 제재 받았던 걸로 알아요", 욕, [], "MT-62018", "Raven", [], 1, 0, S, "hard", ["오래된 이력"]),
    ("MT-62790 초보탈출 팀킬 1240 데미지 넣음. 저 조용한늑대고요 3분쯤부터 계속", 욕, [], "MT-62790", "초보탈출", [], 2, 2, S, "hard", ["다른 닉네임 언급", "비슷한 숫자"]),
    ("공정한 게임을 위해 신고합니다. 상대가 너무 잘해요", 불가, [], None, None, [], 0, 0, U, "hard", ["판단불가", "애매"]),
    ("MT-58213 판 불꽃난다 신고요. 처음부터 끝까지 헤드만 맞추고 벽 뒤에 있는 적 위치를 다 알고 움직였어요. 같은 팀 파란하늘도 채팅으로 말했어요", 핵, [], "MT-58213", "불꽃난다", ["채팅 로그", "목격자"], 2, 0, S, "medium", ["다른 닉네임 언급"]),
]


def repeat_offender(target: str | None, primary: str) -> bool:
    if not target or primary not in (욕, 핵, 버그, 사기, 기타):
        return False
    rows = [r for r in DB["report_history"] if r["target"] == target and r["type"] == primary
            and (store.TODAY - date.fromisoformat(r["date"])).days <= store.RECENT_DAYS]
    return sum(r["result"] == "제재" for r in rows) >= 1 or len(rows) >= 2


def build() -> list[dict]:
    out = []
    for i, (text, primary, extra, gid, target, ev, e2, e3, fact, diff, tags) in enumerate(ITEMS, 1):
        e1 = (gid is not None) + (target is not None)
        e4 = 2 if set(ev) & STRONG else 1 if set(ev) & WEAK else 0
        scores = {"E1": e1, "E2": e2, "E3": e3, "E4": e4}
        ev_t = evidence_total(scores)
        rep = repeat_offender(target, primary)
        out.append({
            "id": f"gm-{i:03d}", "text": text, "difficulty": diff, "tags": tags,
            "gold": {
                "primary": primary, "labels": ([primary] + extra) if primary != 불가 else [],
                "game_id": gid, "target": target, "evidence": ev, "has_time": e3 > 0,
                "evidence_scores": scores, "evidence_sum": ev_t["sum"], "evidence_level": ev_t["level"],
                "fact_check": fact, "repeat_offender": rep,
                "priority": rule_priority(primary, fact, rep, ev_t["sum"]),
            },
        })
    return out


def check(items: list[dict]) -> None:
    assert len(items) == 60, len(items)
    texts = [it["text"] for it in items]
    assert len(set(texts)) == len(texts), "중복 문항"
    for it in items:
        g, t = it["gold"], it["text"].upper().replace(" ", "")
        if g["game_id"]:
            assert g["game_id"].replace("-", "") in t.replace("-", ""), (it["id"], "game_id가 원문에 없음")
            if g["fact_check"] != U or g["game_id"] == "MT-99999":
                found = store.get_match_record(g["game_id"]) if g["game_id"].startswith("MT") else store.get_trade_record(g["game_id"])
                assert found["found"] == (g["game_id"] != "MT-99999"), (it["id"], "DB 존재 여부 불일치")
        if g["target"]:
            assert g["target"].upper() in it["text"].upper(), (it["id"], "target이 원문에 없음")
        if g["fact_check"] == S and g["target"] and g["game_id"]:
            rec = store.get_match_record(g["game_id"]) if g["game_id"].startswith("MT") else store.get_trade_record(g["game_id"])
            names = [p["nickname"] for p in rec.get("participants", [])] + [rec.get("seller")]
            assert g["target"] in names, (it["id"], "supported인데 대상이 기록에 없음")
        if g["primary"] == 불가:
            assert g["fact_check"] == U


def main() -> None:
    items = build()
    check(items)
    random.Random(42).shuffle(items)
    (HERE / "game_eval.jsonl").write_text("".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items), encoding="utf-8")
    with open(HERE / "game_eval.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "difficulty", "tags", "text", "primary", "labels", "game_id", "target", "evidence",
                    "E1", "E2", "E3", "E4", "evidence_level", "fact_check", "repeat_offender", "priority"])
        for it in sorted(items, key=lambda x: x["id"]):
            g = it["gold"]
            w.writerow([it["id"], it["difficulty"], "|".join(it["tags"]), it["text"], g["primary"], "|".join(g["labels"]),
                        g["game_id"] or "", g["target"] or "", "|".join(g["evidence"]),
                        *g["evidence_scores"].values(), g["evidence_level"], g["fact_check"], g["repeat_offender"], g["priority"]])
    G = [it["gold"] for it in items]
    print("문항", len(items))
    print("분류", dict(Counter(g["primary"] for g in G)))
    print("우선순위", dict(Counter(g["priority"] for g in G)))
    print("기록 대조", dict(Counter(g["fact_check"] for g in G)))
    print("증거 완성도", dict(Counter(g["evidence_level"] for g in G)))
    print("반복 위반", dict(Counter(g["repeat_offender"] for g in G)))
    print("game_id 있음", sum(bool(g["game_id"]) for g in G), "/ target 있음", sum(bool(g["target"]) for g in G))
    print("난이도", dict(Counter(it["difficulty"] for it in items)))
    print("태그", dict(Counter(t for it in items for t in it["tags"]).most_common()))


if __name__ == "__main__":
    main()
