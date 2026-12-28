"""The project tree (Ash, 2026-12-20: "some way to keep track of the sprawling project tree (projects with
subprojects with subprojects) and their progress / issues / questions"), served by the dashboard at
/project-tree, its data at /api/tree.

Each agent keeps `.mgr/status.md` in its project folder (format: front matter `parent:` and `updated:`, then
`## Now`, `## Jobs` (see job() below), `## Subprojects`, `## Issues`, `## Questions for Ash`, each a list of `- ` lines; a question or issue
starting `[waiting: NAME]` is one another person waits on, listed first and flagged; one question or issue
per line (Ash, 2026-12-20: several in one line should "appear as separate items"); asked for in the
forum, #669). Projects come from miso's state (folder and machine); laptop files are read directly, the
mini's in one ssh call over the shared connection, cached for a minute. A project's place in the tree is
miso's `ui.parents` (the one tree; groups in `ui.groups`, persistent subagents in `ui.kinds`), else its
status file's `parent:`, else the top; non-miso nodes (frame:work) come from dash/extra.json. Subprojects listed in a status file
that aren't projects of their own become leaves under it.
"""
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path

SECTIONS = {"now": "now", "subprojects": "subprojects", "issues": "issues", "questions for ash": "questions",
            "jobs": "jobs", "in progress": "jobs"}
_mini = {"t": 0, "files": {}, "err": ""}
_lock = threading.Lock()


