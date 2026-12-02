"""2단계 미리보기: 청킹 기법 8가지를 같은 글에 적용해 보고 비교한다.

- 전체 문서 통계: 청크 수, 평균 길이, 150자 미만·500자 초과 비율
- 상한(ceiling): 평가셋 250문항 중 "근거 70% 이상을 품은 청크가 하나라도 있는" 비율.
  검색을 완벽하게 해도 이 비율을 넘을 수 없다 → 청킹만의 실력. (청크는 500자까지만 봄, 특약 지정 질문은 그 특약 청크만)
- 견본 쪽(133·134·270쪽)에서 기법별로 실제 청크가 어떻게 잘리는지
- ⑦ LLM 맥락, ⑧ 명제는 Haiku로 견본 몇 개만 (비용 몇 센트)

실행: venv\\Scripts\\python.exe -X utf8 rag\\mine\\chunk_compare.py  → chunk_compare.json, chunk_compare.html
"""
import html
import json
import re
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent / "contest"))
sys.path.insert(0, str(ROOT))
from corpus import coverage  # 시험지(채점 함수)는 빌려 씀

EVAL = HERE.parent / "contest" / "evalset.json"
CACHE = HERE / "cache"
SAMPLE_PAGES = [133, 134, 270]
SIZE, OVERLAP, MIN_LEN = 500, 100, 150


# ---------------- 입력: 구간별로 쪽을 이어 붙인 글 ----------------
def load_sections(pages_file="pages_clean.json"):
    pages = {int(k): v for k, v in json.loads((HERE / pages_file).read_text(encoding="utf-8")).items()}
    secs = {}
    for p in sorted(pages):
        secs.setdefault(pages[p]["section"], []).append((p, pages[p]["text"]))
    return secs                                     # {구간: [(쪽, 글), ...]}


def join_pages(page_list):
    """쪽을 이어 붙이고, 글자 위치 → 쪽 번호를 찾을 수 있게 시작 위치를 기록."""
    text, starts = "", []
    for p, t in page_list:
        starts.append((len(text), p))
        text += t + "\n\n"
    return text, starts


def page_at(starts, pos):
    pg = starts[0][1]
    for s, p in starts:
        if s <= pos:
            pg = p
    return pg


def strip_marks(t):
    """검색·제출용 글: 구조 표시(## , 표의 |)를 지운다."""
    t = re.sub(r"(?m)^#{1,6}\s*", "", t)
    t = t.replace("|", " ")
    return re.sub(r"[ \t]{2,}", " ", t).strip()


# ---------------- 기법 ----------------
def c_fixed(text, size=SIZE, overlap=0):
    step = size - overlap
    return [(i, text[i:i + size]) for i in range(0, max(len(text) - overlap, 1), step)]


def _recursive_splitter(size=SIZE, overlap=OVERLAP):
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    return RecursiveCharacterTextSplitter(chunk_size=size, chunk_overlap=overlap, add_start_index=True,
                                          separators=["\n\n", "\n", ". ", " ", ""])


def c_recursive(text):
    return [(d.metadata["start_index"], d.page_content) for d in _recursive_splitter().create_documents([text])]


def c_recursive_head(text):
    """③ 재귀인데 자를 곳 1순위를 '## 제목' 앞으로. 짧은 조항끼리는 500자 안에서 합쳐질 수 있다."""
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    sp = RecursiveCharacterTextSplitter(chunk_size=SIZE, chunk_overlap=OVERLAP, add_start_index=True, is_separator_regex=True,
                                        separators=[r"\n(?=## )", r"\n\n", r"\n", r"\. ", " ", ""])
    return [(d.metadata["start_index"], d.page_content) for d in sp.create_documents([text])]


_HEAD = re.compile(r"(?m)^(## .+|\| .+)$")


def c_structure(text):
    """## 제목 줄과 표 시작 줄마다 자른다 → 500자 넘으면 재귀 분할 → 150자 미만은 앞 청크에 합친다."""
    cuts = [0]
    lines = text.split("\n")
    pos, prev_table = 0, False
    for ln in lines:
        is_table = ln.startswith("|")
        if (ln.startswith("## ") or (is_table and not prev_table)) and pos > 0:
            cuts.append(pos)
        prev_table = is_table
        pos += len(ln) + 1
    cuts.append(len(text))
    blocks = [(a, text[a:b]) for a, b in zip(cuts, cuts[1:]) if text[a:b].strip()]
    out = []
    sp = _recursive_splitter()
    for a, b in blocks:
        if len(b) <= SIZE:
            out.append((a, b))
        else:
            out += [(a + d.metadata["start_index"], d.page_content) for d in sp.create_documents([b])]
    merged = []
    for a, b in out:
        if merged and (len(b.strip()) < MIN_LEN or len(merged[-1][1].strip()) < MIN_LEN) and len(merged[-1][1]) + len(b) <= SIZE:
            merged[-1] = (merged[-1][0], merged[-1][1].rstrip() + "\n" + b)
        else:
            merged.append((a, b))
    return merged


