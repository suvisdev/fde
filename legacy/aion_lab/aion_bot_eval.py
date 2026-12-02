"""아이온 캐릭터 기록으로 봇/사람 판정 평가 (베이스라인 v1).

- 데이터: external_data/aion_players_merged.csv (정답 Type = Human / Bot, 운영사 제재 목록 기준)
- 표본: 사람 150 + 봇 150 (난수 시드 고정, sample.csv로 저장해 다음 실험도 같은 300명 사용)
- v1: 원본 컬럼 이름과 값만 주고 판정 (컬럼 설명·판단 기준 없음)
- v2a: + 컬럼 설명 (명확한 Task·Constraints)
- v2b: + 판단 기준표 (Rubric). 기준표 숫자는 평가 표본 300명을 뺀 나머지 49,439명에서 계산했다
- v2c: + 애매하면 "판단 보류" (Grounding·Abstention)
- 모델: claude-haiku-5-5, 결과는 JSON Schema로 받음

실행 (fde 폴더에서):
    venv\\Scripts\\python.exe -X utf8 aion_lab\\aion_bot_eval.py [v1|v2a|v2b|v2c]
"""
import csv
import json
import os
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import anthropic
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(ROOT / ".env")
sys.path.insert(0, str(ROOT / "legacy" / "eval"))
from common_metrics import cost_summary, latency_summary  # noqa: E402

MODEL = "claude-haiku-5-5"
HERE = Path(__file__).resolve().parent
SRC = ROOT / "external_data" / "aion_players_merged.csv"
SAMPLE = HERE / "sample_300.csv"
VARIANT = sys.argv[1] if len(sys.argv) > 1 else "v1"
RUN_ID = "aion_v1_baseline" if VARIANT == "v1" else f"aion_{VARIANT}"
OUT = HERE / f"{RUN_ID}_items.csv"

SYSTEM_V1 = "MMORPG 캐릭터의 88일간 행동 기록 집계값을 보고, 이 캐릭터가 사람(Human)인지 게임 봇(Bot)인지 판정해줘."
COLUMNS = """# 컬럼 설명 (88일 집계. 원본에 단위가 적혀 있지 않으니 절대값보다 상대 비교로 본다)
| 컬럼 | 뜻 |
|---|---|
| Login_day_count / Logout_day_count | 88일 중 로그인 / 로그아웃 기록이 있는 날 수 |
| Playtime / playtime_per_day | 총 플레이 시간 / 접속한 날의 하루 평균 플레이 시간 |
| Login_count | 로그인 횟수 |
| ip_count | 접속에 쓴 서로 다른 IP 수 |
| avg_money | 평균 보유 게임머니 |
| Max_level | 최고 레벨 |
| collect_max_count | 채집 관련 횟수 |
| Sit_* | 앉기(휴식) 행동. *_count 횟수, *_per_day 하루 평균, *_ratio 전체 행동 중 비율(%) |
| Exp_get_* / Item_get_* / Money_get_* | 경험치 / 아이템 / 게임머니 획득 행동 (count, per_day, ratio 동일) |
| Abyss_get_* | 진영전(PvP) 포인트 획득 |
| Exp_repair_* | 사망 후 경험치 복구 |
| Use_portal_* / Teleport_* | 포털 / 순간이동 사용 |
| Killed_bypc_* / Killed_bynpc_* | 다른 플레이어 / 몬스터에게 사망 |
| Reborn_* | 부활 |
| Avg_PartyTime | 평균 파티 플레이 시간. 0이면 파티를 하지 않음 |
| GuildAct_count / GuildJoin_count | 길드 활동 / 길드 가입 |
| Social_diversity | 파티·친구·거래·귓속말·메일·상점 교류 상대의 다양성(엔트로피). 0이면 교류가 거의 없음 |"""

RUBRIC = """# 판단 기준 (같은 게임의 다른 캐릭터 49,439명에서 계산한 분포)
| 신호 | 사람 (25% / 중앙값 / 75%) | 봇 (25% / 중앙값 / 75%) |
|---|---|---|
| item_get_count_per_day | 37 / 95 / 191 | 379 / 1,900 / 2,819 |
| exp_get_count_per_day | 47 / 123 / 247 | 305 / 1,799 / 2,864 |
| playtime_per_day | 3,622 / 7,862 / 14,740 | 19,860 / 68,320 / 77,190 |
| sit_count_per_day | 3 / 10 / 25 | 16 / 92 / 455 |
| Item_get_ratio | 8.2 / 12.1 / 15.6 | 15.7 / 22.6 / 27.8 |
| Avg_PartyTime | 1,693 / 3,769 / 5,892 | 0 / 0 / 3,314 (봇의 58%가 0, 사람은 15%만 0) |
| Social_diversity | 0.53 / 0.87 / 1.10 | 0 / 0.32 / 0.69 |
| ip_count | 4 / 8 / 17 | 2 / 3 / 7 |

- 봇의 핵심 신호는 **반복 획득 행동이 사람 범위를 크게 넘는 것**(아이템·경험치 하루 획득이 사람 75% 값의 몇 배)과 **교류가 거의 없는 것**(파티 0, 교류 다양성 낮음, IP 적음)이 함께 나타나는 것이다.
- 한 가지 신호만으로 판정하지 않는다. 플레이 시간이 길어도 파티·교류가 활발하면 열심히 하는 사람일 수 있다.
- 신호마다 사람 쪽인지 봇 쪽인지 표에 대 보고, 봇 쪽 신호가 다수이고 획득 행동 신호가 포함될 때 Bot으로 판정한다."""

