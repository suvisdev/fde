"""프롬프트 실험 실행·채점 (DESIGN.md 9절).

지시문은 사용자가 쓴 prompts/<버전>_분류.md / _추출.md / _우선순위.md 를 그대로 쓴다 (HTML 주석만 지움).
방식:
  가 (one)   : 지시문 3개를 이어 붙여 1번 호출
  나 (split) : 분류 → (버그·문의면) 추출 → (버그면) 우선순위, 따로 호출
  다 (mid)   : 분류 → (버그·문의면) 추출+우선순위 1번 호출
출력 형식(JSON 스키마)과 "추출은 버그·문의만, 우선순위는 버그만" 이라는 연결 문장은 코드가 붙인다.
숫자 없는 버전("최신버전")은 코드가 작성일 당시 최신 릴리스로 바꾼다 (make_drafts.py와 같은 함수).

정답: 사용자 검수 전에는 Haiku 초안(eval_design/drafts.json) + 사용자 결정(eval_design/gold_overrides.json)이 임시 정답.

실행 (프로젝트 루트에서):
  venv\\Scripts\\python.exe -X utf8 bug_triage\\run_v1.py --mode 가 [--version v1] [--split dev] [--limit N] [--note "바꾼 것과 이유"]
결과: bug_triage/runs/<버전>_<방식>_<split>.json (건별 결과 + 점수)
기록: runs/history.json 에 쌓이고 실험기록.md (버전 비교표 + 바꾼 것 + 지시문 diff)가 다시 만들어진다.
"""
import argparse, json, re, sys, time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # fde 루트: claude_headless
import claude_headless as headless  # noqa: E402
import experiment_log  # noqa: E402

RAW = HERE / "data" / "raw"
TYPES = ["버그", "문의", "개선", "기타"]
ENV_KEYS = ["os", "java", "db", "browser"]
MODES = {"가": "one", "나": "split", "다": "mid"}

# ------------------------------------------------------------------ 스키마 (형식만)
NS = {"type": ["string", "null"]}
EXT = {"type": "object", "additionalProperties": False, "required": ["env", "version", "steps"],
       "properties": {"env": {"type": "object", "additionalProperties": False, "required": ENV_KEYS,
                              "properties": {k: NS for k in ENV_KEYS}},
                      "version": NS, "steps": {"type": "array", "items": {"type": "string"}}}}
S_CLS = {"type": "object", "additionalProperties": False, "required": ["type", "reason"],
         "properties": {"type": {"type": "string", "enum": TYPES}, "reason": {"type": "string"}}}
S_EXT = {"type": "object", "additionalProperties": False, "required": ["extraction"], "properties": {"extraction": EXT}}
S_PRI = {"type": "object", "additionalProperties": False, "required": ["priority", "reason"],
         "properties": {"priority": {"type": "integer", "enum": [1, 2, 3, 4]}, "reason": {"type": "string"}}}
S_EXT_PRI = {"type": "object", "additionalProperties": False, "required": ["extraction", "priority"],
             "properties": {"extraction": EXT, "priority": {"type": ["integer", "null"], "enum": [1, 2, 3, 4, None]}}}
S_ONE = {"type": "object", "additionalProperties": False, "required": ["type", "reason", "extraction", "priority"],
         "properties": {"type": {"type": "string", "enum": TYPES}, "reason": {"type": "string"},
                        "extraction": {"anyOf": [EXT, {"type": "null"}]},
                        "priority": {"type": ["integer", "null"], "enum": [1, 2, 3, 4, None]}}}

# 정보 완성도 (DESIGN §13): 모델은 되물어야 할 정보 목록만, 점수는 코드가 개수로 (정답과 같은 규칙)
ASK_KEYS = ["yona_version", "os", "java", "db", "browser", "logs", "config", "screenshot", "repro_steps", "install_type"]
MISSING = {"type": "array", "items": {"type": "string", "enum": ASK_KEYS}}
S_COMP = {"type": "object", "additionalProperties": False, "required": ["missing"], "properties": {"missing": MISSING}}


def comp_score(missing) -> int | None:
    if missing is None:
        return None
    k = len(set(missing))
    return 2 if k == 0 else 1 if k == 1 else 0


# 코드가 붙이는 연결 문장 (기준 내용은 없음)
GLUE_ONE = ("아래 세 지시를 순서대로 따른다. 먼저 분류하고, 분류가 버그나 문의일 때만 extraction을 채운다(아니면 null). "
            "분류가 버그일 때만 priority를 채운다(아니면 null).")
