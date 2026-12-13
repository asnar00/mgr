#!/usr/bin/env python3
"""Keep each mobile agent's twin current on the other machine (see ~/projects/mobile-agents.md).

For every agent in agents.json that runs on this machine ("on"), every PERIOD seconds,
one way, from here to there, with rsync over ssh:
  - the project folder, .git included, to its twin folder (--delete, so the twin
    mirrors it). Left out: EXCLUDE below, the agent's "nosync", and the project's own
    .mgr/nosync (one path per line, relative to the project). Links are copied as
    links, never followed.
  - its Claude conversation and memory, ~/.claude/projects/<folder>/, into the other
    machine's folder for the twin's path (no --delete: the other side's history stays).
  - its huddle token files, ~/.huddle/*-<moniker>.json.
Nothing else is ever sent. A twin on the mini must be under ~/mirror/ (never a
folder a site is served from); one that isn't is refused.

State per agent goes to ~/.miso/mobile/<agent>.json ({last_ok, behind_s, error}) and,
when misod takes it, to the project's `place` (GET /project_set?name=P&place=...).

  twin.py           run forever (launchd org.mgr.twin)
  twin.py --once    one pass, printing what it did
  twin.py --check   show the plan without sending anything
Standard library only. The mini's address is read from ~/.local/bin/mini at run time.
"""
import json, os, re, subprocess, sys, time, urllib.parse, urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path.home()
PERIOD = 10
EXCLUDE = ['node_modules/', '.build/', 'build/', 'DerivedData/', 'dist/', '__pycache__/',
           '.DS_Store', '*.pyc', '.venv/', 'venv/', '.git/fsmonitor--daemon/']
STATE = HOME / '.miso' / 'mobile'
_remote_home = {}


def this_host():
    # The laptop is the machine with the `mini` script (which holds the mini's address).
    return 'laptop' if (HOME / '.local/bin/mini').exists() else 'mini'


def mini_dest():
    txt = (HOME / '.local/bin/mini').read_text()
    m = re.search(r'^MINI=(\S+)', txt, re.M)
    return m.group(1).strip('"\'')


def ssh_target(host):
    if host == 'mini':
        return mini_dest()
    raise SystemExit('twin.py: from the mini to the laptop is not set up yet')


def remote_home(target):
    if target not in _remote_home:
        _remote_home[target] = subprocess.run(['ssh', '-o', 'BatchMode=yes', target, 'echo $HOME'],
                                              capture_output=True, text=True, timeout=30,
                                              check=True).stdout.strip()
    return _remote_home[target]


def claude_folder(path):
    # Claude Code names a project's folder after its absolute path, every
    # character other than a letter or digit becoming '-'.
    return re.sub(r'[^A-Za-z0-9]', '-', str(path))


def expand(p, home):
    return str(p).replace('~', str(home), 1) if str(p).startswith('~') else str(p)


def plan(name, a, here):
    there = 'mini' if here == 'laptop' else 'laptop'
    target = ssh_target(there)
    rhome = remote_home(target)
    src = Path(expand(a[here], HOME))
    dst = expand(a[there], rhome)
    if there == 'mini' and not dst.startswith(rhome + '/mirror/'):
        raise ValueError(f'{name}: twin {dst} is not under ~/mirror/ on the mini; refused')
    excl = list(EXCLUDE) + list(a.get('nosync', []))
    ns = src / '.mgr' / 'nosync'
    if ns.exists():
        excl += [l.strip() for l in ns.read_text().splitlines() if l.strip() and not l.startswith('#')]
    moniker = a.get('moniker', f'{name}-ash')
    tokens = sorted(str(p) for p in (HOME / '.huddle').glob(f'*-{moniker}.json'))
    return dict(there=there, target=target, src=src, dst=dst, excl=excl, tokens=tokens,
                csrc=HOME / '.claude/projects' / claude_folder(src),
                cdst=f'{rhome}/.claude/projects/{claude_folder(dst)}')


def rsync(args, dry=False):
    cmd = ['rsync', '-a', '-e', 'ssh -o BatchMode=yes -o ConnectTimeout=10'] + (['-n', '-v'] if dry else []) + args
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise RuntimeError(f'rsync {r.returncode}: {r.stderr.strip()[-300:]}')
    return r.stdout


def sync(name, a, here, dry=False, verbose=False):
    p = plan(name, a, here)
    t = p['target']
    if verbose:
        print(f"{name}: {p['src']} -> {p['there']}:{p['dst']}  (left out: {', '.join(p['excl'])})")
    subprocess.run(['ssh', '-o', 'BatchMode=yes', t,
                    f"mkdir -p '{p['dst']}' '{p['cdst']}' ~/.huddle && chmod 700 ~/.huddle '{p['cdst']}'"],
                   check=True, capture_output=True, timeout=30)
    out = rsync(['--delete'] + [f'--exclude={e}' for e in p['excl']] + [f"{p['src']}/", f"{t}:{p['dst']}/"], dry)
    if p['csrc'].is_dir():
        out += rsync([f"{p['csrc']}/", f"{t}:{p['cdst']}/"], dry)
    if p['tokens']:
        out += rsync(p['tokens'] + [f'{t}:.huddle/'], dry)
    if verbose and out.strip():
        print(out.rstrip())


def write_state(name, here, a, ok, err=None):
    STATE.mkdir(parents=True, exist_ok=True)
    f = STATE / f'{name}.json'
    old = json.loads(f.read_text()) if f.exists() else {}
    now = time.time()
    last_ok = now if ok else old.get('last_ok')
    st = dict(on=here, twin='mini' if here == 'laptop' else 'laptop', last_ok=last_ok,
              behind_s=None if last_ok is None else round(now - last_ok), error=err)
    f.write_text(json.dumps(st))
    place = {'on': here, 'moving': None, 'twin': {'on': st['twin'], 'behind_s': st['behind_s']}}
    try:
        q = urllib.parse.urlencode({'name': a.get('project', name), 'place': json.dumps(place)})
        urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get("MISO_PORT", "8720")}/project_set?{q}', timeout=3)
    except Exception:
        pass  # misod may not take `place` yet, or may be down


def load():
    return json.loads((HERE / 'agents.json').read_text())


def main():
    here = this_host()
    args = sys.argv[1:]
    once = '--once' in args or '--check' in args
    while True:
        for name, a in load().items():
            if a.get('on') != here:
                continue
            try:
                sync(name, a, here, dry='--check' in args, verbose=once)
                if '--check' not in args:
                    write_state(name, here, a, True)
            except Exception as e:
                print(time.strftime('%F %T'), name, 'failed:', e, flush=True)
                if '--check' not in args:
                    write_state(name, here, a, False, str(e)[:300])
        if once:
            return
        time.sleep(PERIOD)


if __name__ == '__main__':
    main()
