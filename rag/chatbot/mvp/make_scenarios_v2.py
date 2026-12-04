"""42턴 시험지 고치기 (2026-12-03): backend/data/scenarios.json → backend/data/scenarios_v2.json

원본은 그대로 둔다 (이전 챗봇 v4·MVP m1 점수는 원본 기준). 고친 이유는 턴마다 why에 적는다.
고친 내용은 약관 원문(rag/contest/pages.json)과 대조했다. 근거(evidence)가 원문에 글자 그대로 있는지는 아래에서 확인한다.
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\mvp\\make_scenarios_v2.py
"""
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "backend" / "data"
PAGES = HERE.parents[1] / "contest" / "pages.json"

CROWN_Q = "고객이 넘어져서 앞니가 부러졌대요. 크라운 하면 나오나요?"   # 원본에서 m01·m04·m07·m12 첫 턴이 모두 이 질문 (모범답안은 네 가지)

# (시나리오, 턴) → 바꿀 필드 + why. 안 적은 필드는 원본 그대로.
PATCH = {
    ("m01", 1): {
        "question": "고객이 크라운이 정확히 어떤 치료냐고 물어요. 약관에는 어떻게 나와 있나요?",
        "why": "같은 질문이 네 시나리오에 있고 이 턴의 모범답안은 '크라운치료의 정의'였음 → 질문을 정의를 묻는 말로 바꿈 (모범답안·근거 그대로)"},
    ("m01", 2): {
        "question": "그럼 충전치료는요?",
        "why": "앞 턴이 정의 질문으로 바뀌어 말투만 맞춤 (모범답안·근거 그대로)"},
    ("m04", 1): {
        "answer": "치아관련 질병이나 재해가 직접 원인인 크라운치료는 크라운치료보험금 지급 대상입니다. 넘어져서 다친 것은 재해이므로 가입 1년 미만이어도 삭감 없이 지급됩니다. 다만 최초계약 계약일부터 2년 미만이면 유치·영구치 각각 연간 3개까지만 보장됩니다.",
        "why": "이 질문은 이 시나리오에만 남김. 모범답안에 재해면 삭감 없음(제4조 ⑱)을 더해, 챗봇이 그 조건을 말했을 때 맞게 채점되게 함"},
    ("m04", 2): {
        "answer": "최초계약 계약일부터 1년 미만에 크라운치료 지급사유가 생기면 원칙적으로 보험금 지급기준표에 따라 삭감해 지급합니다. 다만 보험기간 중 발생한 재해가 직접 원인이면(넘어져서 부러진 경우) 삭감 없이 지급합니다. 또 2년 미만이므로 유치·영구치 각각 연간 3개 한도가 적용됩니다.",
        "evidence": "기간 중 발생한 재해를 직접적인 원인으로 치료를 받은 경우 또는 갱신 계약에서 치료를 받은 경우에는 삭감없이 크라운치료보험금을 지급하 며, 보험금 감액지급과 관련한 사항은 크라운치료 완료일을 기준으로 계산합니다.",
        "why": "'1년 안 됐으면'의 직접 답은 1년 미만 삭감 규정(제4조 ⑱)인데 원래 모범답안은 2년 미만 한도만 적었음 → 둘 다 넣고 근거를 ⑱로 바꿈"},
    ("m04", 3): {
        "question": "같은 치아에 크라운이랑 충전을 한꺼번에 했으면요?",
        "answer": "같은 치아에 동시에 크라운치료와 충전치료 중 두 가지 이상을 포함한 복합치료를 받으면, 해당 치료보험금 중 가장 높은 한 가지만 지급합니다.",
        "why": "원래 질문 '청구는 어떻게 해요?'의 모범답안이 '제공된 약관 부분에는 청구 절차가 없다'였음 (약관에는 제7조가 있음 — 시나리오를 약관 한 쪽만 보고 만들어서). 근거(복합치료 ⑯)에 맞는 질문으로 바꿈"},
    ("m07", 1): {
        "question": "고객이 보철치료보장특약으로 브릿지를 하려고 해요. 이 특약에서 브릿지는 어떤 치료를 말하나요?",
        "answer": "고정성가공의치(브릿지)는 하나 또는 둘 이상의 치아가 결손되었을 때 인접한 영구치를 지대치로 삼고 가공치를 연결해 구강 안에 영구 접착하는 인공 보철물을 말합니다.",
        "evidence": "하나 또는 둘 이상의 치아가 결손이 되어 있을 때 결손이 된 부분에 대해 인접한 영구치를 지 대치로 하고, 가공치를 지대치와 연결하여 구강 내에 영구접착 되는 인공 보철물을 말합니다.",
        "why": "같은 크라운 질문인데 보철 특약 쪽만 보고 '크라운 보장 여부가 직접 안 나와 있다'는 모범답안이었음 (크라운은 주계약·크라운 특약에 있음) → 보철 특약에 맞는 질문으로 바꿈"},
    ("m07", 2): {
        "question": "그럼 유치가 빠진 자리면요?",
        "answer": "보철치료보험금은 영구치 발치를 진단확정 받고 그 영구치를 발치한 부위에 보철치료를 받았을 때 지급합니다. 유치가 빠진 자리는 영구치 발치가 아니므로 지급 대상이 아닙니다.",
        "evidence": "치아관련 질병 또는 재해를 직접적인 원인으로 보철치료보장개시일 이후에 영구치 발치를 진단확정 받고, 특약보험기간 중 해당 영구치를 발치한 부위에 고정성가공의치(브릿 지) 치료」를 받았을 때",
        "why": "원래 '그럼 유치면요?'는 앞 턴(크라운)에 붙으면 크라운 유치 보장을 묻는 말이 되는데 모범답안은 보철 특약 기준 '대상 아님' → 앞 턴을 브릿지로 바꾸고 질문·근거를 지급사유(제3조)에 맞춤"},
    ("m07", 3): {
        "question": "그럼 교정하느라 뽑은 자리면요?",
        "answer": "부정치열을 교정하기 위해 치아를 발치한 경우(치열교정과정)는 이 특약의 '영구치발치'에서 제외되므로, 그 자리에 한 보철치료는 지급 대상이 아닙니다.",
        "evidence": "부정치열을 교정하기 위하여 치아를 발치하는 경우",
        "why": "원래 질문(의치 준비로 미리 뽑은 경우)은 m05 3턴과 같은 내용이라 같은 조항(제2조의5)의 다른 제외 사유로 바꿈"},
    ("m08", 3): {
        "answer": "30일 이내에 승낙 또는 거절의 통지가 없으면 승낙된 것으로 봅니다.",
        "evidence": "그러나 30일 이내에 승낙 또는 거절의 통지가 없 으면 승낙된 것으로 봅니다.",
        "why": "원래 모범답안이 '원문이 끊겨 확인할 수 없다'였음 (만들 때 본 쪽이 거기서 끝남). 다음 쪽 원문대로 바로잡음"},
    ("m12", 1): {
        "question": "크라운치료보장특약은 가입하고 90일이 지나야 보장된다던데, 그 전에 넘어져서 앞니가 부러진 경우에도 크라운 보험금이 나오나요?",
        "answer": "크라운치료보장개시일은 원칙적으로 계약일부터 90일이 지난 날의 다음날입니다. 다만 특약 보험기간 중 발생한 재해가 직접 원인인 크라운치료는 90일을 기다리지 않고 일반 보장개시일(제18조 제5항·제6항)부터 보장하므로, 넘어져서 부러진 경우는 지급 대상입니다.",
        "why": "같은 크라운 질문의 네 번째. 이 턴의 근거는 '재해면 90일 대기 없음'이라 그 점을 묻는 말로 바꿈 (근거 그대로)"},
    ("m12", 2): {
        "answer": "유치도 크라운치료보험금 대상이고 같은 기준이 적용됩니다. 재해가 직접 원인이면 90일 대기 없이 보장됩니다. 다만 최초계약 계약일부터 2년 미만이면 유치는 연간 3개까지만 지급됩니다.",
        "evidence": "최초계약의 계약일부터 2년 미만 연간 “유치 3개, 영구치 3개” 한도, 최초계약의 계약일부터 2년 이후 및 갱신계약의 경우 개수 제한 없음",
        "why": "원래 모범답안이 '보험나이 3세 미만 조건도 함께 본다'였는데 유치 질문과 관계없는 내용 → 유치도 대상임을 보여 주는 지급기준표로 근거를 바꿈"},
}