GLUE_COMP = " 분류가 버그나 문의일 때만 missing(되물어야 할 정보 목록)을 채운다(아니면 null)."
GLUE_MULTI = " type은 유형 목록이다. 유형이 두 개면 추출은 버그나 문의가 하나라도 있을 때, priority는 버그가 있을 때 채운다."
GLUE_MID = "아래 두 지시를 따른다. priority는 이 글이 버그로 분류된 경우에만 채우고, 문의면 null로 둔다."


def load_prompt(version: str, task: str) -> str:
    text = (HERE / "prompts" / f"{version}_{task}.md").read_text(encoding="utf-8")
    return re.sub(r"<!--.*?-->", "", text, flags=re.S).strip()


def load_cls_extra(version: str) -> dict:
    """기법용 추가 칸 (CoT의 '생각', Grounding의 '근거_인용' 등). prompts/<버전>_분류_칸.json 이 있으면
    분류 답(type) **앞에** 붙여, 모델이 그 칸을 먼저 쓰고 나서 유형을 고르게 한다."""
    f = HERE / "prompts" / f"{version}_분류_칸.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}


MULTI_TYPE = {"type": "array", "items": {"type": "string", "enum": TYPES}, "minItems": 1, "maxItems": 2}


def as_multi(schema: dict) -> dict:
    """다중 라벨 버전 (prompts/<버전>_다중라벨 파일이 있을 때): type 칸을 유형 1~2개 목록으로 (DESIGN §17)."""
    return {**schema, "properties": {**schema["properties"], "type": MULTI_TYPE}}


def with_extra(schema: dict, extra: dict) -> dict:
    if not extra:
        return schema
    return {**schema, "required": list(extra) + schema["required"],
            "properties": {**{k: {"type": "string", "description": v} for k, v in extra.items()}, **schema["properties"]}}


# Decomposition(나눠 풀기): prompts/<버전>_분류_1.md, _분류_2.md 가 있으면 분류를 2단계로 호출한다 (따로 방식 전용)
S_STEP1 = {"type": "object", "additionalProperties": False, "required": ["type", "reason"],
           "properties": {"type": {"type": "string", "enum": ["버그또는문의", "개선", "기타"]}, "reason": {"type": "string"}}}
S_STEP2 = {"type": "object", "additionalProperties": False, "required": ["type", "reason"],
           "properties": {"type": {"type": "string", "enum": ["버그", "문의"]}, "reason": {"type": "string"}}}


# ------------------------------------------------------------------ 버전 추정 (make_drafts.py와 같음)
rels = sorted([r for r in json.load(open(RAW / "yona_releases.json", encoding="utf-8")) if not r["draft"] and not r["prerelease"]],
              key=lambda r: r["published_at"])


def resolve_version(ext: dict | None, created: str) -> dict | None:
    if not ext:
        return ext
    v = ext.get("version")
    ext = {**ext, "version_raw": v, "version_estimated": False}
    if v and not re.search(r"\d", v):
        before = [r for r in rels if r["published_at"] <= created]
        if before:
            ext["version"], ext["version_estimated"] = before[-1]["tag_name"].lstrip("v"), True
    return ext