ABSTAIN = """# 판단 보류
봇 쪽 신호와 사람 쪽 신호가 섞여 어느 쪽인지 확신할 수 없으면 Unsure로 답한다. 사람을 봇으로 잘못 판정하면 정상 유저가 제재받으므로, 애매하면 Bot보다 Unsure를 고른다."""

SYSTEMS = {
    "v1": SYSTEM_V1,
    "v2a": SYSTEM_V1 + "\n\n" + COLUMNS,
    "v2b": SYSTEM_V1 + "\n\n" + COLUMNS + "\n\n" + RUBRIC,
    "v2c": SYSTEM_V1 + "\n\n" + COLUMNS + "\n\n" + RUBRIC + "\n\n" + ABSTAIN,
}
LABELS = ["Human", "Bot", "Unsure"] if VARIANT == "v2c" else ["Human", "Bot"]
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["label", "reason"],
          "properties": {"label": {"type": "string", "enum": LABELS}, "reason": {"type": "string"}}}


def make_sample() -> list[dict]:
    if SAMPLE.exists():
        return list(csv.DictReader(open(SAMPLE, encoding="utf-8-sig")))
    rows = list(csv.DictReader(open(SRC, encoding="utf-8-sig")))
    rnd = random.Random(42)
    pick = rnd.sample([r for r in rows if r["Type"] == "Human"], 150) + rnd.sample([r for r in rows if r["Type"] == "Bot"], 150)
    rnd.shuffle(pick)
    with open(SAMPLE, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(pick[0].keys())); w.writeheader(); w.writerows(pick)
    return pick


def features(r: dict) -> str:
    return "\n".join(f"{k}: {v}" for k, v in r.items() if k not in ("Actor", "Type"))


client = anthropic.Anthropic(api_key=os.environ["CLAUDE_API_KEY"])


def judge(r: dict) -> dict:
    t0 = time.time()
    resp = client.messages.create(
        model=MODEL, max_tokens=1000,
        system=[{"type": "text", "text": SYSTEMS[VARIANT], "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": features(r)}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
    )
    u = resp.usage
    out = {"actor": r["Actor"], "gold": r["Type"], "pred": "", "reason": "", "stop_reason": resp.stop_reason,
           "latency_sec": round(time.time() - t0, 3), "input_tokens": u.input_tokens,
           "cache_read_tokens": u.cache_read_input_tokens or 0, "cache_write_tokens": u.cache_creation_input_tokens or 0,
           "output_tokens": u.output_tokens}
    if resp.stop_reason == "end_turn":
        d = json.loads("".join(b.text for b in resp.content if b.type == "text"))
        out["pred"], out["reason"] = d["label"], d["reason"]
    out["correct"] = int(out["pred"] == out["gold"])
    return out


def main() -> None:
    sample = make_sample()
    with ThreadPoolExecutor(max_workers=4) as ex:
        res = list(ex.map(judge, sample))
    with open(OUT, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(res[0].keys())); w.writeheader(); w.writerows(res)
    n = len(res); tp = sum(r["gold"] == "Bot" and r["pred"] == "Bot" for r in res)
    fp = sum(r["gold"] == "Human" and r["pred"] == "Bot" for r in res)
    fn = sum(r["gold"] == "Bot" and r["pred"] != "Bot" for r in res)
    prec = tp / (tp + fp) if tp + fp else 0; rec = tp / (tp + fn) if tp + fn else 0
    print(f"run={RUN_ID} n={n} accuracy={sum(r['correct'] for r in res)/n:.3f}")
    print(f"봇 판정 precision={prec:.3f} recall={rec:.3f} f1={(2*prec*rec/(prec+rec) if prec+rec else 0):.3f}")
    print("혼동행렬 (정답→예측):", {g: {p: sum(r['gold'] == g and r['pred'] == p for r in res) for p in ("Human", "Bot", "Unsure", "")} for g in ("Human", "Bot")})
    dec = [r for r in res if r["pred"] in ("Human", "Bot")]
    print(f"판정한 비율(coverage)={len(dec)/n:.3f}  판정한 것 중 정확도={(sum(r['correct'] for r in dec)/len(dec) if dec else 0):.3f}  사람을 봇으로 오판={fp}/150")
    print("거절/실패:", sum(r["pred"] == "" for r in res))
    print("latency:", latency_summary([r["latency_sec"] for r in res]))
    print("cost:", cost_summary(MODEL, [{k: r[k] for k in ("input_tokens", "cache_read_tokens", "cache_write_tokens", "output_tokens")} for r in res], sum(r["correct"] for r in res)))


if __name__ == "__main__":
    main()
