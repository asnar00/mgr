#!/usr/bin/env python3
"""repeats: find the shell commands each agent keeps typing by hand, as candidates for scripts.
Sleep work's cleanup step 1 (~/projects/sleep-work.md, "Cleanup"; Ash, 2026-12-20: "repeated actions
should result in scripts", done at night). No Claude: it only reads transcripts.

  repeats.py [--days 7] [--min 3] [--top 8] [PROJECT...]   print a markdown report (all projects if none)

It reads ~/.claude/projects/<folder>/*.jsonl (Claude Code transcripts on this machine), takes every Bash
command the agent ran in the last N days, and reduces each to a shape: heredoc bodies, quoted strings,
numbers, paths under /tmp and long hex ids become placeholders, so the same chore with different data
groups together. A shape seen MIN or more times is a candidate. Commands that are already one short word
(ls, git status) are skipped, since a script wouldn't save anything.
"""
import glob, json, os, re, sys, time
from collections import Counter, defaultdict

ROOT = os.path.expanduser("~/.claude/projects")
SKIP = re.compile(r"^(ls|pwd|cd|cat|head|tail|wc|git (status|log|diff)|echo|true|sleep \S+|which \S+)( |$)")


def project_name(folder):
    n = folder
    for p in ("-Users-asnaroo-projects-", "-Users-asnaroo-"):
        if n.startswith(p):
            n = n[len(p):]
    return n or folder


def shape(cmd):
    c = cmd
    c = re.sub(r"<<-?\s*'?(\w+)'?\n.*?\n\1\b", r"<<\1 …", c, flags=re.S)   # heredoc bodies
    c = re.sub(r"'(?:[^'\\]|\\.)*'", "'…'", c)
    c = re.sub(r'"(?:[^"\\]|\\.)*"', '"…"', c)
    c = re.sub(r"/private/tmp/\S+|/tmp/\S+", "TMP", c)
    c = re.sub(r"\b[0-9a-f]{12,}\b", "HEX", c)
    c = re.sub(r"\b\d+(\.\d+)?\b", "N", c)
    c = re.sub(r"[ \t]+", " ", c).strip()
    return c[:300]


def commands(folder, since):
    out = []
    for f in glob.glob(os.path.join(ROOT, folder, "*.jsonl")):
        if os.path.getmtime(f) < since:
            continue
        seen = set()
        for line in open(f, errors="ignore"):
            if '"Bash"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") != "assistant":
                continue
            ts = d.get("timestamp", "")
            try:
                t = time.mktime(time.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S"))
            except Exception:
                continue
            if t < since:
                continue
            for b in d.get("message", {}).get("content", []) or []:
                if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("name") == "Bash":
                    bid = b.get("id")
                    if bid in seen:   # transcripts repeat some entries
                        continue
                    seen.add(bid)
                    cmd = (b.get("input") or {}).get("command", "")
                    if cmd and not SKIP.match(cmd.strip()):
                        out.append((ts[:16], cmd))
    return out


def main():
    a = sys.argv[1:]
    days, mn, top, only = 7, 3, 8, []
    while a:
        x = a.pop(0)
        if x == "--days": days = int(a.pop(0))
        elif x == "--min": mn = int(a.pop(0))
        elif x == "--top": top = int(a.pop(0))
        else: only.append(x)
    since = time.time() - days * 86400
    folders = [os.path.basename(p) for p in glob.glob(os.path.join(ROOT, "*")) if os.path.isdir(p)]
    print(f"# Repeated commands, last {days} days (shapes seen {mn}+ times)\n")
    print(f"Made {time.strftime('%Y-%m-%d %H:%M')} on {os.uname().nodename.split('.')[0]}.\n")
    for folder in sorted(folders):
        name = project_name(folder)
        if only and name not in only:
            continue
        cmds = commands(folder, since)
        if not cmds:
            continue
        groups = defaultdict(list)
        for ts, c in cmds:
            groups[shape(c)].append((ts, c))
        cands = [(s, v) for s, v in groups.items() if len(v) >= mn]
        cands.sort(key=lambda sv: -len(sv[1]))
        if not cands:
            continue
        print(f"## {name}\n\n{len(cmds)} commands; {len(cands)} repeated shapes.\n")
        for s, v in cands[:top]:
            ex = v[-1][1].strip().splitlines()[0][:160]
            print(f"- **{len(v)}×** (last {v[-1][0][5:]}): `{s.splitlines()[0][:160]}`")
            print(f"  - e.g. `{ex}`")
        print()


if __name__ == "__main__":
    main()
