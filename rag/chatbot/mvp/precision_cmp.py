"""리랭커 정밀도 비교: fp32 · fp16 · fp8 (12-03, 사용자 요청).

같은 후보(dev+holdout 250문항, 하이브리드+특약 필터 상위 20장)를 리랭커 둘 × 세 정밀도로 채점하고,
r68 방식(더 확신하는 리랭커 → 중복 제거 → 5장)으로 순위를 만들어 비교한다. Haiku 1위 판정은 넣지 않는다 (리랭커만의 차이를 보려고).
- fp32: 기본 / fp16: torch_dtype=float16 (챗봇이 쓰는 것) / fp8: bf16으로 올린 뒤 torchao Float8 동적 양자화 (가중치·입력 fp8, RTX 4060 sm_89)
- 한 번에 모델 하나만 GPU에 올린다 (다른 프로젝트와 8GB를 나눠 씀).
실행: venv\\Scripts\\python.exe -X utf8 rag\\chatbot\\mvp\\precision_cmp.py   → mvp/runs/precision.json
"""
import gc
import json
import math
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "mine"))
import pipeline as P  # noqa: E402
import torch  # noqa: E402

MODES = ["fp32", "fp16", "fp8"]
NAMES = P.PRESETS["pick"]["rerankers"]
SHORT = {NAMES[0]: "한국어", NAMES[1]: "bge"}


def load(name, mode):
    from sentence_transformers import CrossEncoder
    if mode == "fp32":
        return CrossEncoder(name, device="cuda", max_length=512)
    if mode == "fp16":
        return CrossEncoder(name, device="cuda", max_length=512, model_kwargs={"torch_dtype": torch.float16})
    from torchao.quantization import Float8DynamicActivationFloat8WeightConfig, quantize_
    ce = CrossEncoder(name, device="cuda", max_length=512, model_kwargs={"torch_dtype": torch.bfloat16})
    ok = lambda m, fqn: isinstance(m, torch.nn.Linear) and m.in_features % 16 == 0 and m.out_features % 16 == 0   # 출력 1칸짜리 분류 층은 제외
    quantize_(ce.model, Float8DynamicActivationFloat8WeightConfig(), filter_fn=ok)
    return ce


def main():
    r = P.Retriever.__new__(P.Retriever)
    r.chunks = P.build_chunks()
    r.index = P.Index(r.chunks)
    r.index.emb.to("cpu")
    r.rerankers, r.grams = [], {}
    view = P.Reranker(NAMES[0], True).view
    items = [it for it in json.loads(P.EVAL.read_text(encoding="utf-8")) if it["split"] in ("dev", "holdout")]
    cands = [[i for i, _ in r.rider_filter(it["question"], r.index.hybrid(it["question"]))[:P.RR_N]] for it in items]
    print(f"문항 {len(items)} · 후보 {sum(map(len, cands))}쌍")

    scores, perf = {}, {}
    for mode in MODES:
        for name in NAMES:
            torch.cuda.empty_cache()
            torch.cuda.reset_peak_memory_stats()
            ce = load(name, mode)
            mem_model = torch.cuda.memory_allocated() / 2**30
            ts, out = [], []
            for n, (it, idx) in enumerate(zip(items, cands)):
                pairs = [(it["question"], view(r.chunks[i])) for i in idx]
                torch.cuda.synchronize()
                t = time.perf_counter()
                out.append([float(s) for s in ce.predict(pairs, batch_size=20, show_progress_bar=False)])
                torch.cuda.synchronize()
                if n >= 5:                     # 앞 5문항은 예열로 빼고 잰다
                    ts.append(time.perf_counter() - t)
            scores[(mode, name)] = out
            perf[(mode, name)] = {"sec_per_q": sum(ts) / len(ts), "gpu_model_gb": mem_model, "gpu_peak_gb": torch.cuda.max_memory_allocated() / 2**30}
            print(f"{mode} {SHORT[name]}: 질문당 {perf[(mode, name)]['sec_per_q'] * 1000:.0f}ms · 모델 {mem_model:.2f}GB · 최대 {perf[(mode, name)]['gpu_peak_gb']:.2f}GB")
            del ce
            gc.collect()

    rows = {m: [] for m in MODES}
    for m in MODES:
        for k, (it, idx) in enumerate(zip(items, cands)):
            raws = [scores[(m, nm)][k] for nm in NAMES]
            best = max(raws, key=lambda raw: 1 / (1 + math.exp(-max(raw))))          # r68: 더 확신하는 리랭커
            top = r.dedup(sorted(zip(idx, best), key=lambda t: -t[1]), 5)
            cs = [r.chunks[i] for i, _ in top]
            rank = next((n + 1 for n, c in enumerate(cs) if P.is_hit(it, c)), None)
            rows[m].append({"id": it["id"], "split": it["split"], "question": it["question"], "rank": rank, "top5": [i for i, _ in top],
                            "tops": [idx[max(range(len(idx)), key=lambda n: raw[n])] for raw in raws]})

    summ = {}
    for m in MODES:
        for sp in ("dev", "holdout"):
            rk = [x["rank"] for x in rows[m] if x["split"] == sp]
            summ[f"{m}/{sp}"] = {"mrr": sum(1 / x for x in rk if x) / len(rk), "h1": sum(x == 1 for x in rk) / len(rk), "h5": sum(bool(x) for x in rk) / len(rk), "n": len(rk)}
    diff = {}
    for m in ("fp16", "fp8"):
        a, b = rows["fp32"], rows[m]
        diff[m] = {"top1_changed": [x["id"] for x, y in zip(a, b) if x["top5"][0] != y["top5"][0]],
                   "top5_changed": [x["id"] for x, y in zip(a, b) if x["top5"] != y["top5"]],
                   "reranker_top_changed": sum(xa != ya for x, y in zip(a, b) for xa, ya in zip(x["tops"], y["tops"])),
                   "rank_better": [x["id"] for x, y in zip(a, b) if (y["rank"] or 9) < (x["rank"] or 9)],
                   "rank_worse": [x["id"] for x, y in zip(a, b) if (y["rank"] or 9) > (x["rank"] or 9)]}
    res = {"summary": summ, "perf": {f"{m}/{SHORT[n]}": v for (m, n), v in perf.items()}, "diff": diff,
           "rows": rows, "titles": {i: f"[{c['section']}] {c['title']}" for i, c in enumerate(r.chunks)}, "time": time.strftime("%Y-%m-%d %H:%M")}
    (HERE / "runs").mkdir(exist_ok=True)
    (HERE / "runs" / "precision.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({"summary": summ, "diff": {m: {k: (len(v) if isinstance(v, list) else v) for k, v in d.items()} for m, d in diff.items()}}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
