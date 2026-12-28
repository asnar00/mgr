"""The architecture view's data (Ash, 2026-12-28: "rather than look at markdown files, I'd like to find a nice
graphical way to visualise this. Something like the project tree ... one-line-per-(feature/policy), it's the same
viewer really"). One tree, three branches, every node one line:

  the standard   ~/projects/architecture.md: its `###` sections, each bullet a rule (candidate, policy or Ash's words)
  policies       esc's data/policies.json, as it is
  projects       each project's MAP.md: its `##` sections; a table row or list item is one node

A node is {title, line, kind, tag, detail: [[label, text]], children}. The files stay the source; this only reads.
"""
import glob
import json
import os
import re
from pathlib import Path

HOME = Path.home()


def clean(s):
    return re.sub(r"\s+", " ", s).strip()


def split_title(text):
    """'**Booth** `src/booth.ts`' -> ('Booth', '`src/booth.ts`'); no bold -> first words as the title."""
    m = re.match(r"\s*\*\*(.+?)\*\*[.:]?\s*(.*)", text, re.S)
    if m:
        return clean(m.group(1)).rstrip(".:"), clean(m.group(2))
    return "", clean(text)


def md_sections(text, level):
    """[(heading, body)] for headings of exactly this level."""
    pat = re.compile(rf"^{'#' * level} +(.+)$", re.M)
    hs = list(pat.finditer(text))
    out = []
    for i, h in enumerate(hs):
        end = hs[i + 1].start() if i + 1 < len(hs) else len(text)
        nxt = re.search(rf"^#{{1,{level - 1}}} +", text[h.end():end], re.M) if level > 1 else None
        body = text[h.end():h.end() + nxt.start()] if nxt else text[h.end():end]
        out.append((clean(h.group(1)), body))
    return out


def list_node(text):
    """One list item -> a node. `*candidate:*` and the like lead as a tag; `**Title**` is the title; a trailing
    `[owner: X; written by: Y; read by: Z; saved: W; twice: why]` gives a data structure its facts."""
    tag, facts = "", []
    tm = re.match(r"\*(candidate|Ash[^*]*|policy [^*]*)[:.]?\*:?\s*(.*)", text)
    if tm:
        tag, text = clean(tm.group(1)).rstrip(":"), tm.group(2)
    fm = re.search(r"\s*\[((?:owner|owned by|written by|writes|read by|reads|saved|twice|type|where)\s*:.*)\]\s*$", text)
    if fm:
        text = text[:fm.start()]
        facts = [[clean(k).lower(), clean(v)] for k, _, v in (x.partition(":") for x in fm.group(1).split(";")) if clean(v)]
    t, rest = split_title(text)
    if not t:   # no bold: the first sentence is the line
        fs = re.split(r"(?<=[.:;])\s", text, 1)
        t, rest = fs[0].rstrip(".:"), (fs[1] if len(fs) > 1 else "")
    rest = re.sub(r"^[—–:-]\s*", "", rest)
    where = ""
    wm = re.match(r"((?:[^—–]*`[^`]+`[^—–]*?))\s+[—–]\s+(.*)", rest)   # "`Type`, `file.ts` — what it is": the code names go to the detail
    if wm:
        where, rest = clean(wm.group(1)), wm.group(2)
    node = {"title": t, "line": rest, "kind": "item", "tag": tag, "detail": ([["", clean(text)]] if rest and not facts and not where else [])}
    if where and not facts:
        node["detail"] = [["", rest], ["in the code", where]]
    if facts:
        f = dict(facts)
        node["kind"], node["tag"] = "data", f.get("owner") or f.get("owned by") or ""
        node["detail"] = ([["", rest]] if rest else []) + ([["in the code", where]] if where else []) + facts
        if f.get("twice"):
            node["twice"] = f["twice"]
    return node


def items(body):
    """Table rows and list items of a section, in order, as nodes."""
    out, lines, i, head = [], body.splitlines(), 0, None
    while i < len(lines):
        ln = lines[i]
        if ln.lstrip().startswith("|"):
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-+:?", c) for c in cells if c) and cells:
                pass
            elif head is None:
                head = [c.lower() for c in cells]
            else:
                t, rest = split_title(cells[0])
                node = {"title": t or cells[0], "line": clean(cells[1]) if len(cells) > 1 else "", "kind": "item", "detail": []}
                if rest:
                    node["detail"].append(["where", rest])
                for k, c in zip(head[1:], cells[1:]):
                    if c:
                        node["detail"].append([k, clean(c)])
                if "owned by" in head:   # a data structure: the line says what's in it; the owner is its tag
                    k = head.index("owned by")
                    node["kind"], node["tag"] = "data", clean(cells[k]) if k < len(cells) else ""
                    node["line"] = clean(cells[-1])
                    marks = re.findall(r"(?<!\*)\*([^*]+)\*(?!\*)", " ".join(cells[1:]))   # *Same thing twice*: held in two places
                    if marks:
                        node["twice"] = clean(marks[0])
                out.append(node)
            i += 1
            continue
        head = None if not ln.strip() else head
        m = re.match(r"(\s*)(?:[-*]|\d+[.)])\s+(.*)", ln)
        if m and len(m.group(1)) <= 3:
            # a list, nested by indentation: each item a node, its indented items its children
            block = []
            while i < len(lines) and not lines[i].lstrip().startswith(("|", "#")):
                mm = re.match(r"(\s*)(?:[-*]|\d+[.)])\s+(.*)", lines[i])
                if mm:
                    block.append([len(mm.group(1).expandtabs(4)), mm.group(2)])
                elif lines[i].strip() and block:
                    block[-1][1] += " " + lines[i].strip()   # a wrapped line
                elif not lines[i].strip():
                    nxt = next((x for x in lines[i + 1:] if x.strip()), "")
                    if not re.match(r"\s*(?:[-*]|\d+[.)])\s+", nxt):
                        break
                else:
                    break
                i += 1
            stack = []   # [(indent, node)]
            for ind, text in block:
                node = list_node(clean(text))
                while stack and stack[-1][0] >= ind:
                    stack.pop()
                if stack:
                    stack[-1][1].setdefault("children", []).append(node)
                else:
                    out.append(node)
                stack.append((ind, node))
            continue
        i += 1
    return out


