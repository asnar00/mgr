#!/usr/bin/env python3
"""sync-section: copy one section ("## Heading" up to the next "## ") of Ash's global notes from the
laptop's ~/.claude/CLAUDE.md into the mini's, replacing it there, or inserting it before BEFORE if the
mini has no such section yet. The two files differ elsewhere, so they're never copied whole.

  sync-section.py "Standing goes" ["Never rm on a variable"]

The heading is matched by its start. A backup of the mini's file is kept beside it
(CLAUDE.md.bak-<date>, one per day). Repeated by hand three times on 2026-12-20, hence a script.
"""
import os, subprocess, sys, time

HERE = os.path.dirname(os.path.realpath(__file__))
PUT = os.path.join(HERE, "..", "mini-put.sh")
MINI = os.path.expanduser("~/.local/bin/mini")


def section(text, head):
    lines = text.splitlines(keepends=True)
    start = next((i for i, l in enumerate(lines) if l.startswith("## " + head)), None)
    if start is None:
        return None
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "".join(lines[start:end])


def main():
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__.strip())
    head = sys.argv[1]
    before = sys.argv[2] if len(sys.argv) == 3 else "Never rm on a variable"
    s = section(open(os.path.expanduser("~/.claude/CLAUDE.md")).read(), head)
    if s is None:
        sys.exit(f"no '## {head}' section in the laptop's notes")
    part = os.path.join(os.environ.get("TMPDIR", "/tmp"), "sync-section.part")
    with open(part, "w") as f:
        f.write(s)
    subprocess.run([PUT, part, ".claude"], check=True)
    remote = f'''
import os, shutil
p = os.path.expanduser("~/.claude/CLAUDE.md"); t = open(p).read()
s = open(os.path.expanduser("~/.claude/sync-section.part")).read()
head = {head!r}; before = {before!r}
bak = p + ".bak-{time.strftime('%Y%m%d')}"
if not os.path.exists(bak): shutil.copy(p, bak)
lines = t.splitlines(keepends=True)
st = next((i for i, l in enumerate(lines) if l.startswith("## " + head)), None)
if st is not None:
    en = next((i for i in range(st + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    t = "".join(lines[:st]) + s + "".join(lines[en:]); how = "replaced"
else:
    a = "## " + before
    assert a in t, "no anchor " + a
    t = t.replace(a, s + a, 1); how = "inserted"
open(p, "w").write(t); print("mini:", how, "'## " + head + "'")
'''
    # ssh joins arguments into one shell line, so the script travels as a file, never as -c text
    rs = os.path.join(os.environ.get("TMPDIR", "/tmp"), "sync-section-run.py")
    with open(rs, "w") as f:
        f.write(remote)
    subprocess.run([PUT, rs, ".claude"], check=True)
    r = subprocess.run([MINI, "python3", ".claude/sync-section-run.py"], capture_output=True, text=True)
    print((r.stdout + r.stderr).replace("Pseudo-terminal will not be allocated because stdin is not a terminal.\n", "").strip())
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
