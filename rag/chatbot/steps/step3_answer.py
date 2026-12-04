"""챗봇 3단계: 찾은 근거 5장만 보고 답을 쓴다 (고정 순서: 검색 → 1위 판정 → 답변).

답변 쓰기의 역할: 근거에 적힌 내용만으로 결론부터 답하고, 어느 근거를 썼는지 번호를 남긴다. 근거에 없으면 '찾지 못했다'고 한다.
속도: 리랭커를 절반 정밀도(fp16)로 GPU에 올려 둔다 (fp32 둘은 8GB에 안 들어가 질문당 70초 넘게 걸렸음). 단계마다 걸린 시간을 찍는다.
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\steps\\step3_answer.py "질문1" "질문2" ...
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "rag" / "mine"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pipeline as P  # noqa: E402
import step2_judge as S2  # noqa: E402
from claude_headless import call  # noqa: E402

SYSTEM = """치아보험 약관 상담 챗봇이다. 고객 질문과 약관에서 찾은 근거 문단(번호 1~5)이 주어진다. 근거에 적힌 내용만으로 답한다.

- 첫 문장에 결론을 말한다 (된다/안 된다, 얼마, 언제까지).
- 그다음에 고객이 알아야 할 조건·기한·예외를 근거에 적힌 대로 짧게 덧붙인다. 숫자와 기간은 근거의 것을 그대로 쓴다.
- 근거에 없는 내용, 일반 상식, 짐작은 쓰지 않는다. 근거가 질문의 일부에만 답하면 답할 수 있는 부분만 답하고 나머지는 약관에서 찾지 못했다고 말한다.
- 근거 어디에도 답이 없으면 found를 false로 하고, answer에는 약관에서 찾지 못했다는 말과 무엇을 알려 주면 다시 찾을 수 있는지(예: 어느 특약인지)를 한두 문장으로 쓴다.
- 쉬운 말로 2~5문장. 약관 용어를 쓸 때는 괄호로 풀이를 붙인다. 조항 번호는 문장 끝에 (제20조)처럼 적는다.
- used에는 답에 실제로 쓴 근거 번호만 적는다. found가 false면 빈 목록."""
SCHEMA = {"type": "object",
          "properties": {"found": {"type": "boolean"}, "answer": {"type": "string"},
                         "used": {"type": "array", "items": {"type": "integer"}}},
          "required": ["found", "answer", "used"], "additionalProperties": False}


class FastReranker(P.Reranker):
    """챗봇용 리랭커: fp16으로 미리 올려 두고, 점수를 파일 캐시에 쓰지 않는다 (대회 측정용 fp32 캐시를 건드리지 않으려고)."""
    def __init__(self, name, title_ctx):
        import torch
        from sentence_transformers import CrossEncoder
        self.name, self.title_ctx = name, title_ctx
        self.model = CrossEncoder(name, device=P.device(), max_length=512, model_kwargs={"torch_dtype": torch.float16})
        self.memo = {}

    def scores(self, q, cands):
        key = (q, tuple(c["id"] for c in cands))
        if key not in self.memo:   # 한 질문 안에서 두 번 불리므로(순위 매기기, 1위 비교) 기억해 둔다
            self.memo = {key: [float(s) for s in self.model.predict([(q, self.view(c)) for c in cands], batch_size=20)]}
        return self.memo[key]


def load():
    """서버를 켤 때 한 번: 색인 + 리랭커 2개(fp16). 질문 벡터 모델은 CPU (GPU를 다른 프로젝트와 나눠 씀)."""
    r = P.Retriever.__new__(P.Retriever)
    p = P.PRESETS["pick"]
    r.chunks = P.build_chunks()
    r.index = P.Index(r.chunks)
    r.index.emb.to("cpu")
    r.rerankers = [FastReranker(n, p["title_ctx"]) for n in p["rerankers"]]
    r.grams = {}
    return r


def answer(r, q, log=print):
    """질문 하나 → {found, answer, used, evidence(청크 5개), times}."""
    t0 = time.time()
    ev = S2.search(r, q, log=log)
    t1 = time.time()
    cards = "\n\n".join(f"[근거 {n}] [{c['section']} > {c['title']}]\n{c['text']}" for n, c in enumerate(ev, 1))
    res = call(SYSTEM, f"질문: {q}\n\n{cards}", schema=SCHEMA)
    out = res.structured or {"found": False, "answer": "답변을 만들지 못했습니다.", "used": []}
    out["used"] = [n for n in out["used"] if 1 <= n <= len(ev)]   # 없는 번호는 버린다
    return {**out, "evidence": ev, "times": {"검색+판정": t1 - t0, "답변": time.time() - t1}, "cost": res.cost_usd, "usage": res.usage}


if __name__ == "__main__":
    qs = sys.argv[1:] or ["보철 특약이 보험료를 못 내서 해지됐는데 다시 살릴 수 있나요?"]
    t = time.time()
    r = load()
    print(f"준비 {time.time() - t:.0f}초 (서버를 켤 때 한 번)")
    for q in qs:
        print(f"\n{'=' * 70}\n질문: {q}")
        o = answer(r, q)
        print(f"\n답변 ({'근거 있음' if o['found'] else '찾지 못함'}): {o['answer']}")
        for n in o["used"]:
            c = o["evidence"][n - 1]
            print(f"  쓴 근거 {n}: [{c['section']}] {c['title']} (p.{c['page']})")
        tm = o["times"]
        print(f"시간: 검색+판정 {tm['검색+판정']:.1f}초 · 답변 {tm['답변']:.1f}초 · 합 {sum(tm.values()):.1f}초 | 비용 ${o['cost']:.4f} (입력 {o['usage']['input']} · 출력 {o['usage']['output']} 토큰)")