def leaves(nodes):
    out = []
    for n in nodes:
        out += leaves(n["children"]) if n.get("children") else [n]
    return out


def standard():
    p = HOME / "projects/architecture.md"
    try:
        text = p.read_text()
    except OSError:
        return {"title": "The standard", "kind": "group", "line": "not written yet", "children": []}
    kids = []
    for h2, body in md_sections(text, 2):
        subs = md_sections(body, 3)
        if subs:
            ch = [{"title": h3, "kind": "section", "children": items(b)} for h3, b in subs]
        else:
            ch = items(body)
            if not ch:   # prose: one line per paragraph
                ch = [{"title": clean(x)[:90], "line": "", "kind": "item", "detail": [["", clean(x)]]}
                      for x in re.split(r"\n\s*\n", body) if clean(x)]
        kids.append({"title": h2, "kind": "section", "children": ch})
    st = re.search(r"\*\*Status: ([^*]+)\*\*", text)
    return {"title": "The standard", "kind": "group", "line": clean(st.group(1)) if st else "", "children": kids,
            "updated": int(p.stat().st_mtime)}


def policies():
    try:
        d = json.loads((HOME / "projects/esc/data/policies.json").read_text())
    except (OSError, ValueError):
        return {"title": "Policies", "kind": "group", "children": []}

    def conv(n):
        ash = n.get("ash") or {}
        det = [[k, n[k]] for k in ("policy", "why", "case") if n.get(k)]
        if isinstance(ash, dict) and ash.get("said"):
            det.append(["Ash" + (f", {ash['at']}" if ash.get("at") else ""), ash["said"]])
        return {"title": n.get("title") or n.get("name") or "", "line": n.get("policy") or "", "kind": "policy" if n.get("policy") else "section",
                "tag": n.get("id", ""), "detail": det, "children": [conv(c) for c in n.get("children", [])]}
    roots = [conv(r) for r in d.get("roots", [])]
    kids = roots[0]["children"] if len(roots) == 1 else roots
    return {"title": "Policies", "kind": "group", "line": "how the agents decide: the policy tree", "children": kids}


def projects():
    paths = sorted(set(glob.glob(str(HOME / "projects/*/MAP.md")) + glob.glob(str(HOME / "*/MAP.md"))))
    out = []
    for p in paths:
        try:
            text = Path(p).read_text()
        except OSError:
            continue
        name = os.path.basename(os.path.dirname(p))
        intro = ""
        for para in re.split(r"\n\s*\n", text.split("\n## ")[0]):
            c = clean(re.sub(r"^#.*$", "", para, flags=re.M))
            if c:
                m = re.search(r"\*\*What it is:\*\*\s*(.*?)(?: As it should be|$)", c)
                intro = intro or (m.group(1) if m else "")
        if not intro:   # no "What it is": the last paragraph before the first section, its first sentence
            paras = [clean(re.sub(r"^#.*$", "", x, flags=re.M)) for x in re.split(r"\n\s*\n", text.split("\n## ")[0])]
            paras = [x for x in paras if x and not re.match(r"(draft|drafted)\b", x, re.I)]
            intro = re.split(r"(?<=[.])\s", paras[-1], 1)[0] if paras else ""
        secs, diffs = [], 0
        for h2, body in md_sections(text, 2):
            its = items(body)
            if not its:
                its = [{"title": clean(x)[:90], "line": "", "kind": "item", "detail": [["", clean(x)]]}
                       for x in re.split(r"\n\s*\n", body) if clean(x)]
            differs = bool(re.search(r"differ", h2, re.I))
            if differs:   # each difference is a leaf; a group of them is only a heading
                for x in leaves(its):
                    x["kind"] = "differs"
                diffs += len(leaves(its))
            secs.append({"title": h2, "kind": "section", "children": its, "differs": differs})
        mods = next((len(leaves(s["children"])) for s in secs if re.match(r"(modules|parts)", s["title"], re.I)), 0)
        out.append({"title": name, "kind": "project", "line": intro, "children": secs, "modules": mods, "differs": diffs,
                    "updated": int(Path(p).stat().st_mtime), "path": p.replace(str(HOME), "~")})
    return {"title": "Projects", "kind": "group", "line": "each project's map: its modules, what each owns, where today's code differs",
            "children": out}


def gather():
    return {"roots": [standard(), projects(), policies()]}


if __name__ == "__main__":
    d = gather()
    def show(n, depth=0):
        if depth < 3:
            print("  " * depth + f"{n['title'][:50]}  [{len(n.get('children', []))}]  {n.get('tag','')}  {n.get('line','')[:60]}")
        for c in n.get("children", []):
            show(c, depth + 1)
    for r in d["roots"]:
        show(r)