# ------------------------------------------------------------------ 실행
def run_item(issue: dict, mode: str, P: dict) -> dict:
    user = f"제목: {issue['title']}\n{(issue['body'] or '')[:4000]}"
    calls, out = [], {"type": None, "extraction": None, "priority": None}

    def c(system, schema):
        r = headless.call(system, user, schema=schema, effort="low")
        calls.append({"cost": r.cost_usd, "latency": r.latency, "error": r.error})
        return r.structured or {}

    extra = P.get("_extra", {})
    if mode == "one":
        if P.get("_steps"):
            raise SystemExit("나눠 풀기(분류_1/_2)는 따로 방식 전용입니다")
        if P.get("완성도"):
            sch = with_extra(as_multi(S_ONE) if P.get("_multi") else S_ONE, extra)
            cx = P.get("_comp_extra", {})  # 완성도용 추가 칸 (missing 바로 앞)
            sch = {**sch, "required": sch["required"] + list(cx) + ["missing"],
                   "properties": {**sch["properties"], **{k: {"type": "string", "description": v} for k, v in cx.items()},
                                  "missing": {"anyOf": [MISSING, {"type": "null"}]}}}
            d = c("\n\n".join([GLUE_ONE + GLUE_COMP + (GLUE_MULTI if P.get("_multi") else ""), P["분류"], P["추출"], P["완성도"], P["우선순위"]]), sch)
            out["missing"] = d.get("missing")
            out.update({k: d.get(k) for k in cx})
        else:
            d = c("\n\n".join([GLUE_ONE, P["분류"], P["추출"], P["우선순위"]]), with_extra(S_ONE, extra))
        out.update(type=d.get("type"), reason=d.get("reason"), extraction=d.get("extraction"), priority=d.get("priority"),
                   **{k: d.get(k) for k in extra})
    else:
        if P.get("_steps"):
            d = c(P["_steps"][0], S_STEP1)
            out.update(type=d.get("type"), reason=d.get("reason"))
            if out["type"] == "버그또는문의":
                d = c(P["_steps"][1], S_STEP2)
                out.update(type=d.get("type"), reason=d.get("reason"))
        else:
            d = c(P["분류"], with_extra(as_multi(S_CLS) if P.get("_multi") else S_CLS, extra))
            out.update(type=d.get("type"), reason=d.get("reason"), **{k: d.get(k) for k in extra})
        if tset(out["type"]) & {"버그", "문의"}:
            if mode == "split":
                out["extraction"] = c(P["추출"], S_EXT).get("extraction")
                if "버그" in tset(out["type"]):
                    out["priority"] = c(P["우선순위"], S_PRI).get("priority")
            else:  # mid
                if "버그" in tset(out["type"]):
                    d2 = c("\n\n".join([GLUE_MID, P["추출"], P["우선순위"]]), S_EXT_PRI)
                    out.update(extraction=d2.get("extraction"), priority=d2.get("priority"))
                else:
                    out["extraction"] = c(P["추출"], S_EXT).get("extraction")
        if P.get("완성도") and tset(out["type"]) & {"버그", "문의"}:
            out["missing"] = c(P["완성도"], S_COMP).get("missing")
    # 분류와 안 맞는 칸은 버린다 (규칙: 추출·완성도는 버그·문의, 우선순위는 버그). 다중 라벨이면 하나라도 있으면 유지
    if not tset(out["type"]) & {"버그", "문의"}:
        out["extraction"] = None
        out["missing"] = None
    out["completeness"] = comp_score(out.get("missing"))
    if "버그" not in tset(out["type"]):
        out["priority"] = None
    out["extraction"] = resolve_version(out["extraction"], issue["created_at"])
    out["calls"] = calls
    return out


# ------------------------------------------------------------------ 채점
def tset(x) -> set:
    """유형 답을 집합으로 (다중 라벨 DESIGN §17). 문자열 하나, 목록, None 모두 받는다."""
    if not x:
        return set()
    return {x} if isinstance(x, str) else set(x)


def tlabel(x) -> str:
    return "+".join(t for t in TYPES if t in tset(x)) or "없음"


def norm(v) -> str:
    return re.sub(r"\s+", "", str(v or "")).lower().removeprefix("v")


