"""관련 번호 칸 영향 실험용 문항 만들기 (2026-11-25).

웹 접수 화면에서 '관련 번호' 칸을 뺐는데, dev 100건 중 33건은 폼에 번호가 채워져 있다.
같은 33건을 두 벌로 만든다.
- lostark_dev33_withid.jsonl : 원래 그대로 (폼에 번호 있음)
- lostark_dev33_noid.jsonl   : 폼 번호를 비움. 번호가 글에도 없으므로 정답 related_id는 null.
  사실 확인·우선순위 정답은 바꾸지 않는다 (DB 기록은 그대로라 닉네임·날짜로 찾을 수 있다는 가정).
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
# 틀린 번호 함정(wrong_id)은 번호 칸이 없으면 사라진다. 닉네임·날짜로 찾은 진짜 기록 기준 정답 (사용자 결정 2026-11-25)
NOID_GOLD = {
    "la-013": {"fact_check": "contradicted", "priority": "낮음"},  # 진짜 레이드 채팅에 욕설 없음
    "la-250": {"fact_check": "supported", "priority": "보통"},     # 진짜 레이드 채팅에 욕설 있음
}
items = [json.loads(l) for l in open(HERE / "lostark_eval.jsonl", encoding="utf-8")]
picked = [i for i in items if i["split"] == "dev" and i["form"].get("related_id")]
assert all(i["form"]["related_id"] not in i["form"]["detail"] for i in picked), "글에도 번호가 있는 문항이 섞임"

with open(HERE / "lostark_dev33_withid.jsonl", "w", encoding="utf-8") as f:
    for i in picked:
        f.write(json.dumps(i, ensure_ascii=False) + "\n")
with open(HERE / "lostark_dev33_noid.jsonl", "w", encoding="utf-8") as f:
    for i in picked:
        j = json.loads(json.dumps(i))
        j["form"]["related_id"] = ""
        j["gold"]["related_id"] = None
        j["gold"].update(NOID_GOLD.get(j["id"], {}))
        f.write(json.dumps(j, ensure_ascii=False) + "\n")
print(len(picked), "건 작성")
