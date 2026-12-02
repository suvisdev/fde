"""2단계: 문항마다 신고 글(접수 폼의 '상세 내용')을 Haiku로 쓴다.

- 입력: items_draft.jsonl (build_dataset.py 산출물)
- 출력: lostark_eval.jsonl (최종 평가셋), lostark_eval.csv (엑셀로 보기용)
- 정답(gold)은 건드리지 않는다. Haiku는 글만 쓴다.
- 글이 조건(꼭 넣을 말, 넣으면 안 되는 말)을 어기면 무엇을 어겼는지 알려 주고 다시 쓰게 한다 (최대 3번).
- 결과는 texts_cache.json에 저장해 다시 돌려도 이미 쓴 문항은 API를 부르지 않는다.

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe -X utf8 game_ops\\eval_design\\write_texts.py
"""
import csv
import hashlib
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import claude_headless as headless  # noqa: E402  Claude Code 헤드리스 모드(claude -p)로 호출

MODEL = headless.MODEL
CACHE = HERE / "texts_cache.json"
_lock = threading.Lock()

SYSTEM = """로스트아크 유저가 운영팀 신고 접수 폼의 '상세 내용' 칸에 쓰는 글을 작성한다. 이 글은 신고 처리 AI를 평가하는 시험 문항으로 쓰인다.

# 작성 규칙
- 신고자 본인이 1인칭으로 쓴 것처럼, 실제 게임 유저 말투(구어체, 짧은 문장, 맞춤법이 조금 틀려도 됨)로 1~4문장.
- story는 신고자가 겪은 상황이다. story의 괄호 안 내용은 글을 어떻게 쓸지에 대한 지시이니 따르되, 괄호 내용을 글에 그대로 옮기지 않는다.
- must_include의 문자열은 글자 하나 바꾸지 않고 그대로 넣는다 (닉네임, 레이드·거래·우편 번호, 시간 표현).
- must_not_include의 문자열은 절대 넣지 않는다.
- target_known이 false면 대상의 닉네임을 모르는 상황이다. "닉은 기억 안 나요"처럼 쓰고, 대상은 target_desc(직업)나 역할로만 묘사한다.
- slang이 true면 로스트아크 유저 은어를 자연스럽게 섞는다 (예: 공팟, 폿, 딜찍누, 기믹, 숙코, 먹튀, 버스, 쌀먹, 잠수, 트롤러).
- 신고 유형을 판정하거나 운영 정책을 설명하지 않는다. 신고자가 겪은 일과 바라는 것만 쓴다.
- form은 신고자가 폼의 다른 칸에 이미 적은 값이다. 글에서 다시 언급해도 되고 안 해도 된다."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["text"], "properties": {"text": {"type": "string"}}}


SLANG = ["공팟", "폿", "딜찍누", "기믹", "숙코", "먹튀", "버스", "쌀먹", "잠수", "트롤러", "공대", "딜러", "서폿", "숙제", "트라이", "깡", "ㅈㄴ", "ㄹㅇ"]


def violations(text: str, brief: dict) -> list[str]:
    out = [f"'{m}'를 그대로 넣지 않았다" for m in brief["must_include"] if m not in text]
    if brief["slang"] and sum(w in text for w in SLANG) < 3:
        out.append("slang이 true인데 은어가 거의 없다. 로아 은어를 3개 이상 섞어라")
    out += [f"'{m}'를 넣으면 안 되는데 넣었다" for m in brief["must_not_include"] if m in text]
    return out


def write_one(it: dict, cache: dict) -> dict:
    brief = it["brief"]
    key = hashlib.sha1(json.dumps([brief, it["form"]], ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16]
    old = cache.get(it["id"], {})
    if old.get("key") == key and not violations(old.get("text", ""), brief):
        return old
    form_view = {k: v for k, v in it["form"].items() if k not in ("reporter",) and v not in ("", [], False)}
    request = json.dumps({**brief, "form": form_view}, ensure_ascii=False)
    prompt = request
    usage = {"input": 0, "output": 0}
    text, errs = "", ["not written"]
    for attempt in range(3):
        r = headless.call(SYSTEM, prompt, schema=SCHEMA, effort="low")
        usage["input"] += r.usage["input"] + r.usage["cache_read"] + r.usage["cache_write"]
        usage["output"] += r.usage["output"]
        if r.error or r.stop_reason != "end_turn":
            errs = [f"stop_reason={r.stop_reason} {r.error or ''}".strip()]
            continue
        text = r.structured["text"].strip()
        errs = violations(text, brief)
        if not errs:
            break
        # 헤드리스는 한 번에 한 턴이라, 이전 답과 위반 내용을 다음 요청에 함께 넣는다
        prompt = (f"{request}\n\n<이전에 쓴 글>\n{text}\n</이전에 쓴 글>\n"
                  f"규칙 위반: {'; '.join(errs)}. 위반을 고쳐서 다시 써줘.")
    rec = {"key": key, "text": text, "ok": not errs, "errors": errs, "attempts": attempt + 1, "usage": usage}
    with _lock:
        cache[it["id"]] = rec
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    return rec


def main():
    items = [json.loads(l) for l in open(HERE / "items_draft.jsonl", encoding="utf-8")]
    cache = json.loads(CACHE.read_text(encoding="utf-8")) if CACHE.exists() else {}
    with ThreadPoolExecutor(max_workers=4) as ex:
        recs = list(ex.map(lambda it: write_one(it, cache), items))
    final = []
    for it, rec in zip(items, recs):
        final.append({"id": it["id"], "split": it["split"], "difficulty": it["difficulty"], "kind": it["kind"], "trap": it["trap"],
                      "mods": it["mods"], "form": {**it["form"], "detail": rec["text"]}, "gold": it["gold"], "text_ok": rec["ok"]})
    with open(HERE / "lostark_eval.jsonl", "w", encoding="utf-8") as f:
        for x in final:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    with open(HERE / "lostark_eval.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "split", "난이도", "씨앗", "함정", "비틀기", "폼:유형", "폼:번호", "폼:대상", "폼:모름", "폼:시각", "상세 내용",
                    "정답:대표", "정답:함께", "정답:신고유형다름", "정답:번호", "정답:대상", "정답:날짜", "정답:사실확인", "정답:우선순위", "글 조건 통과"])
        for x in final:
            fm, g = x["form"], x["gold"]
            w.writerow([x["id"], x["split"], x["difficulty"], x["kind"], x["trap"], ",".join(x["mods"]), fm["type"], fm["related_id"],
                        fm["target"], "모름" if fm["target_unknown"] else "", fm["occurred_at"], fm["detail"], g["primary"], ",".join(g["secondary"]),
                        "예" if g["type_mismatch"] else "", g["related_id"] or "", g["target"] or "", g["occurred_date"] or "",
                        g["fact_check"], g["priority"], "O" if x["text_ok"] else "X"])
    tin = sum(r["usage"]["input"] for r in recs); tout = sum(r["usage"]["output"] for r in recs)
    print(f"items={len(final)} ok={sum(r['ok'] for r in recs)} retried={sum(r['attempts'] > 1 for r in recs)} tokens in={tin} out={tout}")
    for it, r in zip(items, recs):
        if not r["ok"]:
            print("FAIL", it["id"], r["errors"])


if __name__ == "__main__":
    main()
