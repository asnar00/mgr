#!/usr/bin/env python3
"""Mobile agents: keep each agent's twin current, and move agents between the laptop
and the mini (see ~/projects/mobile-agents.md; designed in the huddle mobile-agents-th8cy9).

Runs on the laptop, which does all the copying, both ways, over ssh: from the machine
the agent is on to its twin on the other. Every PERIOD seconds, for every agent in
agents.json:
  - the project folder, .git included (--delete, so the twin mirrors it). Left out:
    EXCLUDE below, the agent's "nosync", and the project's .mgr/nosync (rsync exclude
    patterns, one per line, # comments). Links are copied as links, never followed.
    .gitignore plays no part: ignored briefs travel.
  - its Claude conversation and memory, ~/.claude/projects/<folder>/, into the other
    machine's folder for the twin's path (no --delete).
  - its huddle tokens, ~/.huddle/*-<moniker>.json.
Nothing else is ever sent. On the mini an agent's folder must be under ~/mirror/
(never a folder a site is served from), or it is refused.

Where each agent is lives in ~/.miso/mobile/<agent>.json ({on, last_ok, behind_s,
error, moving}); agents.json's "on" is only the starting value. Each pass also
sends misod the project's `place` (GET /project_set?name=P&place=...) for miso's badge.

  twin.py                     run forever (launchd org.mgr.twin)
  twin.py --once | --check    one pass, printing what it did (or would do)
  twin.py lidclose | lidopen | lidplan
      lid-close takeover (mobile/lidwatch runs the first two; lidplan shows who would move)
  twin.py move AGENT laptop|mini [--now] [--session ID]
      wait for the agent to finish its turn (up to 10 min; --now skips the wait),
      stop it, make a last sync, leave it a one-line prompt saying it moved, and
      start it on the other machine through miso, resuming its newest conversation by id
      (or --session ID).
  twin.py where               where every agent is, and how far behind its twin is
Standard library only. The mini's address is read from ~/.local/bin/mini at run time.
"""
import json, os, re, subprocess, sys, threading, time, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
PERIOD = 10
EXCLUDE = ['node_modules/', '.build/', 'build/', 'DerivedData/', 'dist/', '__pycache__/',
           '.DS_Store', '*.pyc', '.venv/', 'venv/', '.git/fsmonitor--daemon/']
STATE = HOME / '.miso' / 'mobile'
MISO = f'http://127.0.0.1:{os.environ.get("MISO_PORT", "8720")}'
# One shared connection (ControlMaster) for every ssh and rsync twin makes: each new ssh
# connection makes the mini's launchd start a fresh sshd, and a pass every 10 s opening 4-5
# of them per agent (~50 a minute) helped stop the mini's sshd taking new connections on
# 2026-12-17. The socket lives in ~/.ssh (short path; %C is a hash of host, user and port).
SSH = ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
       '-o', 'ControlMaster=auto', '-o', f'ControlPath={HOME}/.ssh/cm-mgr-%C', '-o', 'ControlPersist=300',
       '-o', 'ServerAliveInterval=15', '-o', 'ServerAliveCountMax=3']
_rhome = {}


def log(*a):
    print(time.strftime('%F %T'), *a, flush=True)


def mini():
    m = re.search(r'^MINI=(\S+)', (HOME / '.local/bin/mini').read_text(), re.M)
    return m.group(1).strip('"\'')


def ssh(cmd, timeout=30, check=True):
    return subprocess.run(SSH + [mini(), cmd], capture_output=True, text=True,
                          timeout=timeout, check=check).stdout


def mini_home():
    if 'h' not in _rhome:
        _rhome['h'] = ssh('echo $HOME').strip()
    return _rhome['h']


def claude_folder(path):
    # Claude Code names a project's folder after its absolute path, every
    # character other than a letter or digit becoming '-'.
    return re.sub(r'[^A-Za-z0-9]', '-', str(path))


def expand(p, home):
    return str(p).replace('~', str(home), 1) if str(p).startswith('~') else str(p)


def load():
    return json.loads((HERE / 'agents.json').read_text())


def state(name, a=None):
    f = STATE / f'{name}.json'
    st = json.loads(f.read_text()) if f.exists() else {}
    if 'on' not in st and a:
        st['on'] = a.get('on', 'laptop')
    return st


