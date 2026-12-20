#!/usr/bin/env python3
"""steward: mgr-ash's go/no-go decisions, recorded and delivered in one step (Ash, 2026-12-20).

"go/no-go goes to the steward (you for now) that adjudicates, and either responds with a go, a no-go
(with reason), or escalates to me via whatsapp / the project tree depending on urgency. all decisions
recorded in a log with pointers to context so I can examine later if need be."

  steward go AGENT "what" --why "rule or reason" [--ctx POINTER]...
  steward no-go AGENT "what" --why "reason" [--ctx POINTER]...
  steward escalate AGENT "what" --why "why it's Ash's" [--urgent] [--recommend go|no-go] [--ctx POINTER]...
  steward answer ID go|no-go ["Ash's words"]   Ash decided an escalated one: deliver it and close it
  steward list [N]                             the latest decisions

go / no-go are typed into the agent's miso terminal as [go: what] or [no-go: what — reason], the way
miso delivers Ash's own answers (or posted to it in the forum with --forum). escalate puts the question
on the project tree (mgr's "Questions for Ash", flagged as the steward's) and, with --urgent, also sends
Ash a WhatsApp alert. Every decision goes into decisions.jsonl beside this file (private, gitignored),
with its context pointers: a huddle message (forum#688), a file, a transcript, a URL.

Never for mgr's own requests: a steward doesn't approve itself (those go to Ash).
"""
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
MGR = HERE.parent if (HERE.parent / "huddle/hud").exists() else HERE   # mgr's copy, or the steward project's
LOG = HERE / "decisions.jsonl"
STATUS = MGR / ".mgr/status.md"
STEWARD = "mgr-ash" if MGR != HERE else "steward-ash"
sys.path.insert(0, str(MGR / "brief"))
sys.path.insert(0, str(MGR / "miso"))


def load():
    try:
        return [json.loads(l) for l in LOG.read_text().splitlines() if l.strip()]
    except OSError:
        return []


def save(recs):
    tmp = LOG.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs))
    tmp.replace(LOG)


def project_of(agent):
    return agent[:-4] if agent.endswith("-ash") else agent


