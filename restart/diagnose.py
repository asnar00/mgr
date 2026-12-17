#!/usr/bin/env python3
"""Why did the Mac restart? Reads macOS's diagnostic reports from the last
session (previous boot -> this boot) and writes a short summary.

  python3 diagnose.py            # summarise the session before the current boot
  python3 diagnose.py --print    # also print it

Writes restart/report.md (latest) and appends a line to restart/history.jsonl.
Exit code 0 always; the first line of report.md says "abnormal" or "clean".
Standard library only.
"""

import json
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPORT = HERE / "report.md"
HISTORY = HERE / "history.jsonl"
DIRS = [Path("/Library/Logs/DiagnosticReports"), Path.home() / "Library/Logs/DiagnosticReports"]
STAMP = re.compile(r"(\d{4}-\d{2}-\d{2})-(\d{6})")


def sh(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return ""


def boots():
    """(previous boot, this boot) as datetimes."""
    now = int(re.search(r"sec = (\d+)", sh(["/usr/sbin/sysctl", "-n", "kern.boottime"])).group(1))
    this = datetime.fromtimestamp(now)
    prev = None
    for line in sh(["/usr/bin/last", "reboot"]).splitlines():
        # "Sat  5 Dec 17:05" or "Sat Dec  5 17:05", depending on the locale
        m = (re.search(r"\w{3} +(?P<d>\d+) (?P<b>\w{3}) (?P<t>\d\d:\d\d)$", line.strip())
             or re.search(r"\w{3} (?P<b>\w{3}) +(?P<d>\d+) (?P<t>\d\d:\d\d)$", line.strip()))
        if not m:
            continue
        t = datetime.strptime(f"{this.year} {m['d']} {m['b']} {m['t']}", "%Y %d %b %H:%M")
        if t > this + timedelta(days=1):
            t = t.replace(year=this.year - 1)
        if t < this - timedelta(minutes=2):
            prev = t
            break
    return prev or this - timedelta(days=1), this


def reports(start, end):
    """Diagnostic files stamped between start and end (Retired folders too)."""
    found = []
    for d in DIRS:
        for f in list(d.glob("*")) + list((d / "Retired").glob("*")):
            m = STAMP.search(f.name)
            if not m or not f.is_file():
                continue
            t = datetime.strptime(m.group(1) + m.group(2), "%Y-%m-%d%H%M%S")
            if start <= t <= end:
                found.append((t, f))
    return sorted(found)


def ips_body(f):
    try:
        _head, _, body = f.read_text(errors="replace").partition("\n")
        return json.loads(body)
    except Exception:
        return {}


def text(f, n=4000):
    try:
        return f.read_text(errors="replace")[:n]
    except Exception:
        return ""


def diagnose():
    prev, this = boots()
    files = reports(prev, this + timedelta(minutes=5))
    verdict, causes, timeline = "clean", [], []
    webkit = defaultdict(list)  # responsible app -> times
    windowserver, other = [], Counter()
    for t, f in files:
        name = f.name
        hhmm = t.strftime("%H:%M")
        if name.startswith("ResetCounter") and t >= this - timedelta(minutes=2):
            faults = (re.search(r"Boot faults: (.*)", text(f)) or [None, ""])[1].strip()
            if "wdog" in faults:
                verdict = "abnormal"
                causes.append(f"**Watchdog reset** ({faults}): the system hung and macOS restarted it.")
            elif re.search(r"dblclick|btn|target_off", faults):
                verdict = "abnormal"
                causes.append(f"**Forced restart** ({faults}): the power button was held, usually because the Mac had frozen.")
            elif faults:
                verdict = "abnormal"
                causes.append(f"**Reset** with boot faults `{faults}`.")
        elif name.startswith(("panic-full", "forceReset-full")) and t >= this - timedelta(minutes=2):
            m = re.search(r'panic\((.*?)\)[: ]*([^\\"]*)', text(f, 3000))
            reason = m.group(2).strip() if m else "?"
            verdict = "abnormal"
            if reason == "btn_rst":
                timeline.append((t, "power button held (forced reset)"))
            else:
                causes.append(f"**Kernel panic** at {hhmm}: `{reason[:120]}`.")
        elif name.startswith(("panic-full", "forceReset-full", "ResetCounter")):
            continue  # written just after the previous boot: that restart's records, not this one's
        elif name.startswith("gpuEvent"):
            m = re.search(r'"restart_reason_desc"\s*:\s*"([^"]*)"', text(f, 20000))
            timeline.append((t, f"GPU reset: {m.group(1) if m else 'unknown reason'}"))
        elif "WebKit.GPU" in name:
            b = ips_body(f)
            frames = " ".join((fr.get("symbol") or "") for th in b.get("threads", [])[:40]
                              if th.get("triggered") for fr in th.get("frames", [])[:8])
            webgpu = "WebGPU" in frames
            webkit[b.get("responsibleProc") or "?"].append((t, webgpu))
        elif name.endswith("_resource.diag"):
            continue  # a CPU, wakeups or disk-write budget notice, not a hang or a crash
        elif name.startswith("WindowServer"):
            windowserver.append(t)
        elif name.endswith(".ips"):
            other[re.split(r"[-_]\d{4}-", name)[0]] += 1

    for app, hits in webkit.items():
        n_gpu = sum(w for _t, w in hits)
        timeline.append((hits[0][0], f"WebKit GPU process crashed {len(hits)}× for **{app}**"
                         f" ({n_gpu} in WebGPU), {hits[0][0]:%H:%M}–{hits[-1][0]:%H:%M}"))
    if windowserver:
        timeline.append((windowserver[0], f"WindowServer hung or crashed {len(windowserver)}×, "
                         f"{windowserver[0]:%H:%M}–{windowserver[-1]:%H:%M} (screen frozen)"))
    timeline.sort()

    gpu_apps = sorted(a for a in webkit)
    if verdict == "abnormal" and webkit:
        culprit = (f"Most likely cause: **WebGPU** pages in WebKit ({', '.join(gpu_apps)}) hanging the GPU"
                   + (", which then froze WindowServer" if windowserver else "") + ".")
    elif verdict == "abnormal" and any(re.search(r"GFX|agx", c, re.I) for c in causes):
        culprit = ("Most likely cause: the **GPU driver** itself crashed the kernel (a GFX panic), "
                   "without WebKit reporting a WebGPU crash first.")
    elif verdict == "abnormal":
        culprit = "No GPU crashes recorded before it; cause unclear from the reports."
    else:
        culprit = "A normal restart or shutdown."

    waited = (datetime.now() - this).total_seconds()  # diagnose runs at login, from org.mgr.boot
    lines = [f"{verdict}: restart at {this:%Y-%m-%d %H:%M} (previous boot {prev:%Y-%m-%d %H:%M})", ""]
    if waited > 90:
        lines += [f"Login came {waited / 60:.0f} min after boot (FileVault and login screen), so recovery started then.", ""]
    lines += causes or ["No reset or panic records: a normal restart."]
    lines += ["", culprit, ""]
    if timeline:
        lines += ["Leading up to it:"] + [f"- {t:%H:%M} {what}" for t, what in timeline]
    if other:
        lines += ["", "Other crashes: " + ", ".join(f"{k} ×{v}" for k, v in other.most_common(8))]
    for run in sorted(Path.home().glob("projects/*/.mgr/run.json")):
        # a deliberate test run, written by the project before it starts (see the mac-reboots huddle)
        try:
            r = json.loads(run.read_text())
            t = datetime.fromisoformat(str(r.get("started", "")).replace("Z", "+00:00"))
            if t.tzinfo:
                t = t.astimezone().replace(tzinfo=None)
        except Exception:
            r, t = {}, datetime.fromtimestamp(run.stat().st_mtime)
        if prev <= t <= this:
            settings = ", ".join(f"{k}={v}" for k, v in (r.get("settings") or {}).items())
            lines += ["", f"Deliberate run ({run.parent.parent.name}, started {t:%H:%M:%S}): "
                          f"testing **{r.get('variable', '?')}**; settings: {settings or '?'}; page: {r.get('url', '?')}"]
            beats = run.with_name("run.log")
            if beats.exists():
                tail = [l for l in beats.read_text(errors="replace").splitlines() if l.strip()][-10:]
                last_at = None
                for l in reversed(tail):
                    try:
                        a = datetime.fromisoformat(json.loads(l)["at"].replace("Z", "+00:00")).astimezone().replace(tzinfo=None)
                        last_at = a
                        break
                    except Exception:
                        continue
                if last_at:
                    after = [et for et, _w in timeline if et >= last_at.replace(microsecond=0)]
                    first = min(after) if after else this
                    what = "first crash/reset report" if after else "reboot"
                    lines += [f"Last heartbeat {last_at:%H:%M:%S}; {what} at {first:%H:%M:%S}, "
                              f"{(first - last_at).total_seconds():.0f} s later."]
                lines += ["Last lines of run.log:", "```"] + tail + ["```"]
    lines += ["", "Reports: /Library/Logs/DiagnosticReports and ~/Library/Logs/DiagnosticReports (and their Retired folders)."]
    md = "\n".join(lines) + "\n"
    REPORT.write_text(md)
    with HISTORY.open("a") as h:
        h.write(json.dumps({"boot": this.isoformat(), "prev": prev.isoformat(), "verdict": verdict,
                            "causes": causes, "webkit_gpu": {a: len(v) for a, v in webkit.items()},
                            "windowserver": len(windowserver)}) + "\n")
    return verdict, md


if __name__ == "__main__":
    verdict, md = diagnose()
    if "--print" in sys.argv:
        print(md)
    else:
        print(verdict)
