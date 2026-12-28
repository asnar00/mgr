"""Sign-in for the hops phone app, through the nøøb.org sign-in service (id, on the mini).

The way every site there does it (read from ~/id/src/server.js and ~/id/pretend/server.js, 2026-12-28):
  1. someone not signed in is sent to  ID_URL/authorize?service=hops&return=<our /auth/back>&state=<random>,
     with the same random value left in a short-lived cookie;
  2. id signs them in (it is a closed service: only someone id has granted "hops" gets any further) and sends
     them back to /auth/back?ticket=…&state=…;
  3. we check the state against the cookie, then swap the one-use ticket at  POST ID_API/api/ticket  with our
     service key (~/.secrets/id-hops-key, never in the repo) for {person, grants};
  4. we set our own cookie. id's cookie is never ours to read.

Two locks, since the cards can open pages on Ash's laptop and answer for him:
  - id's: no live grant for "hops", no session;
  - ours: the first person to sign in is written to ~/hops-phone/owner, and from then on only that person's id
    is let in, whatever grants are added later. To change the owner, empty that file by hand on the mini.

Sessions are kept as hashes in ~/hops-phone/sessions.json and last SESSION_DAYS; signing out removes one.
Standard library only.
"""
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HOME = Path(os.environ.get("HOPS_HOME") or Path.home() / "hops-phone")
ID_URL = os.environ.get("HOPS_ID_URL") or "https://id.xn--nb-lkaa.org"      # where the phone's browser goes
ID_API = os.environ.get("HOPS_ID_API") or "http://127.0.0.1:8105"           # where this server calls, on the mini
KEY_FILE = Path(os.environ.get("HOPS_ID_KEY_FILE") or Path.home() / ".secrets" / "id-hops-key")
ORIGIN = os.environ.get("HOPS_ORIGIN") or "https://miso.xn--nb-lkaa.org"
SERVICE = "hops"
SECURE = ORIGIN.startswith("https:")
COOKIE = "__Host-hops" if SECURE else "hops"
STATE_COOKIE = "__Host-hops-state" if SECURE else "hops-state"
SESSION_DAYS = 180
SESSIONS = HOME / "sessions.json"
OWNER = HOME / "owner"


def _sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def _cookies(h):
    out = {}
    for part in (h.headers.get("Cookie") or "").split(";"):
        k, sep, v = part.partition("=")
        if sep:
            out[k.strip()] = v.strip()
    return out


def cookie(name, value, age):
    return ("Set-Cookie", f"{name}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={int(age)}"
            + ("; Secure" if SECURE else ""))


def _sessions():
    try:
        return json.loads(SESSIONS.read_text())
    except (OSError, ValueError):
        return {}


def _save(s):
    tmp = SESSIONS.with_suffix(".tmp")
    tmp.write_text(json.dumps(s))
    os.chmod(tmp, 0o600)
    os.replace(tmp, SESSIONS)


def _owner():
    try:
        return OWNER.read_text().strip()
    except OSError:
        return ""


def who(h):
    """The signed-in person's name, or None."""
    t = _cookies(h).get(COOKIE)
    if not t:
        return None
    s = _sessions().get(_sha(t))
    if not s or s.get("until", 0) < time.time():
        return None
    own = _owner()
    if not own or not hmac.compare_digest(str(s.get("person", "")), own):
        return None
    return s.get("name") or "ash"


def start():
    """(where to send the browser, the header that remembers the state)."""
    state = secrets.token_urlsafe(24)
    q = urllib.parse.urlencode({"service": SERVICE, "return": ORIGIN + "/auth/back", "state": state})
    return f"{ID_URL}/authorize?{q}", cookie(STATE_COOKIE, state, 600)


def back(h):
    """/auth/back: returns (ok, headers, message). On ok the headers carry the new session cookie."""
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(h.path).query)
    state = _cookies(h).get(STATE_COOKIE) or ""
    clear = cookie(STATE_COOKIE, "", 0)
    if not state or not hmac.compare_digest(state, (q.get("state") or [""])[0]):
        return False, [clear], "That sign-in had gone stale."
    try:
        key = KEY_FILE.read_text().strip()
    except OSError:
        return False, [clear], "Sign-in isn't set up yet (no service key)."
    req = urllib.request.Request(ID_API + "/api/ticket", method="POST",
                                 data=json.dumps({"ticket": (q.get("ticket") or [""])[0]}).encode(),
                                 headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            j = json.loads(r.read())
    except (urllib.error.URLError, ValueError, OSError):
        return False, [clear], "The sign-in service refused that ticket."
    person = j.get("person") or {}
    pid = str(person.get("id") or "")
    now = time.time()
    live = [g for g in (j.get("grants") or []) if not g.get("until") or _epoch(g["until"]) > now]
    if not pid or not live:
        return False, [clear], "This page is Ash's alone."
    own = _owner()
    if not own:                                   # the first person in becomes the owner, for good
        HOME.mkdir(parents=True, exist_ok=True)
        OWNER.write_text(pid + "\n")
        os.chmod(OWNER, 0o600)
    elif not hmac.compare_digest(own, pid):
        return False, [clear], "This page is Ash's alone."
    token = secrets.token_urlsafe(32)
    s = {k: v for k, v in _sessions().items() if v.get("until", 0) > now}
    s[_sha(token)] = {"person": pid, "name": person.get("name") or "ash", "made": now,
                      "until": now + SESSION_DAYS * 86400}
    _save(s)
    return True, [clear, cookie(COOKIE, token, SESSION_DAYS * 86400)], "signed in"


def out(h):
    """Sign this phone out: forget its session."""
    t = _cookies(h).get(COOKIE)
    if t:
        s = _sessions()
        if s.pop(_sha(t), None):
            _save(s)
    return [cookie(COOKIE, "", 0)]


def _epoch(v):
    """A grant's `until`: seconds, milliseconds or an ISO time."""
    if isinstance(v, (int, float)):
        return v / 1000 if v > 1e11 else v
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0