def score(rows: list[dict]) -> dict:
    n = len(rows)
    # 분류 채점 (사용자 결정 11-27): 대표 = 부분 점수(Jaccard: 겹친 유형 수 / 합친 유형 수), 함께 = 완전 일치
    def jac(r):
        g, p = tset(r["gold"]["type"]), tset(r["pred"]["type"])
        return len(g & p) / len(g | p) if g | p else 1.0
    cls_ok = sum(jac(r) for r in rows)
    cls_exact = sum(tset(r["gold"]["type"]) == tset(r["pred"]["type"]) for r in rows)
    per_type = {t: {"n": sum(t in tset(r["gold"]["type"]) for r in rows),
                    "ok": sum(t in tset(r["gold"]["type"]) and t in tset(r["pred"]["type"]) for r in rows)} for t in TYPES}
    confusion = Counter(f'{tlabel(r["gold"]["type"])}→{tlabel(r["pred"]["type"])}' for r in rows
                        if tset(r["gold"]["type"]) != tset(r["pred"]["type"]))
    multi = {"정답_두개": sum(len(tset(r["gold"]["type"])) > 1 for r in rows),
             "예측_두개": sum(len(tset(r["pred"]["type"])) > 1 for r in rows)}

    ex_rows = [r for r in rows if tset(r["gold"]["type"]) & {"버그", "문의"}]
    fields = {}
    for k in ENV_KEYS + ["version"]:
        ok = 0
        for r in ex_rows:
            g = r["gold"]["extraction"] or {}
            p = r["pred"]["extraction"] or {}
            gv = (g.get("env") or {}).get(k) if k != "version" else g.get("version")
            pv = (p.get("env") or {}).get(k) if k != "version" else p.get("version")
            ok += norm(gv) == norm(pv)
        fields[k] = round(ok / len(ex_rows), 3) if ex_rows else None
    st_ok = sum(bool((r["gold"]["extraction"] or {}).get("steps")) == bool((r["pred"]["extraction"] or {}).get("steps")) for r in ex_rows)
    fields["steps_있음없음"] = round(st_ok / len(ex_rows), 3) if ex_rows else None

    pr_rows = [r for r in rows if "버그" in tset(r["gold"]["type"])]
    got = [r for r in pr_rows if r["pred"]["priority"]]
    pri = {"n": len(pr_rows), "exact": round(sum(r["pred"]["priority"] == r["gold"]["priority"] for r in got) / len(pr_rows), 3) if pr_rows else None,
           "mae_매긴것만": round(sum(abs(r["pred"]["priority"] - r["gold"]["priority"]) for r in got) / len(got), 3) if got else None,
           "못매김": len(pr_rows) - len(got)}

    cp_rows = [r for r in rows if tset(r["gold"]["type"]) & {"버그", "문의"} and r["gold"].get("completeness") is not None]
    has_comp = any("completeness" in r["pred"] and r["pred"].get("missing") is not None for r in rows)
    comp = None
    if has_comp and cp_rows:
        got_c = [r for r in cp_rows if r["pred"].get("completeness") is not None]
        comp = {"n": len(cp_rows), "exact": round(sum(r["pred"]["completeness"] == r["gold"]["completeness"] for r in got_c) / len(cp_rows), 3),
                "mae_매긴것만": round(sum(abs(r["pred"]["completeness"] - r["gold"]["completeness"]) for r in got_c) / len(got_c), 3) if got_c else None,
                "못매김": len(cp_rows) - len(got_c)}

    # 전체 = 태스크 점수 평균 (사용자 결정 11-27): 분류 / 추출(칸 평균) / 완성도 정확 / 우선순위 정확. 없는 태스크는 빼고 평균.
    ext_vals = [v for v in fields.values() if v is not None]
    parts = {"분류": cls_ok / n, "추출": sum(ext_vals) / len(ext_vals) if ext_vals else None,
             "완성도": comp["exact"] if comp else None, "우선순위": pri["exact"]}
    used = {k: v for k, v in parts.items() if v is not None}
    overall = {"점수": round(sum(used.values()) / len(used), 3), "포함": list(used)}

    calls = [c for r in rows for c in r["pred"]["calls"]]
    return {"n": n, "분류_채점": "부분점수(Jaccard)", "분류_완전일치": round(cls_exact / n, 3), "다중라벨": multi,
            "전체": overall, "정보_완성도": comp, "분류_정확도": round(cls_ok / n, 3), "유형별": per_type, "헷갈림_정답→예측": dict(confusion.most_common()),
            "추출_칸별_일치율": fields, "추출_대상": len(ex_rows), "우선순위": pri,
            "호출수": len(calls), "호출_오류": sum(1 for c in calls if c["error"]),
            "건당_평균_시간초": round(sum(sum(c["latency"] for c in r["pred"]["calls"]) for r in rows) / n, 1),
            "추정비용_usd": round(sum(c["cost"] for c in calls), 3)}


# ------------------------------------------------------------------ 정답
GOLD_KIND = "Haiku 초안 + 사용자 결정(gold_overrides.json), 전체 검수 전 임시"


def load_gold() -> list[dict]:
    """drafts.json(Haiku 초안) 위에 gold_overrides.json(사용자 결정)을 덮어쓴다. drafts.json은 고치지 않는다."""
    drafts = json.load(open(HERE / "eval_design" / "drafts.json", encoding="utf-8"))
    ov = {d["number"]: d for d in json.load(open(HERE / "eval_design" / "gold_overrides.json", encoding="utf-8"))["decisions"]}
    for d in drafts:
        if d["number"] in ov:  # "types": [..] 이면 다중 라벨 정답 (DESIGN §17)
            o = ov[d["number"]]
            d["draft_type"] = o["types"] if len(o.get("types") or []) > 1 else (o.get("types") or [o["type"]])[0]
    return drafts