def norm(s):
    return re.sub(r"[\s<>brBR/|]+", "", s)   # 공백·표 구분·<br> 무시하고 글자가 그대로 있는지 본다


def main():
    scs = json.loads((DATA / "scenarios.json").read_text(encoding="utf-8"))
    whole = norm("".join(json.loads(PAGES.read_text(encoding="utf-8")).values()))
    changed, seen = [], set()
    for sc in scs:
        for k, t in enumerate(sc["turns"], start=1):
            p = PATCH.get((sc["id"], k))
            if p:
                seen.add((sc["id"], k))
                before = {f: t.get(f) for f in ("question", "answer", "evidence")}
                t.update({f: v for f, v in p.items() if f != "why"})
                changed.append({"scenario": sc["id"], "turn": k, "why": p["why"],
                                "fields": [f for f in before if before[f] != t.get(f)], "before": before,
                                "after": {f: t.get(f) for f in before}})
            if t.get("evidence") and norm(t["evidence"]) not in whole:
                raise SystemExit(f"근거가 약관 원문에 없음: {sc['id']}-{k}: {t['evidence'][:60]}")
    assert seen == set(PATCH), set(PATCH) - seen
    qs = [t["question"] for sc in scs for t in sc["turns"]]
    assert qs.count(CROWN_Q) == 1, qs.count(CROWN_Q)
    (DATA / "scenarios_v2.json").write_text(json.dumps(scs, ensure_ascii=False, indent=1), encoding="utf-8")
    (DATA / "scenarios_v2_changes.json").write_text(json.dumps(changed, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"시나리오 {len(scs)}개 · {len(qs)}턴 · 고친 턴 {len(changed)}개 → scenarios_v2.json, scenarios_v2_changes.json")
    for c in changed:
        print(f"  {c['scenario']}-{c['turn']}: {'·'.join(c['fields'])}")


if __name__ == "__main__":
    main()