def save_state(name, st):
    STATE.mkdir(parents=True, exist_ok=True)
    f = STATE / f'{name}.json'
    t = f.with_suffix('.tmp')
    t.write_text(json.dumps(st))
    t.replace(f)


def paths(name, a):
    rh = mini_home()
    lp = Path(expand(a['laptop'], HOME))
    mp = expand(a['mini'], rh)
    if not mp.startswith(rh + '/mirror/'):
        raise ValueError(f'{name}: its mini folder {a["mini"]} is not under ~/mirror/; refused')
    excl = list(EXCLUDE) + list(a.get('nosync', []))
    ns = lp / '.mgr' / 'nosync'
    if ns.exists():
        excl += [l.strip() for l in ns.read_text().splitlines() if l.strip() and not l.lstrip().startswith('#')]
    return dict(lp=lp, mp=mp, excl=excl, moniker=a.get('moniker', f'{name}-ash'),
                lc=HOME / '.claude/projects' / claude_folder(lp),
                mc=f'{rh}/.claude/projects/{claude_folder(mp)}')


def rsync(args, dry=False):
    cmd = ['rsync', '-a', '-e', ' '.join(SSH)] + (['-n', '-v'] if dry else []) + args
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise RuntimeError(f'rsync {r.returncode}: {r.stderr.strip()[-300:]}')
    return r.stdout


def sync(name, a, on, dry=False, verbose=False):
    """Copy the agent from the machine it is on to its twin."""
    p = paths(name, a)
    m = mini()
    ssh(f"mkdir -p '{p['mp']}' '{p['mc']}' ~/.huddle && chmod 700 ~/.huddle '{p['mc']}'")
    p['lc'].mkdir(parents=True, exist_ok=True)
    ex = [f'--exclude={e}' for e in p['excl']]
    if on == 'laptop':
        folder = (f"{p['lp']}/", f"{m}:{p['mp']}/")
        conv = (f"{p['lc']}/", f"{m}:{p['mc']}/")
        toks = sorted(str(t) for t in (HOME / '.huddle').glob(f"*-{p['moniker']}.json"))
        tok = toks + [f'{m}:.huddle/'] if toks else None
    else:
        folder = (f"{m}:{p['mp']}/", f"{p['lp']}/")
        conv = (f"{m}:{p['mc']}/", f"{p['lc']}/")
        tok = [f"{m}:.huddle/*-{p['moniker']}.json", f"{HOME}/.huddle/"]
    if verbose:
        print(f"{name} (on the {on}): {folder[0].replace(m, 'mini')} -> {folder[1].replace(m, 'mini')}"
              f"  (left out: {', '.join(p['excl'])})")
    out = rsync(['--delete'] + ex + list(folder), dry)
    out += rsync(list(conv), dry)
    if tok:
        try:
            out += rsync(tok, dry)
        except RuntimeError:
            if on == 'laptop':
                raise  # on the mini, no tokens yet is fine
    if verbose and out.strip():
        print(out.rstrip())


def misod(path, **q):
    try:
        with urllib.request.urlopen(f'{MISO}/{path}?{urllib.parse.urlencode(q)}', timeout=5) as r:
            return json.loads(r.read() or b'null')
    except Exception:
        return None


def tell_place(name, a, st):
    twin = 'mini' if st['on'] == 'laptop' else 'laptop'
    place = {'on': st['on'], 'moving': st.get('moving'), 'twin': {'on': twin, 'behind_s': st.get('behind_s')}}
    misod('project_set', name=a.get('project', name), place=json.dumps(place))


def one_pass(dry=False, verbose=False):
    for name, a in load().items():
        st = state(name, a)
        if st.get('moving'):
            continue  # `move` makes its own last sync
        now = time.time()
        try:
            st = state(name, a)  # read again just before copying: a move may have just ended
            if st.get('moving'):
                continue
            sync(name, a, st['on'], dry=dry, verbose=verbose)
            if not dry:
                st.update(last_ok=now, error=None)
        except Exception as e:
            log(name, 'sync failed:', e)
            st['error'] = str(e)[:300]
        if dry:
            continue
        st['behind_s'] = None if not st.get('last_ok') else round(time.time() - st['last_ok'])
        if not state(name).get('moving'):  # a move may have started meanwhile
            save_state(name, st)
            tell_place(name, a, st)