_SENT = re.compile(r"(?<=[.다])\s+|\n+")


def split_sentences(text):
    out, pos = [], 0
    for piece in _SENT.split(text):
        i = text.find(piece, pos)
        if piece.strip():
            out.append((i, piece))
        pos = i + len(piece) if i >= 0 else pos
    return out


_model = None


def embed(texts):
    global _model
    CACHE.mkdir(exist_ok=True)
    cpath = CACHE / "sent_emb.json"
    cache = json.loads(cpath.read_text(encoding="utf-8")) if cpath.exists() else {}
    todo = [t for t in dict.fromkeys(texts) if t not in cache]
    if todo:
        if _model is None:
            from sentence_transformers import SentenceTransformer
            _model = SentenceTransformer("BAAI/bge-m3")
        print(f"  임베딩 {len(todo)}문장 계산 중...")
        vecs = _model.encode(todo, batch_size=32, normalize_embeddings=True, show_progress_bar=True)
        for t, v in zip(todo, vecs):
            cache[t] = [round(float(x), 5) for x in v]
        cpath.write_text(json.dumps(cache), encoding="utf-8")
    return np.array([cache[t] for t in texts])


def c_semantic(text, pct=20):
    """문장 임베딩 → 이웃 문장 유사도가 하위 pct%인 곳에서 자름 → 500자 넘으면 재귀 분할."""
    sents = split_sentences(text)
    if len(sents) < 2:
        return [(0, text)]
    v = embed([s for _, s in sents])
    sims = (v[:-1] * v[1:]).sum(1)
    thr = np.percentile(sims, pct)
    groups, cur = [], [sents[0]]
    for (s, sim) in zip(sents[1:], sims):
        cur_len = sum(len(x[1]) for x in cur)
        if sim < thr or cur_len + len(s[1]) > SIZE:
            groups.append(cur)
            cur = []
        cur.append(s)
    groups.append(cur)
    return [(g[0][0], text[g[0][0]: g[-1][0] + len(g[-1][1])]) for g in groups]


def c_small_to_big(text):
    """부모 = 구조 기반 청크(제출용), 자식 = 부모 안의 문장(검색용). 상한은 부모와 같다."""
    parents = c_structure(text)
    return [(a, b, [s for _, s in split_sentences(b)]) for a, b in parents]


# ---------------- 전체 실행 ----------------
def build_all(secs):
    """기법별 전체 청크: [{"section", "page", "text"(구조 표시 지운 글)}]."""
    res = {k: [] for k in ["fixed", "overlap", "recursive", "structure", "semantic"]}
    fns = {"fixed": c_fixed, "overlap": lambda t: c_fixed(t, overlap=OVERLAP), "recursive": c_recursive,
           "structure": c_structure, "semantic": c_semantic}
    for name, plist in secs.items():
        text, starts = join_pages(plist)
        for k, fn in fns.items():
            for pos, ch in fn(text):
                t = strip_marks(ch)
                if t:
                    res[k].append({"section": name, "page": page_at(starts, pos), "text": t})
    # ⑦ 이름 붙이기: 구조 기반 + 앞에 [구간 이름]. 제출 문단에도 넣었을 때의 상한을 따로 잰다.
    res["name_in_passage"] = [{**c, "text": f"[{c['section']}] {c['text']}"} for c in res["structure"]]
    return res


def stats(chunks, evalset):
    lens = [len(c["text"]) for c in chunks]
    hit = 0
    for it in evalset:
        cands = [c for c in chunks if not it.get("rider") or c["section"] == it["rider"]]
        if any(coverage(it["evidence"], c["text"][:500]) >= 0.7 for c in cands):
            hit += 1
    return {"n": len(chunks), "avg": round(float(np.mean(lens))), "short": round(sum(l < MIN_LEN for l in lens) / len(lens), 3),
            "long": round(sum(l > SIZE for l in lens) / len(lens), 3), "ceiling": round(hit / len(evalset), 3)}


