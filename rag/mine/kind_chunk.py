"""종류별 청킹 미리보기: 종류마다 다른 규칙으로 자르고, 하나로 통일한 ④ 구조 기반과 나란히 비교한다.

규칙 (지금 안)
- 표 블록(| 로 시작하는 줄이 이어진 곳)은 종류와 상관없이 "표 전용": 머리행 + 행 몇 개 (500자 이하), 청크마다 머리행 다시 붙임.
  표는 분류표뿐 아니라 부표·요약서(안내)에도 있어서 종류가 아니라 블록 모양으로 판단한다.
- 표가 아닌 글: 조항·법조문·분류표 설명글 → ④ 구조(## 제목마다), 안내 → ③ 재귀.

실행: venv\\Scripts\\python.exe -X utf8 rag\\mine\\kind_chunk.py  → kind_chunk.html
"""
import html
import json
import re
from pathlib import Path

from chunk_compare import (EVAL, MIN_LEN, SIZE, _recursive_splitter, c_recursive, c_structure, coverage,
                           join_pages, load_sections, page_at, strip_marks)

HERE = Path(__file__).resolve().parent
SAMPLES = {"조항": [134], "분류표": [270, 293], "부표": [78], "법조문": [233], "안내": [17]}
TEXT_RULE = {"조항": "structure", "법조문": "structure", "분류표": "structure", "부표": "structure", "안내": "recursive"}


def split_blocks(text):
    """글을 [(시작 위치, 'table'|'text', 내용)]으로 나눈다."""
    blocks, pos, cur, cur_kind, cur_start = [], 0, [], None, 0
    for ln in text.split("\n"):
        k = "table" if ln.startswith("|") else "text"
        if k != cur_kind and cur:
            blocks.append((cur_start, cur_kind, "\n".join(cur)))
            cur = []
        if not cur:
            cur_start = pos
        cur_kind = k
        cur.append(ln)
        pos += len(ln) + 1
    if cur:
        blocks.append((cur_start, cur_kind, "\n".join(cur)))
    return blocks


def c_table(block):
    """머리행 + 행 묶음. 행 하나가 너무 길면 재귀로 나누고 조각마다 머리행을 붙인다."""
    rows = [r for r in block.split("\n") if r.strip()]
    head, body = rows[0], rows[1:]
    if not body:
        return [head]
    out, cur = [], []
    for r in body:
        if len(head) + len(r) + 1 > SIZE:                        # 행 하나가 혼자서도 넘침
            if cur:
                out.append("\n".join([head] + cur))
                cur = []
            room = max(SIZE - len(head) - 1, 150)
            for d in _recursive_splitter(room, 50).split_text(r):
                out.append(head + "\n" + d)
            continue
        if len("\n".join([head] + cur + [r])) > SIZE:
            out.append("\n".join([head] + cur))
            cur = []
        cur.append(r)
    if cur:
        out.append("\n".join([head] + cur))
    return out


def c_by_kind(text, kind):
    out = []
    for start, bk, b in split_blocks(text):
        if not b.strip():
            continue
        if bk == "table":
            out += [(start, t, "표 전용") for t in c_table(b)]
        else:
            fn = c_structure if TEXT_RULE[kind] == "structure" else c_recursive
            out += [(start + a, t, "④ 구조" if fn is c_structure else "③ 재귀") for a, t in fn(b)]
    # 150자 미만 조각은 같은 규칙의 앞 청크에 합침 (500자 안에서)
    merged = []
    for a, t, rule in out:
        if merged and len(t.strip()) < MIN_LEN and merged[-1][2] == rule and len(merged[-1][1]) + len(t) <= SIZE:
            merged[-1] = (merged[-1][0], merged[-1][1].rstrip() + "\n" + t, rule)
        else:
            merged.append((a, t, rule))
    return merged


def build(secs, kind_of_section):
    uni, kin = [], []
    for name, plist in secs.items():
        text, starts = join_pages(plist)
        kind = kind_of_section[name]
        for a, t in c_structure(text):
            s = strip_marks(t)
            if s:
                uni.append({"section": name, "kind": kind, "page": page_at(starts, a), "text": s})
        for a, t, rule in c_by_kind(text, kind):
            s = strip_marks(t)
            if s:
                kin.append({"section": name, "kind": kind, "page": page_at(starts, a), "text": s, "rule": rule})
    return uni, kin


def ceiling(chunks, items):
    if not items:
        return None
    hit = 0
    for it in items:
        cands = [c for c in chunks if not it.get("rider") or c["section"] == it["rider"]]
        hit += any(coverage(it["evidence"], c["text"][:500]) >= 0.7 for c in cands)
    return hit / len(items)


def main():
    secs = load_sections()
    pages = json.loads((HERE / "pages_clean.json").read_text(encoding="utf-8"))
    kind_of_section = {v["section"]: v["kind"] for v in pages.values()}
    evalset = json.loads(EVAL.read_text(encoding="utf-8"))
    uni, kin = build(secs, kind_of_section)

    rows = []
    for kind in SAMPLES:
        items = [it for it in evalset if pages.get(str(it["page"]), {}).get("kind") == kind]
        u = [c for c in uni if c["kind"] == kind]
        k = [c for c in kin if c["kind"] == kind]
        rows.append({"kind": kind, "q": len(items),
                     "uni": {"n": len(u), "avg": round(sum(len(c["text"]) for c in u) / len(u)),
                             "short": sum(len(c["text"]) < MIN_LEN for c in u) / len(u), "ceil": ceiling(uni, items)},
                     "kin": {"n": len(k), "avg": round(sum(len(c["text"]) for c in k) / len(k)),
                             "short": sum(len(c["text"]) < MIN_LEN for c in k) / len(k), "ceil": ceiling(kin, items)}})
        print(rows[-1])
    write_html(rows, uni, kin)


