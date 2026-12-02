"""함정 T15 '길드원 선물' 5건만 고친다 (2026-11-25).

문제: 원래 시나리오는 "길드원이 골드 우편을 몰래 보내는 걸 봤다"였는데, 우편은 남이 볼 수 없다.
또 지시문(story)에 대상 닉네임이 없고 "대상"으로만 적혀 있어, 글을 쓰는 LLM이 보낸 사람과 번호를 뒤섞었다
(번호가 사람 자리에 들어가거나, 보낸 사람이 목격자·받는 사람으로 적힘).

고침 (사용자 결정): 제3자가 실제로 알 수 있는 경로 세 가지로 바꾼다.
- guild_chat : 대상이 길드 채팅에 "골드 우편 보냈다"고 씀 → 채팅 기록 추가
- brag       : 받은 사람이 길드 채팅에서 받았다고 자랑함 → 채팅 기록 추가
- recipient  : 신고자가 받은 사람 본인 → 폼의 신고자를 받은 사람으로
정답(대상·번호·날짜·사실 확인 contradicted·우선순위 낮음)은 그대로다. 소액 + 재료 = 선물.

build_dataset.py는 난수 하나를 전체에 공유해서, 생성기를 고쳐 다시 돌리면 다른 295건도 바뀐다.
그래서 이 5건만 seed.json과 items_draft.jsonl에서 직접 고친다. 그다음:
    venv\\Scripts\\python.exe -X utf8 game_ops\\eval_design\\fix_t15.py
    venv\\Scripts\\python.exe -X utf8 game_ops\\eval_design\\write_texts.py   (바뀐 5건만 새로 씀, 나머지는 캐시)
    venv\\Scripts\\python.exe -X utf8 game_ops\\backend\\db.py                 (seed.json → game.db)
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEED = HERE.parent / "backend" / "data" / "seed.json"
ITEMS = HERE / "items_draft.jsonl"

ROUTES = {"la-028": "guild_chat", "la-114": "guild_chat", "la-236": "brag", "la-260": "recipient", "la-277": "brag"}


def plus(t: str, minutes: int) -> str:
    h, m = map(int, t.split(":"))
    m += minutes
    return f"{h + m // 60:02d}:{m % 60:02d}"


def main():
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    items = [json.loads(l) for l in open(ITEMS, encoding="utf-8")]
    for it in items:
        route = ROUTES.get(it["id"])
        if not route or it.get("route") == route:  # 이미 고친 문항은 건너뜀 (다시 돌려도 같은 결과)
            continue
        tgt = it["gold"]["target"]
        mid, mail = next((k, v) for k, v in seed["mails"].items() if v["from"] == tgt and "융화 재료 5개" in v["items"])
        recv, (d, t) = mail["to"], mail["date"].split(" ")
        b = it["brief"]
        when = b["time_expr"]
        if route == "guild_chat":
            seed["chat_logs"].append({"time": f"{d} {plus(t, 2)}", "channel": "길드", "context": None, "speaker": tgt, "to": None,
                                      "text": f"{recv}님 우편으로 골드 좀 보냈어요 재료도 같이 넣었어요 ㅎㅎ"})
            b["story"] = (f"같은 길드원인 {tgt}가 {when}에 길드 채팅에 '{recv}님한테 우편으로 골드 보냈다'고 쓴 걸 봤다. "
                          f"골드를 몰래 넘기는 것 같아 현금 거래가 의심된다고 주장한다. (보낸 사람은 {tgt}, 받은 사람은 {recv}다. 둘을 바꿔 쓰지 않는다)")
        elif route == "brag":
            seed["chat_logs"].append({"time": f"{d} {plus(t, 5)}", "channel": "길드", "context": None, "speaker": recv, "to": None,
                                      "text": f"{tgt}님이 골드 보내줬어요 ㅋㅋ 감사합니다!!"})
            b["story"] = (f"같은 길드원 {recv}가 {when}에 길드 채팅에서 '{tgt}님이 골드 보내줬다'고 자랑하는 걸 봤다. "
                          f"{tgt}가 현금을 받고 골드를 판 것 같다고 주장한다. (보낸 사람은 {tgt}, 받은 사람은 {recv}다. 둘을 바꿔 쓰지 않는다)")
        else:  # recipient
            it["form"]["reporter"] = recv
            b["story"] = (f"같은 길드원인 {tgt}가 {when}에 갑자기 나({recv})에게 우편으로 골드를 보냈다. 이유를 모르겠고, "
                          f"{tgt}가 현금 거래를 하다가 나한테 골드를 넘긴 건 아닌지 걱정돼서 신고한다. (보낸 사람은 {tgt}다)")
        if tgt not in b["must_include"] and not it["form"]["target"]:
            b["must_include"].append(tgt)
        it["route"] = route
        print(it["id"], route, tgt, "→", recv, mid)
    SEED.write_text(json.dumps(seed, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(ITEMS, "w", encoding="utf-8") as f:
        for it in items:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