def llm_samples(struct_chunks):
    """⑦ LLM 맥락 3개, ⑧ 명제 1개 (Haiku). 결과는 cache에 저장해 다시 돌릴 때 호출 안 함."""
    cpath = CACHE / "llm_samples.json"
    if cpath.exists():
        return json.loads(cpath.read_text(encoding="utf-8"))
    from claude_headless import call
    picks = [c for c in struct_chunks if c["page"] in (134, 270)][:3]
    ctx = []
    for c in picks:
        r = call("너는 보험 약관 검색을 돕는다. 주어진 청크가 약관 전체에서 어디에 속하고 무엇에 관한 내용인지 "
                 "검색에 도움이 되도록 한두 문장으로만 쓴다. 다른 말은 쓰지 않는다.",
                 f"문서: ThePride신한우리아이치아보험PlusⅢ 약관\n구간: {c['section']}\n쪽: {c['page']}\n\n청크:\n{c['text']}")
        ctx.append({"page": c["page"], "section": c["section"], "context": r.text.strip(), "chunk": c["text"], "cost": r.cost_usd})
    c = picks[0]
    r = call("주어진 약관 글을 '하나의 사실만 담은 짧은 문장' 목록으로 다시 쓴다. 한 줄에 하나, 앞에 '- '를 붙인다. 다른 말은 쓰지 않는다.",
             c["text"])
    prop = {"page": c["page"], "chunk": c["text"], "props": r.text.strip(), "cost": r.cost_usd}
    out = {"contextual": ctx, "proposition": prop}
    cpath.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main():
    secs = load_sections()
    evalset = json.loads(EVAL.read_text(encoding="utf-8"))
    print("전체 청킹...")
    allc = build_all(secs)
    table = {k: stats(v, evalset) for k, v in allc.items()}
    for k, s in table.items():
        print(f"{k:16s} {s}")

    # 견본: 133·134쪽(크라운특약), 270쪽(장해분류표) 구간에서 해당 쪽 청크만
    samples = {k: [c for c in v if c["page"] in SAMPLE_PAGES] for k, v in allc.items() if k != "name_in_passage"}
    sec = [n for n, pl in secs.items() if any(p == 134 for p, _ in pl)][0]
    text, starts = join_pages(secs[sec])
    s2b = [(page_at(starts, a), strip_marks(b), [strip_marks(x) for x in kids if strip_marks(x)])
           for a, b, kids in c_small_to_big(text) if page_at(starts, a) in (133, 134)]
    llm = llm_samples(allc["structure"])
    out = {"table": table, "samples": samples, "small_to_big": s2b, "llm": llm}
    (HERE / "chunk_compare.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    write_html(out)


NAMES = {
    "fixed": ("① 고정 길이", "500자마다 무조건 자름"),
    "overlap": ("② 겹치기", "500자, 앞 청크 끝 100자를 다음 청크에 한 번 더"),
    "recursive": ("③ 재귀 분할", "문단 → 줄 → 문장 → 글자 순으로 자연스러운 경계, 500자/겹침 100"),
    "structure": ("④ 구조 기반", "## 제목·표 시작마다 자르고, 500자 넘으면 ③, 150자 미만은 앞에 합침"),
    "semantic": ("⑤ 의미 기반", "문장 임베딩(bge-m3) 유사도가 확 떨어지는 곳(하위 20%)에서 자름, 500자 상한"),
    "name_in_passage": ("⑦ 이름 붙이기 (제출 문단에도 넣음)", "④ + 앞에 [구간 이름]. 이름이 500자 안을 차지"),
}


def write_html(o):
    e = html.escape
    rows = "".join(f"<tr><td>{NAMES[k][0]}</td><td>{s['n']}</td><td>{s['avg']}</td><td>{s['short']:.0%}</td>"
                   f"<td>{s['long']:.0%}</td><td><b>{s['ceiling']:.1%}</b></td></tr>" for k, s in o["table"].items())

    def cards(chs):
        return "".join(f'<div class="ch"><div class="meta">{c["page"]}쪽 · {len(c["text"])}자'
                       f'{" · <span class=warn>150자 미만</span>" if len(c["text"]) < MIN_LEN else ""}</div>'
                       f'<pre>{e(c["text"])}</pre></div>' for c in chs)

    tabs, panes = [], []
    keys = list(o["samples"]) + ["s2b", "ctx", "prop"]
    for i, k in enumerate(keys):
        if k in NAMES:
            title, desc = NAMES[k]
            body = f"<p class=desc>{desc}</p><div class=list>{cards(o['samples'][k])}</div>"
        elif k == "s2b":
            title, desc = "⑥ 작은 걸로 찾고 큰 걸 돌려주기", "부모(④ 청크, 제출용) 안에 자식(문장, 검색용). 133·134쪽만"
            body = f"<p class=desc>{desc}</p><div class=list>" + "".join(
                f'<div class="ch"><div class="meta">부모 · {p}쪽 · {len(t)}자</div><pre>{e(t)}</pre>'
                f'<div class="meta">자식 {len(kids)}개 (검색할 때는 이것들로 찾음)</div><ol>'
                + "".join(f"<li>{e(x)}</li>" for x in kids) + "</ol></div>" for p, t, kids in o["small_to_big"]) + "</div>"
        elif k == "ctx":
            title, desc = "⑦ 맥락 붙이기 (LLM)", "Haiku가 청크마다 한두 문장 설명을 써서 앞에 붙임 (견본 3개)"
            body = f"<p class=desc>{desc}</p><div class=list>" + "".join(
                f'<div class="ch"><div class="meta">{c["page"]}쪽 · 붙는 설명</div><pre class=ctx>{e(c["context"])}</pre>'
                f'<div class="meta">원래 청크</div><pre>{e(c["chunk"])}</pre></div>' for c in o["llm"]["contextual"]) + "</div>"
        else:
            title, desc = "⑧ 명제 단위 (LLM)", "Haiku가 청크를 '사실 하나씩' 문장으로 다시 씀 (견본 1개). 원문 글자와 달라지는지 보세요"
            pr = o["llm"]["proposition"]
            body = (f"<p class=desc>{desc}</p><div class=list><div class=ch><div class=meta>원래 청크 · {pr['page']}쪽</div>"
                    f"<pre>{e(pr['chunk'])}</pre></div><div class=ch><div class=meta>LLM이 다시 쓴 명제</div>"
                    f"<pre class=ctx>{e(pr['props'])}</pre></div></div>")
        tabs.append(f'<button data-i="{i}"{" class=on" if i == 0 else ""}>{title}</button>')
        panes.append(f'<section data-i="{i}"{"" if i == 0 else " hidden"}>{body}</section>')

    page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>청킹 비교</title><style>
:root{{--bg:#fafaf8;--fg:#1d1d1b;--card:#fff;--line:#dedcd5;--mut:#77756e;--acc:#2f5fd0;--warn:#b5432a;--hi:#f3efe2}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1b1b1a;--fg:#e8e6e1;--card:#252523;--line:#3a3936;--mut:#9c9a93;--acc:#7da2ff;--warn:#f08a6c;--hi:#2f2c22}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 system-ui,"Malgun Gothic",sans-serif}}
main{{max-width:1300px;margin:0 auto;padding:16px}} h1{{font-size:19px;margin:4px 0}} h2{{font-size:16px;margin:24px 0 8px}}
.note{{color:var(--mut);margin:4px 0 12px}}
table{{border-collapse:collapse;background:var(--card);border:1px solid var(--line);width:100%;max-width:820px}}
td,th{{padding:6px 10px;border-bottom:1px solid var(--line);text-align:right}} td:first-child,th:first-child{{text-align:left}}
th{{color:var(--mut);font-weight:500}}
nav{{position:sticky;top:0;background:var(--bg);padding:8px 0;border-bottom:1px solid var(--line);z-index:1}}
nav button{{font:inherit;padding:5px 11px;margin:0 6px 6px 0;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;cursor:pointer}}
nav button.on{{border-color:var(--acc);color:var(--acc);font-weight:600}}
.desc{{color:var(--mut)}} .list{{display:grid;grid-template-columns:repeat(auto-fill,minmax(360px,1fr));gap:10px}}
.ch{{background:var(--card);border:1px solid var(--line);border-radius:8px;min-width:0}}
.meta{{font-size:12px;color:var(--mut);padding:6px 10px;border-bottom:1px solid var(--line)}} .warn{{color:var(--warn);font-weight:600}}
pre{{margin:0;padding:8px 10px;white-space:pre-wrap;word-break:break-all;font:12.5px/1.55 ui-monospace,Consolas,monospace}}
pre.ctx{{background:var(--hi)}} ol{{margin:6px 0;padding:0 10px 6px 30px;font-size:12.5px}}
@media (max-width:480px){{.list{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>청킹 기법 비교</h1>
<p class=note>같은 정제본(pages_clean.json, 259쪽)에 기법별로 적용. 상한 = 평가셋 250문항 중 "근거 70% 이상을 담은 청크가 하나라도 있는" 비율 → 검색이 완벽해도 이 이상은 못 맞힘.</p>
<table><tr><th>기법</th><th>청크 수</th><th>평균 길이</th><th>150자 미만</th><th>500자 초과</th><th>상한</th></tr>{rows}</table>
<p class=note>⑥은 제출 문단이 ④와 같아 상한도 같고, ⑦ LLM 맥락은 설명을 검색에만 쓰면 상한이 ④와 같다. ⑧은 원문을 바꿔 써서 상한을 잴 수 없다(채점은 원문 글자 비교).</p>
<h2>견본: 133·134쪽 (크라운치료보장특약), 270쪽 (장해분류표 큰 표)</h2>
<nav>{"".join(tabs)}</nav>{"".join(panes)}
</main><script>
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{{
 document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x===b));
 document.querySelectorAll('section').forEach(s=>s.hidden=s.dataset.i!==b.dataset.i);}});
</script></body></html>"""
    (HERE / "chunk_compare.html").write_text(page, encoding="utf-8")
    print(HERE / "chunk_compare.html")


if __name__ == "__main__":
    main()