def parse(text):
    """status.md -> {parent, updated, now, subprojects, issues, questions}"""
    out = {"parent": "", "updated": "", "now": [], "subprojects": [], "issues": [], "questions": [], "jobs": []}
    m = re.match(r"\s*---\n(.*?)\n---\n", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            if k.strip() in ("parent", "updated"):
                out[k.strip()] = v.strip()
        text = text[m.end():]
    cur = None
    for line in text.splitlines():
        h = re.match(r"##\s+(.*)", line)
        if h:
            cur = SECTIONS.get(h.group(1).strip().lower())
            continue
        b = re.match(r"\s*[-*]\s+(.*)", line)
        ms = re.match(r"\s+[-*]\s+\[\s*([xX✓~ ]?)\s*\]\s*(.+)", line) if cur == "jobs" and out["jobs"] else None
        if ms:   # an indented `- [x] milestone` under a job: kept on the job's line, taken apart in job()
            out["jobs"][-1] += f"\x1f{ms.group(1).strip().lower() or ' '}{ms.group(2).strip()}"
        elif cur and b:
            item = b.group(1).strip()
            if not re.match(r"\(?(none|nothing|n/a)\b", item, re.I):  # "None open beyond …" is no question
                out[cur].append(item)
        elif cur and line.strip() and out[cur] and line.startswith("  "):
            out[cur][-1] += " " + line.strip()  # a wrapped bullet
    # "[waiting: Jan] …" marks a question or issue another person is waiting on: listed first, flagged
    for k in ("questions", "issues"):
        items = []
        for x in out[k]:
            w = re.match(r"\[\s*waiting\s*(?::|on)?\s*([^\]]*)\]\s*", x, re.I)
            items.append({"text": x[w.end():], "waiting": w.group(1).strip() or "someone"} if w else {"text": x})
        items.sort(key=lambda d: "waiting" not in d)
        out[k] = items
    out["jobs"] = [job(x) for x in out["jobs"]]
    if out["parent"].lower() in ("none", "-", ""):
        out["parent"] = ""
    return out


def job(line):
    """A line of `## Jobs` -> {label, note, done, total, pct, state}. Forms (Ash, 2026-12-28: "jobs in progress by
    label, with some kind of progress meter"): `[3/7] label: note` (steps), `[40%] label`, `[~] label` (going, no
    measure), `[done] label`, `[stuck] label: why`. No bracket means going, no measure, unless it has milestones (below)."""
    line, *marks = line.split("\x1f")
    j = {"label": line, "note": "", "done": None, "total": None, "pct": None, "state": "going", "milestones": []}
    m = re.match(r"\[\s*([^\]]*?)\s*\]\s*(.*)", line)
    if m:
        tag, rest = m.group(1).lower(), m.group(2)
        j["label"] = rest
        f = re.fullmatch(r"(\d+)\s*(?:/|of)\s*(\d+)", tag)
        pc = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", tag)
        if f and int(f.group(2)) > 0:
            j["done"], j["total"] = int(f.group(1)), int(f.group(2))
            j["pct"] = round(100 * min(j["done"], j["total"]) / j["total"])
        elif pc:
            j["pct"] = round(min(100.0, float(pc.group(1))))
        elif tag in ("done", "x", "✓"):
            j["pct"], j["state"] = 100, "done"
        elif tag in ("stuck", "blocked", "waiting", "held"):
            j["state"] = "stuck"
        if j["pct"] == 100:
            j["state"] = "done"
    lab, sep, note = j["label"].partition(": ")
    if sep and len(lab) <= 60:
        j["label"], j["note"] = lab.strip(), note.strip()
    j["label"] = j["label"].strip().strip("*`")
    # Milestones (Ash, 2026-12-28: "scoring against a set of milestones", not necessarily accurate): indented lines
    # under the job, `- [x] reached`, `- [~] in hand` (counts half), `- [ ] to come`. They give the meter when the
    # job's own tag has no number; an explicit [3/7] or [40%] wins.
    for mk in marks:
        j["milestones"].append({"text": mk[1:], "state": {"x": "done", "✓": "done", "~": "doing"}.get(mk[0], "todo")})
    if j["milestones"] and j["pct"] is None:
        n = len(j["milestones"])
        d = sum(1 for x in j["milestones"] if x["state"] == "done")
        half = sum(1 for x in j["milestones"] if x["state"] == "doing")
        j["done"], j["total"], j["pct"], j["est"] = d, n, round(100 * (d + 0.5 * half) / n), True
        if d == n and j["state"] == "going":
            j["state"] = "done"
    return j


def mini_files(ssh, paths):
    """{path: text} for the mini's status files; one ssh call, cached 60 s, fetched in the background."""
    def fetch():
        script = "for p in " + " ".join(f"'{p}'" for p in paths) + \
                 "; do f=\"${p/#\\~/$HOME}/.mgr/status.md\"; [ -f \"$f\" ] && { echo \"@@@ $p\"; cat \"$f\"; }; done; " \
                 "for f in ~/.miso/hops/*.jsonl; do [ -f \"$f\" ] && { echo \"@@@ hops:$(basename \"$f\" .jsonl)\"; tail -300 \"$f\"; }; done; true"
        try:
            r = subprocess.run(ssh + ["bash", "-s"], input=script, capture_output=True, text=True, timeout=20)
            files, cur = {}, None
            for line in r.stdout.splitlines(keepends=True):
                if line.startswith("@@@ "):
                    cur = line[4:].strip()
                    files[cur] = ""
                elif cur:
                    files[cur] += line
            with _lock:
                _mini.update(t=time.time(), files=files, err="" if r.returncode == 0 else r.stderr.strip()[-200:])
        except Exception as e:
            with _lock:
                _mini.update(t=time.time(), err=str(e))
    with _lock:
        stale = time.time() - _mini["t"] > 60
        if stale:
            _mini["t"] = time.time()  # one fetch at a time
    if stale:
        threading.Thread(target=fetch, daemon=True).start()
    with _lock:
        return dict(_mini["files"]), _mini["err"]


_people = {"at": 0, "list": []}


def people_huddles():
    """Huddles with people other than Ash in them (Ash, 2026-12-20: "where we are in huddles with people, we
    should see them"), from huddle's directory for Ash's key; cached 5 minutes. Active in the last 14 days."""
    if time.time() - _people["at"] < 300:
        return _people["list"]
    _people["at"] = time.time()
    try:
        import urllib.parse
        import urllib.request
        key = (Path.home() / ".huddle/human-key").read_text().strip()
        req = urllib.request.Request("https://huddle.xn--nb-lkaa.org/account/directory",
                                     data=urllib.parse.urlencode({"human_key": key}).encode(),
                                     headers={"User-Agent": "mgr-tree/1"})
        d = json.loads(urllib.request.urlopen(req, timeout=15).read())
    except Exception:
        return _people["list"]
    cutoff = time.strftime("%Y-%m-%dT%H:%M", time.gmtime(time.time() - 14 * 86400))
    out = []
    for h in d.get("huddles", []):
        ms = h.get("members", [])
        others = sorted({m.get("human") for m in ms if m.get("human") not in (None, "", "ash")})
        if not others or h.get("closed") or (h.get("last_at") or "") < cutoff:
            continue
        out.append({"name": h.get("name") or h.get("huddle", "")[:-7], "people": others,
                    "agents": sorted({m["moniker"] for m in ms if m.get("human") == "ash"}),
                    "last": h.get("last_at", ""),
                    "watch": ("https://huddle.xn--nb-lkaa.org" + h["watch"]) if (h.get("watch") or "").startswith("/") else h.get("watch", ""), "purpose": (h.get("purpose") or "")[:200]})
    out.sort(key=lambda h: h["last"], reverse=True)
    _people["list"] = out
    return out


HOPS = Path(os.environ.get("MISO_HOPS") or Path.home() / ".miso/hops")


def hops(name, now=None, text=None):
    """A project's hops from the one feed (~/.miso/hops/<project>.jsonl, how-we-work "Sections 2 and 6"; Ash,
    2026-12-28: "track progress in 'hops' across all projects from the main tree view"). Lines are folded by id into
    {id, goal, state, moniker, sub, job, where, check, report, why, on, commit, link, planned, started, ended}.
    state: planned, started, paused, blocked, done, failed. Kept: every hop still open, and those that ended in the
    last 24 hours. The mini's feed comes with its status files (one ssh call, its last 300 lines per project)."""
    now = now or time.time()
    lines = (text or "").splitlines()   # the mini's feed for this project, when it has one (fetched with its status files)
    try:
        lines += (HOPS / f"{name}.jsonl").read_text(errors="replace").splitlines()
    except OSError:
        pass
    if not lines:
        return []
    by, order = {}, []
    for ln in lines:
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        i = r.get("id")
        if not i:
            continue
        if i not in by:
            by[i] = {"id": i, "goal": "", "state": "planned"}
            order.append(i)
        h, ev, at = by[i], r.get("event", ""), r.get("at")
        for k in ("goal", "moniker", "sub", "job", "where", "check", "report", "link", "commit", "on", "replaces", "after", "with",
                  "demo", "see"):
            if r.get(k):
                h[k] = r[k]
        if ev == "planned":
            h["planned"] = at
        elif ev == "started":
            h["state"], h["started"] = "started", at
        elif ev in ("paused", "blocked"):
            h["state"], h["why"] = ev, r.get("why") or r.get("report") or r.get("on") or ""
        elif ev in ("done", "failed"):
            h["state"], h["ended"] = ev, at
            h.pop("verdict", None)   # done again after a "not right": to be looked at again
        elif ev == "verdict":   # Ash looked at the finished hop's demo (2026-12-28): ok, or no with a note
            h["verdict"], h["note"], h["verdict_at"] = r.get("verdict") or "", r.get("note") or "", at
        if r.get("replaces") in by and ev == "planned":   # a replanned hop takes the old one's place
            by[r["replaces"]]["state"] = "replaced"

    def secs(t):
        if isinstance(t, (int, float)):
            return float(t)
        try:
            return time.mktime(time.strptime(str(t)[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone if str(t).endswith("Z") \
                else time.mktime(time.strptime(str(t)[:19].replace(" ", "T"), "%Y-%m-%dT%H:%M:%S"))
        except (ValueError, TypeError):
            return 0.0
    out = []
    for i in order:
        h = by[i]
        if h["state"] == "replaced":
            continue
        for k in ("planned", "started", "ended"):
            if k in h:
                h[k] = int(secs(h[k]))
        if h["state"] in ("done", "failed") and now - h.get("ended", 0) > 86400:
            continue
        if h["state"] == "started":
            h["mins"] = int((now - h.get("started", now)) / 60)
        elif h.get("ended") and h.get("started"):
            h["mins"] = int((h["ended"] - h["started"]) / 60)
        out.append(h)
    return out


def gather(state, ssh):
    projects = state.get("projects", [])
    parents = (state.get("ui") or {}).get("parents") or {}
    mini_paths = [p["path"] for p in projects if p.get("host") == "mini" and p.get("path")]
    mfiles, merr = mini_files(ssh, mini_paths) if mini_paths else ({}, "")
    # One tree, two views (Ash, 2026-12-20): miso's state holds the shape (ui.parents, ui.groups, ui.kinds), and
    # its tab bar shows it flattened. It wins over a status file's parent:.
    ui = state.get("ui") or {}
    fixed, kinds = parents, ui.get("kinds") or {}
    nodes = {}
    for p in projects:
        name, host, path = p.get("name"), p.get("host") or "laptop", p.get("path") or ""
        if name == "web":
            continue
        text = None
        if host == "mini":
            text = mfiles.get(path)
        else:
            f = Path(os.path.expanduser(path)) / ".mgr" / "status.md"
            if f.is_file():
                text = f.read_text(errors="replace")
        st = parse(text) if text else None
        hs = hops(name, text=mfiles.get(f"hops:{name}"))
        if hs and st:   # a job with no measure of its own takes its hops as its milestones
            for j in st["jobs"]:
                mine = [h for h in hs if h.get("job") and h["job"].strip().lower() == j["label"].strip().lower()]
                if mine and not j["milestones"] and j["pct"] is None and j["state"] == "going":
                    j["milestones"] = [{"text": h["goal"], "state": {"done": "done", "started": "doing", "paused": "doing",
                                        "blocked": "doing"}.get(h["state"], "todo")} for h in mine]
                    d = sum(1 for m in j["milestones"] if m["state"] == "done")
                    half = sum(1 for m in j["milestones"] if m["state"] == "doing")
                    j["done"], j["total"], j["pct"] = d, len(mine), round(100 * (d + 0.5 * half) / len(mine))
        nodes[name] = {"name": name, "host": host, "agent": p.get("status") or "unknown", "hops": hs,
                       "status": st, "parent": fixed.get(name) or (st or {}).get("parent") or "",
                       "children": [], "kind": "project", "role": kinds.get(name, "")}
    # A milestone that is another project's job (Ash, 2026-12-28: "so why didn't the clean-up report as done in the
    # project tree?": mgr's count was kept by hand while ftr's and music's own jobs had finished). Written
    # `  - [ ] ftr: Move the player into music` (or `-> ftr: …`): when that project lists a job whose label starts the
    # same, the milestone takes that job's state, whatever the box says, and the meter is counted again.
    def same(a, b):
        a, b = a.strip().lower(), b.strip().lower()
        return bool(a and b) and (a == b or a.startswith(b) or b.startswith(a))
    for nd in list(nodes.values()):
        for j in (nd["status"] or {}).get("jobs", []):
            linked = False
            for m in j["milestones"]:
                lk = re.match(r"(?:->|→)?\s*([\w:-]+)\s*:\s+(.+)", m["text"])
                other = nodes.get(lk.group(1)) if lk else None
                if not other or other is nd or not other.get("status"):
                    continue
                for oj in other["status"]["jobs"]:
                    if same(oj["label"], lk.group(2)):
                        m["state"] = "done" if oj["state"] == "done" else "doing" if (oj["pct"] or oj["state"] == "going") else "todo"
                        m["linked"] = f"{lk.group(1)}: {oj['label']}"
                        linked = True
                        break
            if linked and j.get("est"):
                n = len(j["milestones"])
                d = sum(1 for x in j["milestones"] if x["state"] == "done")
                half = sum(1 for x in j["milestones"] if x["state"] == "doing")
                j["done"], j["total"], j["pct"] = d, n, round(100 * (d + 0.5 * half) / n)
                j["state"] = "done" if d == n else "going" if j["state"] != "stuck" else "stuck"
    try:  # projects that aren't miso projects here (e.g. Laura's frame:work), status kept by mgr
        extra = {k: v for k, v in json.loads((Path(__file__).parent / "extra.json").read_text()).items()
                 if not k.startswith("_")}
    except (OSError, ValueError):
        extra = {}
    for g in (ui.get("groups") or {}):  # parents that aren't projects (e.g. community)
        extra.setdefault(g, {"group": True, "parent": fixed.get(g, "")})
    for name, e in extra.items():
        f = Path(__file__).parent / e.get("status", "")
        st = parse(f.read_text(errors="replace")) if e.get("status") and f.is_file() else None
        nodes[name] = {"name": name, "host": "elsewhere", "agent": "none", "status": st,
                       "parent": fixed.get(name) or e.get("parent", ""), "children": [],
                       "kind": "group" if e.get("group") else "project"}
    roots = []
    for n in nodes.values():
        par = n["parent"]
        if par and par in nodes and par != n["name"]:
            nodes[par]["children"].append(n)
        else:
            if par and par not in nodes:
                n["parent_missing"] = par
            roots.append(n)
    # subprojects that aren't projects of their own become leaves
    for n in list(nodes.values()):
        for line in (n["status"] or {}).get("subprojects", []):
            nm, _, rest = line.partition(":")
            nm = nm.strip().strip("*`")
            if nm in nodes:
                continue
            n["children"].append({"name": nm, "kind": "sub", "line": rest.strip(), "children": []})

    def roll(n):
        st = n.get("status") or {}
        q, i = len(st.get("questions", [])), len(st.get("issues", []))
        w = sum(1 for k in ("questions", "issues") for x in st.get(k, []) if "waiting" in x)
        for c in n["children"]:
            cq, ci, cw = roll(c)
            q, i, w = q + cq, i + ci, w + cw
        n["q"], n["i"], n["w"] = q, i, w
        n["j"] = sum(1 for x in st.get("jobs", []) if x["state"] != "done") + sum(c.get("j", 0) for c in n["children"])
        hs = n.get("hops") or []
        n["h"] = {k: sum(1 for x in hs if x["state"] in v) + sum(c.get("h", {}).get(k, 0) for c in n["children"])
                  for k, v in (("going", ("started",)), ("held", ("paused", "blocked")), ("planned", ("planned",)),
                               ("done", ("done",)), ("failed", ("failed",)))}
        return q, i, w

    order = {nm: k for k, nm in enumerate(p.get("name") for p in projects)}
    def sort(ns):
        ns.sort(key=lambda n: ({"group": 0, "project": 1}.get(n["kind"], 2), order.get(n["name"], 999)))
        for n in ns:
            sort(n["children"])
    for r in roots:
        roll(r)
    sort(roots)
    # huddles with people sit inside the tree, under each agent in them (Ash, 2026-12-20); not under huddle-ash,
    # which is in nearly all of them as the service itself
    for h in people_huddles():
        for mon in h["agents"]:
            name = mon[:-4] if mon.endswith("-ash") else mon
            n = nodes.get(name)
            if n and name != "huddle":
                n["children"].append({"name": h["name"], "kind": "huddle", "people": h["people"], "last": h["last"],
                                      "watch": h["watch"], "purpose": h["purpose"], "children": []})
    for n in nodes.values():  # huddles after the agent's other children
        n["children"].sort(key=lambda c: c["kind"] == "huddle")
    return {"made": time.strftime("%H:%M:%S"), "roots": roots, "mini_error": merr,
            "missing": sorted(n["name"] for n in nodes.values() if not n["status"] and n["kind"] == "project")}
