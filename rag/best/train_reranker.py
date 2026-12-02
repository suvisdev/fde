"""리랭커를 이 약관에 맞게 학습 (train_q.jsonl → models/ft).

질문마다: 정답 = 근거를 70% 이상 품은 청크(특약 지정 질문은 그 특약만), 오답 = 실제 검색 단계(하이브리드+특약 필터 상위 20)에 올라온 청크 중
근거를 40% 미만 품은 것. 정답 1 + 오답 NEG개를 한 묶음으로 "정답을 1위로" 고르게 학습한다 (listwise cross-entropy).
리랭커가 읽는 글은 실제 쓸 때와 같은 [구간 > 조항 제목] 본문.
실행: venv\\Scripts\\python.exe -X utf8 rag\\best\\train_reranker.py [epochs] [--freeze-emb] [--fresh] [--save-every=300]

중간 저장: SAVE_EVERY 묶음마다 models/ckpt.pt(모델·옵티마이저·진행 위치)와 models/ft_part(그 시점 모델, 바로 쓸 수 있음)를 쓴다.
다시 실행하면 ckpt.pt에서 이어서 한다. --fresh면 무시하고 처음부터. 다 끝나면 models/ft에 저장하고 ckpt.pt는 지운다.
--freeze-emb: 단어 임베딩(전체 파라미터의 약 절반)은 학습하지 않는다 → GPU 메모리를 덜 쓴다.
"""
import json
import random
import sys
import time
from pathlib import Path

import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import best as B  # noqa: E402
from chunk_compare import coverage  # noqa: E402

BASE, NEG, LR, ACC, MAXLEN = "dragonkue/bge-reranker-v2-m3-ko", 5, 8e-6, 4, 512
ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
EPOCHS = int(ARGS[0]) if ARGS else 2
FREEZE_EMB, FRESH = "--freeze-emb" in sys.argv, "--fresh" in sys.argv
SAVE_EVERY = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--save-every=")), 300)   # 묶음 수 (ACC의 배수)
STOP_AT = next((int(a.split("=")[1]) for a in sys.argv if a.startswith("--stop-at=")), 0)   # 맛보기: 이 묶음 수에서 저장하고 멈춘다
CKPT, PART = HERE / "models" / "ckpt.pt", HERE / "models" / "ft_part"
DATA = HERE / "train_groups.json"