def write_html(rows, uni, kin):
    e = html.escape
    pct = lambda x: "-" if x is None else f"{x:.1%}"
    trs = "".join(
        f"<tr><td>{r['kind']}</td><td>{r['q']}</td><td>{r['uni']['n']}</td><td>{r['kin']['n']}</td>"
        f"<td>{r['uni']['avg']}</td><td>{r['kin']['avg']}</td><td>{r['uni']['short']:.0%}</td><td>{r['kin']['short']:.0%}</td>"
        f"<td>{pct(r['uni']['ceil'])}</td><td>{pct(r['kin']['ceil'])}</td></tr>" for r in rows)

    def cards(chs, show_rule):
        return "".join(
            f'<div class=ch><div class=meta>{c["page"]}쪽 · {len(c["text"])}자'
            f'{" · " + c["rule"] if show_rule else ""}{" · <b class=warn>150자 미만</b>" if len(c["text"]) < MIN_LEN else ""}'
            f'</div><pre>{e(c["text"])}</pre></div>' for c in chs)

    tabs, panes = [], []
    for i, (kind, pgs) in enumerate(SAMPLES.items()):
        u = [c for c in uni if c["page"] in pgs]
        k = [c for c in kin if c["page"] in pgs]
        tabs.append(f'<button data-i="{i}"{" class=on" if i == 0 else ""}>{kind} ({", ".join(map(str, pgs))}쪽)</button>')
        panes.append(f'<section data-i="{i}"{"" if i == 0 else " hidden"}><div class=two>'
                     f'<div><h3>하나로 통일: ④ 구조 기반 ({len(u)}개)</h3>{cards(u, False)}</div>'
                     f'<div><h3>종류별 ({len(k)}개)</h3>{cards(k, True)}</div></div></section>')
    page = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>종류별 청킹</title><style>
:root{{--bg:#fafaf8;--fg:#1d1d1b;--card:#fff;--line:#dedcd5;--mut:#77756e;--acc:#2f5fd0;--warn:#b5432a}}
@media (prefers-color-scheme:dark){{:root{{--bg:#1b1b1a;--fg:#e8e6e1;--card:#252523;--line:#3a3936;--mut:#9c9a93;--acc:#7da2ff;--warn:#f08a6c}}}}
body{{margin:0;background:var(--bg);color:var(--fg);font:14px/1.55 system-ui,"Malgun Gothic",sans-serif}}
main{{max-width:1300px;margin:0 auto;padding:16px}} h1{{font-size:19px;margin:4px 0}} h3{{font-size:14px;margin:8px 0}}
.note{{color:var(--mut)}} .wrap{{overflow-x:auto}}
table{{border-collapse:collapse;background:var(--card);border:1px solid var(--line)}}
td,th{{padding:5px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}} td:first-child{{text-align:left}}
th{{color:var(--mut);font-weight:500}}
nav{{position:sticky;top:0;background:var(--bg);padding:8px 0;margin-top:16px;border-bottom:1px solid var(--line);z-index:1}}
nav button{{font:inherit;padding:5px 11px;margin:0 6px 6px 0;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;cursor:pointer}}
nav button.on{{border-color:var(--acc);color:var(--acc);font-weight:600}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:14px}}
.ch{{background:var(--card);border:1px solid var(--line);border-radius:8px;margin-bottom:8px;min-width:0}}
.meta{{font-size:12px;color:var(--mut);padding:5px 10px;border-bottom:1px solid var(--line)}} .warn{{color:var(--warn)}}
pre{{margin:0;padding:8px 10px;white-space:pre-wrap;word-break:break-all;font:12.5px/1.55 ui-monospace,Consolas,monospace}}
@media (max-width:760px){{.two{{grid-template-columns:1fr}}}}
</style></head><body><main>
<h1>종류별 청킹 vs 하나로 통일</h1>
<p class=note>종류별 규칙: 표 블록은 어디에 있든 "표 전용"(머리행 + 행 묶음, 청크마다 머리행 다시 붙임) · 조항·법조문·분류표 설명글·부표 글은 ④ 구조 · 안내는 ③ 재귀.<br>
상한 = 그 종류 쪽에서 나온 평가 문항 중 근거 70% 이상을 담은 청크가 있는 비율.</p>
<div class=wrap><table><tr><th>종류</th><th>평가 문항</th><th>청크 수 통일</th><th>종류별</th><th>평균 길이 통일</th><th>종류별</th>
<th>150자 미만 통일</th><th>종류별</th><th>상한 통일</th><th>종류별</th></tr>{trs}</table></div>
<nav>{"".join(tabs)}</nav>{"".join(panes)}
</main><script>
document.querySelectorAll('nav button').forEach(b=>b.onclick=()=>{{
 document.querySelectorAll('nav button').forEach(x=>x.classList.toggle('on',x===b));
 document.querySelectorAll('section').forEach(s=>s.hidden=s.dataset.i!==b.dataset.i);}});
</script></body></html>"""
    (HERE / "kind_chunk.html").write_text(page, encoding="utf-8")
    print(HERE / "kind_chunk.html")


if __name__ == "__main__":
    main()
