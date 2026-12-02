"""게임 신고 검토 데모: 샘플 신고 중 하나를 무작위로 골라 분류 → 추출 → 조회+스코어링을 실행하고 결과를 문장으로 출력한다.

서비스(main.py)와 같은 파이프라인(tasks.run_pipeline, 최종 구성)을 그대로 쓴다. 신고 1건에 Haiku API를 3~5번 호출한다.

실행 (game_ops\\backend 폴더에서):
    ..\\..\\venv\\Scripts\\python.exe demo.py          # 무작위 1건
    ..\\..\\venv\\Scripts\\python.exe demo.py 3        # 무작위 3건
"""
import random
import sys

import tasks

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8")
    except Exception:
        pass

# data/db.json의 가상 매치·거래·플레이어에 맞춘 신고 샘플
SAMPLES = [
    "MT-58213 판에서 불꽃난다가 벽 너머로 계속 헤드샷 맞춰요. 21시쯤이었고 리플레이 있어요",
    "MT-58213 판에서 Raven이 핵 쓰는 것 같아요. 에임이 말이 안 됨",
    "MT-58213 판에서 상대팀 한 명이 핵 쓰는 것 같은데 닉은 기억 안 나요",
    "MT-60457 판에서 xXSniperXx가 계속 패드립하고 욕했어요. 저녁 7시 반쯤이고 채팅 스샷 있습니다",
    "xXSniperXx 신고요",
    "MT-61002 판에서 버그헌터가 맵 밖으로 나가서 벽 뚫고 쏴요. 버그 악용 같아요",
    "MT-62790에서 초보탈출이 계속 같은 팀인 저를 쐈어요. 팀킬만 5번 넘게 함",
    "MT-61550 판에서 달빛기사가 욕했어요",
    "TR-7781 거래에서 감자도둑한테 5만 골드 보냈는데 스킨을 안 줘요. 사기당한 것 같습니다",
    "감자도둑이랑 거래했는데 돈만 받고 아이템을 안 줬어요. 거래번호는 TR-7815입니다",
    "MT-62018 판에서 Raven이 게임 내내 아무것도 안 하고 서 있었어요",
    "제 신고는 어떻게 처리됐나요? 지난주에 넣었는데 답이 없네요",
]


def show(text: str) -> None:
    print("=" * 70)
    print(f"신고: {text}")
    print("-" * 70)
    try:
        r = tasks.run_pipeline(text)
    except Exception as e:  # 거절·API 오류도 데모에서는 그대로 보여 준다
        print(f"처리 실패: {type(e).__name__}: {e}")
        return
    c = r["classification"]
    e = r["extraction"]
    s = r["scoring"]
    labels = ", ".join(c.get("labels") or []) or "판단불가"
    print(f"[분류] {c.get('primary') or '판단불가'}  (해당 유형: {labels})")
    evidence = ", ".join(e.get("evidence") or []) or "없음"
    print(f"[추출] 매치·거래 {e.get('game_id') or '없음'} / 대상 {e.get('target') or '없음'} / 시점 {e.get('occurred_at') or '없음'} / 증거 {evidence}")
    print(f"       내용: {e.get('content') or '-'}")
    print(f"[조회] {s.get('fact_check')}: {s.get('fact_summary') or '-'}")
    print(f"       반복 위반: {'예' if s.get('repeat_offender') else '아니오'}   증거 수준: {s.get('evidence_level')} (합계 {s.get('evidence_sum')}/8)")
    print(f"[우선순위] {s.get('priority')}  -  {s.get('priority_reason') or ''}")
    missing = s.get("missing_info") or []
    if missing:
        print("[보충 요청]")
        for m in missing:
            print(f"   - {m}")
    meta = r["meta"]
    print(f"[처리] {meta['latency_total']}초, 토큰 입력 {meta['usage_total']['input']} / 캐시 읽기 {meta['usage_total']['cache_read']} / 출력 {meta['usage_total']['output']}")


def main() -> None:
    n = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 1
    for text in random.sample(SAMPLES, min(n, len(SAMPLES))):
        show(text)


if __name__ == "__main__":
    main()