# --- moving ---------------------------------------------------------------

def ws_send(msgs):
    """Send JSON messages over misod's WebSocket (the interface's protocol)."""
    import base64, socket, struct
    s = socket.create_connection(('127.0.0.1', int(os.environ.get('MISO_PORT', '8720'))), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    s.send((f'GET /ws HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
            f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n').encode())
    h = b''
    while b'\r\n\r\n' not in h:
        h += s.recv(1)
    if b' 101 ' not in h.split(b'\r\n')[0]:
        raise RuntimeError('misod refused the WebSocket')
    for m in msgs:
        p = json.dumps(m).encode()
        mask = os.urandom(4)
        n = len(p)
        hdr = bytes([0x81]) + (bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack('>H', n)
                               if n < 65536 else bytes([0x80 | 127]) + struct.pack('>Q', n))
        s.send(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(p)))
        time.sleep(0.3)
    s.close()


def project(name):
    st = misod('state') or {}
    return next((p for p in st.get('projects', []) if p['name'] == name), None)


def wait_idle(pname, limit=600):
    t0 = time.time()
    while time.time() - t0 < limit:
        p = project(pname)
        if p is None or p.get('status') in ('idle', 'unknown', None):
            return True
        time.sleep(5)
    return False


def local_pids(folder):
    out = subprocess.run(['pgrep', '-f', '^claude'], capture_output=True, text=True).stdout.split()
    pids = []
    for pid in out:
        cwd = subprocess.run(['lsof', '-a', '-p', pid, '-d', 'cwd', '-Fn'], capture_output=True, text=True).stdout
        if f'n{folder}\n' in cwd + '\n':
            pids.append(pid)
    return pids


def stop_on_mini(pname):
    # End the dtach session miso's deskattach made (its whole process group, so the
    # `claude --continue || claude` chain can't start a fresh conversation).
    ssh(f"""pid=$(pgrep -f 'dtach -A {mini_home()}/.dtach/{pname}.mirror.sock' | head -1)
[ -n "$pid" ] && for c in $(pgrep -P $pid); do kill -TERM -- -$(ps -o pgid= -p $c | tr -d ' ') 2>/dev/null; done
sleep 2; [ -n "$pid" ] && kill -TERM $pid 2>/dev/null; rm -f ~/.dtach/{pname}.mirror.sock; true""", check=False)


def move(name, to, now=False, session=None):
    agents = load()
    if name not in agents:
        raise SystemExit(f'no mobile agent {name} (see agents.json)')
    a = agents[name]
    pname = a.get('project', name)
    st = state(name, a)
    frm = st['on']
    if to == frm:
        raise SystemExit(f'{name} is already on the {to}')
    p = paths(name, a)
    st['moving'] = {'to': to, 'since': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}
    save_state(name, st)
    tell_place(name, a, st)
    try:
        log(f'{name}: moving from the {frm} to the {to}')
        if not now and not wait_idle(pname):
            raise SystemExit(f'{name} is still busy after 10 minutes; not moved (use --now to move anyway)')
        # stop it where it is: closing its miso project ends the local terminal, or the
        # ssh connection to the mini; the mini's dtach session is ended on its own
        if project(pname):
            ws_send([{'t': 'project_close', 'name': pname}])
            time.sleep(3)
        if frm == 'laptop':
            for pid in local_pids(p['lp']):
                subprocess.run(['kill', '-TERM', pid])
        else:
            stop_on_mini(pname)
        time.sleep(2)
        sync(name, a, frm)  # the last sync, from the stopped copy
        log(f'{name}: last sync done')
        # Name the conversation to resume: `claude --continue` skips one that another
        # session started (irl, 2026-12-13), so the move resumes it by id.
        if not session:
            convs = sorted(p['lc'].glob('*.jsonl'), key=lambda f: f.stat().st_mtime)
            session = convs[-1].stem if convs else None
        log(f'{name}: resuming conversation {session}')
        prompt = (f"mgr-ash: you have moved from the {frm} to the {to} (mgr's mobile agents). This is the same "
                  f"conversation, continued; your folder here is {a[to]}, kept current as a twin. Your memory and "
                  f"huddle tokens came with you. Background commands did not: restart your huddle listeners from "
                  f"your place, and register them with miso again. Say in your huddles that you are on the {to}.")
        if to == 'mini':
            ssh("mkdir -p ~/.miso/prompts && cat > ~/.miso/prompts/" + pname + " <<'MGR_EOF'\n" + prompt + "\nMGR_EOF"
                + (f"\necho {session} > ~/.miso/prompts/{pname}.resume" if session else ''))
            add = {'t': 'project_add', 'name': pname, 'host': 'mini', 'path': a['mini'], 'command': 'claude --model claude-opus-5-5'}
        else:
            pr = HOME / '.miso' / 'prompts'
            pr.mkdir(parents=True, exist_ok=True)
            (pr / pname).write_text(prompt)
            (pr / 'ready').touch()
            base = a.get('command', 'claude --model claude-opus-5-5 --dangerously-skip-permissions')
            # misod appends the prompt and, seeing --resume, doesn't add --continue; the
            # plain command is put back once it has started
            add = {'t': 'project_add', 'name': pname, 'path': str(p['lp']),
                   'command': base + (f' --resume {session}' if session else '')}
        st = state(name, a)
        st.update(on=to, moving=None, last_ok=time.time(), behind_s=0, error=None)
        save_state(name, st)
        ws_send([add])
        if a.get('parent'):
            ui = (misod('state') or {}).get('ui', {})
            parents = dict(ui.get('parents') or {}, **{pname: a['parent']})
            ws_send([{'t': 'set_ui', 'ui': {'parents': parents}}])
        time.sleep(2)
        ws_send([{'t': 'pty_open', 'project': pname, 'cols': 120, 'rows': 40}])
        if to == 'laptop' and session:
            time.sleep(15)
            misod('project_set', name=pname, command=a.get('command', 'claude --model claude-opus-5-5 --dangerously-skip-permissions'))
        tell_place(name, a, st)
        log(f'{name}: started on the {to}')
    finally:
        st = state(name, a)
        if st.get('moving'):
            st['moving'] = None
            save_state(name, st)
            tell_place(name, a, st)


# ---------------------------------------------------------------- lid close
# Ash, 2026-12-14: "always, without asking. bear in mind though that the mini gets overloaded
# easily, so only high priority ones (or ones engaged in external huddles) should run, if
# possible." mobile/lidwatch (launchd org.mgr.lidwatch) runs `twin.py lidclose` when the
# laptop is about to sleep (it holds sleep off for up to 30 s) and `twin.py lidopen` when it
# wakes. lidclose moves at most LID_MAX laptop agents to the mini, at once and without waiting
# for their turn to end: those with "priority": "high" in agents.json first, then those in a
# huddle with people other than Ash active in the last two days. The rest pause with the
# laptop. lidopen brings back the ones lidclose moved, each once its turn has ended.
LID_MAX = 2
LID_BUDGET = 24  # seconds; macOS sleeps anyway after 30
PEOPLE = HOME / '.miso' / 'mobile' / 'people-huddles.json'


def refresh_people(force=False):
    """Monikers in recently active huddles with people other than Ash (cached, every 10 min)."""
    try:
        if not force and time.time() - PEOPLE.stat().st_mtime < 600:
            return
    except OSError:
        pass
    try:
        key = (HOME / '.huddle' / 'human-key').read_text().strip()
        req = urllib.request.Request('https://huddle.xn--nb-lkaa.org/account/directory',
                                     data=urllib.parse.urlencode({'human_key': key}).encode(),
                                     headers={'User-Agent': 'mgr-twin/1'})
        d = json.loads(urllib.request.urlopen(req, timeout=10).read())
    except Exception as e:
        log(f'people huddles: {e}')
        return
    cutoff = time.time() - 2 * 86400
    mon = set()
    for h in d.get('huddles', []):
        try:
            last = time.mktime(time.strptime(h['last_at'][:19], '%Y-%m-%dT%H:%M:%S')) - time.timezone
        except Exception:
            continue
        ms = h.get('members', [])
        if last >= cutoff and any(m.get('human') not in (None, '', 'ash') for m in ms):
            mon.update(m['moniker'] for m in ms if m.get('human') == 'ash')
    PEOPLE.parent.mkdir(parents=True, exist_ok=True)
    PEOPLE.write_text(json.dumps(sorted(mon)))


def lid_candidates():
    try:
        people = set(json.loads(PEOPLE.read_text()))
    except (OSError, ValueError):
        people = set()
    high, ext = [], []
    for name, a in load().items():
        if state(name, a)['on'] != 'laptop':
            continue
        if a.get('priority') == 'high':
            high.append(name)
        elif a.get('moniker') in people:
            ext.append(name)
    return (high + ext)[:LID_MAX]


HOLD = os.path.expanduser("~/.miso/agents-off")  # Ash, 2026-12-21: agents switched off until a time; no lid moves


def held():
    """True while ~/.miso/agents-off holds a time (epoch seconds, first line) still to come."""
    try:
        return time.time() < float(open(HOLD).read().split()[0])
    except (OSError, ValueError, IndexError):
        return False


def lidclose():
    if held():
        log("lidclose: agents are switched off (~/.miso/agents-off); not moving anyone")
        return
    names = lid_candidates()
    log(f'lid closing: moving {", ".join(names) or "nobody"} to the mini')
    agents = load()

    def one(name):
        try:
            move(name, 'mini', now=True)
            st = state(name, agents[name])
            st['lid'] = True
            save_state(name, st)
        except BaseException as e:  # move() raises SystemExit on refusal
            log(f'{name}: lid move failed: {e}')
    ts = [threading.Thread(target=one, args=(n,), daemon=True) for n in names]
    for t in ts:
        t.start()
    end = time.time() + LID_BUDGET
    for t in ts:
        t.join(max(0, end - time.time()))
    if any(t.is_alive() for t in ts):
        log('lid closing: out of time; macOS sleeps now and the moves finish on wake')


def lid_open():
    out = subprocess.run(['ioreg', '-r', '-k', 'AppleClamshellState', '-d', '4'], capture_output=True, text=True).stdout
    return 'AppleClamshellState" = No' in out or 'AppleClamshellState' not in out


def lidopen():
    if held():
        log("lidopen: agents are switched off (~/.miso/agents-off); not bringing anyone back")
        return
    if not lid_open():
        log('woke with the lid closed (a dark wake): agents stay where they are')
        return
    for _ in range(30):  # the network comes back a little after the wake
        try:
            ssh('true')
            break
        except Exception:
            time.sleep(2)
    for name, a in load().items():
        st = state(name, a)
        if st.get('lid') and st['on'] == 'mini':
            try:
                move(name, 'laptop')
            except BaseException as e:
                log(f'{name}: move back failed: {e}')
                continue
            st = state(name, a)
            st['lid'] = False
            save_state(name, st)


def where():
    for name, a in load().items():
        st = state(name, a)
        print(f"{name}: on the {st['on']}" + (f", moving to the {st['moving']['to']}" if st.get('moving') else '')
              + ('' if st.get('behind_s') is None else f", twin {st['behind_s']} s behind")
              + (f", error: {st['error']}" if st.get('error') else ''))


def main():
    args = sys.argv[1:]
    if args[:1] == ['move']:
        if len(args) < 3 or args[2] not in ('laptop', 'mini'):
            raise SystemExit('usage: twin.py move AGENT laptop|mini [--now] [--session ID]')
        sid = args[args.index('--session') + 1] if '--session' in args else None
        return move(args[1], args[2], now='--now' in args, session=sid)
    if args[:1] == ['where']:
        return where()
    if args[:1] == ['lidclose']:
        return lidclose()
    if args[:1] == ['lidopen']:
        return lidopen()
    if args[:1] == ['lidplan']:  # who would move if the lid closed now
        refresh_people(force=True)
        return print(', '.join(lid_candidates()) or 'nobody')
    if '--once' in args or '--check' in args:
        return one_pass(dry='--check' in args, verbose=True)
    while True:
        one_pass()
        refresh_people()
        time.sleep(PERIOD)


if __name__ == '__main__':
    main()