def make_groups():
    if DATA.exists():
        return json.loads(DATA.read_text(encoding="utf-8"))
    r = B.Best({})
    rr = r.rerankers[0]
    qs = [json.loads(l) for l in (HERE / "train_q.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    qs = [q for q in qs if not q.get("skip")]
    groups = []
    for n, q in enumerate(qs):
        cand = [i for i, _ in r.rider_filter(q["question"], r.index.hybrid(q["question"]))[:30]]
        cov = {i: coverage(q["evidence"], r.chunks[i]["search_text"]) for i in set(cand) | {q["chunk"]}}
        ok = lambda i: not q["rider"] or r.chunks[i]["section"] == q["rider"]
        pos = [i for i in cov if cov[i] >= 0.7 and ok(i)]
        neg = [i for i in cand if cov[i] < 0.4 or not ok(i)]
        if pos and len(neg) >= NEG:
            groups.append({"q": q["question"], "chunk": q["chunk"], "pos": [rr.view(r.chunks[i]) for i in pos],
                           "neg": [rr.view(r.chunks[i]) for i in neg[:20]]})
        if n % 500 == 0:
            print("묶음 만들기", n, len(groups), flush=True)
    DATA.write_text(json.dumps(groups, ensure_ascii=False), encoding="utf-8")
    del r
    torch.cuda.empty_cache()
    return groups


def main():
    from transformers import AutoModelForSequenceClassification, AutoTokenizer
    groups = make_groups()
    rng = random.Random(7)
    val_chunks = set(rng.sample(sorted({g["chunk"] for g in groups}), 40))
    train = [g for g in groups if g["chunk"] not in val_chunks]
    val = [g for g in groups if g["chunk"] in val_chunks]
    print(f"묶음 {len(groups)} (학습 {len(train)}, 확인 {len(val)})", flush=True)
    tok = AutoTokenizer.from_pretrained(BASE)
    model = AutoModelForSequenceClassification.from_pretrained(BASE).cuda()
    if FREEZE_EMB:
        for p in model.get_input_embeddings().parameters():
            p.requires_grad = False
    params = [p for p in model.parameters() if p.requires_grad]
    print(f"학습하는 파라미터 {sum(p.numel() for p in params) / 1e6:.0f}M / 전체 {sum(p.numel() for p in model.parameters()) / 1e6:.0f}M", flush=True)
    opt = torch.optim.AdamW(params, lr=LR, weight_decay=0.01)
    total = EPOCHS * len(train) // ACC
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1.0, (s + 1) / (0.1 * total)) * max(0.0, 1 - s / total))
    scaler = torch.amp.GradScaler("cuda")

    def logits(q, texts):
        enc = tok([q] * len(texts), texts, truncation="only_second", max_length=MAXLEN, padding=True, return_tensors="pt").to("cuda")
        with torch.autocast("cuda", dtype=torch.float16):
            return model(**enc).logits.view(-1).float()

    def validate():
        model.eval()
        hit = 0
        with torch.no_grad():
            for g in val:
                lg = logits(g["q"], [g["pos"][0]] + g["neg"][:15])
                hit += int(lg.argmax().item() == 0)
        model.train()
        return hit / max(1, len(val))

    def save_ckpt(ep, n, order, run, elapsed):
        tmp = CKPT.with_suffix(".tmp")
        torch.save({"model": model.state_dict(), "opt": opt.state_dict(), "sched": sched.state_dict(), "scaler": scaler.state_dict(),
                    "ep": ep, "n": n, "step": step, "order": order, "run": run, "rng": rng.getstate(), "elapsed": elapsed,
                    "cfg": [BASE, NEG, LR, ACC, MAXLEN, EPOCHS, FREEZE_EMB, len(train)]}, tmp)
        tmp.replace(CKPT)                              # 쓰다가 죽어도 이전 저장본은 남는다
        model.save_pretrained(PART); tok.save_pretrained(PART)
        (PART / "progress.json").write_text(json.dumps({"ep": ep + 1, "n": n, "of": len(train), "step": step}), encoding="utf-8")

    step, ep0, n0, order, run, done = 0, 0, 0, None, 0.0, 0.0
    if CKPT.exists() and not FRESH:
        ck = torch.load(CKPT, map_location="cuda", weights_only=False)
        cfg = [BASE, NEG, LR, ACC, MAXLEN, EPOCHS, FREEZE_EMB, len(train)]
        if ck["cfg"] != cfg:
            sys.exit(f"ckpt.pt의 설정 {ck['cfg']}이 지금 설정 {cfg}과 다르다. 같은 인자로 실행하거나 --fresh로 처음부터.")
        model.load_state_dict(ck["model"]); opt.load_state_dict(ck["opt"]); sched.load_state_dict(ck["sched"]); scaler.load_state_dict(ck["scaler"])
        step, ep0, n0, order, run, done = ck["step"], ck["ep"], ck["n"], ck["order"], ck["run"], ck["elapsed"]
        rng.setstate(ck["rng"])
        del ck
        torch.cuda.empty_cache()
        print(f"이어서: ep{ep0 + 1} {n0}/{len(train)} (지금까지 {done:.0f}s)", flush=True)
    else:
        print("학습 전 확인 묶음 1위 적중", round(validate(), 3), flush=True)
    t0 = time.time() - done
    model.train()
    for ep in range(ep0, EPOCHS):
        if order is None:
            order = list(range(len(train)))
            rng.shuffle(order)
        for n in range(n0 + 1, len(train) + 1):
            g = train[order[n - 1]]
            texts = [rng.choice(g["pos"])] + rng.sample(g["neg"], NEG)
            loss = torch.nn.functional.cross_entropy(logits(g["q"], texts).unsqueeze(0), torch.zeros(1, dtype=torch.long, device="cuda"))
            scaler.scale(loss / ACC).backward()
            run += loss.item()
            if n % ACC == 0:
                scaler.unscale_(opt)
                torch.nn.utils.clip_grad_norm_(params, 1.0)
                scaler.step(opt); scaler.update(); opt.zero_grad(set_to_none=True); sched.step(); step += 1
            if n % 100 == 0:
                print(f"ep{ep + 1} {n}/{len(train)} loss {run / 100:.4f} {time.time() - t0:.0f}s", flush=True)
                run = 0.0
            if n % SAVE_EVERY == 0 and n < len(train):
                save_ckpt(ep, n, order, run, time.time() - t0)
                print(f"  중간 저장 ep{ep + 1} {n}", flush=True)
                if STOP_AT and ep == 0 and n >= STOP_AT:
                    print(f"맛보기 끝: 확인 묶음 1위 적중 {validate():.3f} ({time.time() - t0:.0f}s) → {PART}", flush=True)
                    return
        print(f"ep{ep + 1} 끝. 확인 묶음 1위 적중 {validate():.3f} ({time.time() - t0:.0f}s)", flush=True)
        n0, order, run = 0, None, 0.0
        if ep + 1 < EPOCHS:
            opt.zero_grad(set_to_none=True)             # 에폭 끝에 남은 기울기는 버린다 (이어서 할 때와 같게)
            rng.shuffle(order := list(range(len(train))))
            save_ckpt(ep + 1, 0, order, 0.0, time.time() - t0)
    out = HERE / "models" / "ft"
    model.save_pretrained(out); tok.save_pretrained(out)
    CKPT.unlink(missing_ok=True)
    print("저장", out)


if __name__ == "__main__":
    main()