AUTO = json.load(open(HERE / "eval_design" / "auto_gold.json", encoding="utf-8"))


def gold_of(g: dict) -> dict:
    return {"type": g["draft_type"], "extraction": g.get("extraction"), "priority": g.get("priority"),
            "completeness": AUTO.get(str(g["number"]), {}).get("completeness")}


def rescore(run_file: str, note: str):
    """저장된 실행 결과를 지금 정답으로 다시 채점한다 (모델 호출 없음). 결과는 <원래이름>_rescored.json."""
    src = HERE / run_file
    r = json.load(open(src, encoding="utf-8"))
    gold = {d["number"]: d for d in load_gold()}
    for row in r["rows"]:
        row["gold"] = gold_of(gold[row["number"]])
    s = score(r["rows"])
    s["전체_소요초"] = r["score"].get("전체_소요초")
    s["정답_종류"] = GOLD_KIND
    r["score"] = s
    out = src.with_name(src.stem + "_rescored.json")
    json.dump(r, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(s, ensure_ascii=False, indent=1))
    experiment_log.append(r["version"], r["mode"], r["split"], note, r["prompts"], s, str(out.relative_to(HERE)))
    print("saved", out, "/ logged", experiment_log.MD)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rescore", help="저장된 runs/*.json을 지금 정답으로 다시 채점 (호출 없음)")
    ap.add_argument("--mode", choices=list(MODES))
    ap.add_argument("--version", default="v1")
    ap.add_argument("--split", default="dev", choices=["dev", "test"])
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--note", default="", help="이번에 무엇을 왜 바꿨나 (실험기록.md에 남음)")
    ap.add_argument("--tag", default="", help="같은 버전을 다시 돌릴 때 결과 파일 이름에 붙임 (예: r2) — 앞 결과를 덮어쓰지 않게")
    a = ap.parse_args()
    if a.rescore:
        return rescore(a.rescore, a.note)
    if not a.mode:
        ap.error("--mode가 필요합니다")
    mode = MODES[a.mode]
    P = {t: load_prompt(a.version, t) for t in ("분류", "추출", "우선순위")}
    P["_extra"] = load_cls_extra(a.version)
    if (HERE / "prompts" / f"{a.version}_다중라벨").exists():
        P["_multi"] = "유형 1~2개 (다중 라벨)"
    if (HERE / "prompts" / f"{a.version}_완성도.md").exists():
        P["완성도"] = load_prompt(a.version, "완성도")
        f = HERE / "prompts" / f"{a.version}_완성도_칸.json"
        if f.exists():
            P["_comp_extra"] = json.loads(f.read_text(encoding="utf-8"))
    if (HERE / "prompts" / f"{a.version}_분류_1.md").exists():
        P["_steps"] = [load_prompt(a.version, "분류_1"), load_prompt(a.version, "분류_2")]

    iss = {i["number"]: i for i in json.load(open(RAW / "yona_issues.json", encoding="utf-8"))}
    gold = [d for d in load_gold() if d["split"] == a.split]
    if a.limit:
        gold = gold[:a.limit]

    t0 = time.time()
    with ThreadPoolExecutor(4) as ex:
        preds = list(ex.map(lambda g: run_item(iss[g["number"]], mode, P), gold))
    rows = [{"number": g["number"], "gold": gold_of(g), "pred": p} for g, p in zip(gold, preds)]
    s = score(rows)
    s["전체_소요초"] = round(time.time() - t0)
    s["정답_종류"] = GOLD_KIND
    out = HERE / "runs" / f"{a.version}_{a.mode}_{a.split}{'_limit' + str(a.limit) if a.limit else ''}{'_' + a.tag if a.tag else ''}.json"
    out.parent.mkdir(exist_ok=True)
    P = {k: v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, indent=1) for k, v in P.items() if v}
    json.dump({"version": a.version, "mode": a.mode, "split": a.split, "prompts": P, "score": s, "rows": rows},
              open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(s, ensure_ascii=False, indent=1))
    print("saved", out)
    if not a.limit:  # 시험 실행(--limit)은 기록하지 않는다
        experiment_log.append(a.version, a.mode, a.split, a.note, P, s, str(out.relative_to(HERE)))
        print("logged", experiment_log.MD)


if __name__ == "__main__":
    main()