def deliver(agent, text, forum=False):
    """Type text into the agent's miso terminal (Enter after); fall back to the forum. On the mini, append it
    to answers.jsonl, which miso's waker follows over ssh and types into the agent's terminal (forum #709)."""
    project = project_of(agent)
    if STEWARD == "steward-ash" and not forum:
        with open(HERE / "answers.jsonl", "a") as f:
            f.write(json.dumps({"agent": agent, "text": text}, ensure_ascii=False) + "\n")
        return f"answers.jsonl -> {agent}"
    if not forum:
        try:
            import newapp
            import morning
            if project in newapp.projects():
                morning.ws_send({"t": "pty_write", "project": project, "data": text.replace("\n", " ")})
                time.sleep(0.8)
                morning.ws_send({"t": "pty_write", "project": project, "data": "\r"})
                return f"terminal:{project}"
        except Exception as e:
            print(f"steward: couldn't reach {project}'s terminal ({e}); posting in the forum", file=sys.stderr)
    body = f"@{agent} {STEWARD} (steward): {text}"
    hud = MGR / "huddle/hud"
    if hud.exists():
        r = subprocess.run([str(hud), "send", "forum"], input=body, capture_output=True, text=True)
        return "forum " + r.stdout.strip()
    import glob
    import urllib.request
    f = (glob.glob(str(Path.home() / ".huddle/forum-*-steward-ash.json")) or [None])[0]
    if not f:
        return "not delivered (no forum token)"
    j = json.load(open(f))
    req = urllib.request.Request(f"https://huddle.xn--nb-lkaa.org/{j['code']}/send", data=body.encode(),
                                 headers={"Authorization": "Bearer " + j["token"], "User-Agent": "steward/1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return "forum " + r.read().decode()


def status_lines(add=None, remove_id=None):
    """Add or remove a steward question in mgr's status file (shown on the project tree)."""
    try:
        t = STATUS.read_text()
    except OSError:
        return
    lines = t.splitlines()
    if remove_id:
        lines = [l for l in lines if f"(steward {remove_id})" not in l]
    if add:
        try:
            i = next(n for n, l in enumerate(lines) if l.strip().lower().startswith("## questions for ash"))
            lines.insert(i + 1, add)
        except StopIteration:
            lines += ["", "## Questions for Ash", add]
    STATUS.write_text("\n".join(lines) + "\n")


def main(a):
    if not a or a[0] in ("-h", "--help", "help"):
        print(__doc__)
        return
    cmd = a[0]
    if cmd == "list":
        for r in load()[-int(a[1] if len(a) > 1 else 15):]:
            print(f"{r['id']} {r['at']} {r['agent']}: {r['what']} -> {r['decision']}"
                  + (f" ({r['why']})" if r.get("why") else "") + (f" [{', '.join(r['ctx'])}]" if r.get("ctx") else ""))
        return
    if cmd == "answer":
        rid, dec, words = a[1], a[2], " ".join(a[3:])
        assert dec in ("go", "no-go"), "go or no-go"
        recs = load()
        r = next(x for x in recs if x["id"] == rid)
        text = f"[{dec}: {r['what']}]" + (f" Ash: {words}" if words else "")
        r.update(decision=dec, by="ash", ash_words=words, decided=time.strftime("%Y-%m-%d %H:%M"),
                 delivered=deliver(r["agent"], text))
        save(recs)
        status_lines(remove_id=rid)
        print(f"{rid}: {dec} (Ash) delivered to {r['delivered']}")
        return
    if cmd not in ("go", "no-go", "escalate"):
        sys.exit("steward: go | no-go | escalate | answer | list  (steward --help)")
    agent, what = a[1], a[2]
    opts, ctx, k = {}, [], 3
    while k < len(a):
        if a[k] == "--ctx":
            ctx.append(a[k + 1]); k += 2
        elif a[k] in ("--why", "--recommend"):
            opts[a[k][2:]] = a[k + 1]; k += 2
        elif a[k] in ("--urgent", "--forum"):
            opts[a[k][2:]] = True; k += 1
        else:
            sys.exit(f"steward: unknown option {a[k]}")
    if agent in ("mgr", "mgr-ash", "steward", "steward-ash") and (agent.startswith("mgr") == (STEWARD == "mgr-ash")):
        sys.exit("steward: a steward's own requests go to Ash (a steward never approves itself)")
    if cmd == "no-go" and not opts.get("why"):
        sys.exit("steward: a no-go needs --why")
    rid = time.strftime("%Y%m%d-%H%M%S")
    rec = {"id": rid, "at": time.strftime("%Y-%m-%d %H:%M"), "steward": STEWARD, "agent": agent, "what": what,
           "decision": cmd if cmd != "escalate" else "escalated", "why": opts.get("why", ""), "ctx": ctx}
    if cmd == "go":
        rec["delivered"] = deliver(agent, f"[go: {what}]" + (f" (steward: {opts['why']})" if opts.get("why") else ""),
                                   opts.get("forum"))
    elif cmd == "no-go":
        rec["delivered"] = deliver(agent, f"[no-go: {what} — {opts['why']}]", opts.get("forum"))
    else:
        rec["urgent"] = bool(opts.get("urgent"))
        rec["recommend"] = opts.get("recommend", "")
        status_lines(add=f"- {project_of(agent)} asks: {what}"
                     + (f" (I'd say {rec['recommend']})" if rec["recommend"] else "") + f" (steward {rid})")
        rec["delivered"] = "project tree"
        if rec["urgent"]:
            msg = f"{agent} needs your go: {what}" + (f" (steward says {rec['recommend']})" if rec["recommend"] else "")
            r = subprocess.run(["alert-ash", "--from", "mgr", msg[:390]], capture_output=True, text=True)
            rec["delivered"] += " + whatsapp" + ("" if r.returncode == 0 else f" (failed: {r.stderr.strip()[:100]})")
        deliver(agent, f"[steward: passed to Ash — {what}. Carry on with other work; you'll get [go] or [no-go] back.]",
                opts.get("forum"))
    recs = load()
    recs.append(rec)
    save(recs)
    print(f"{rid}: {rec['decision']} -> {rec['delivered']}")


if __name__ == "__main__":
    main(sys.argv[1:])
