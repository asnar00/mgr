#!/usr/bin/env python3
"""Hop cards on Ash's phone (Ash, 2026-12-28: "a scrolly list of 'hop cards', when I hit 'show me', the tabs open
on the laptop. Just a PWA or webpage I can look at, that can give me alerts"; "a dedicated web app on my phone
(protect it with a login). That way we don't need to pay the overhead of the whatsapp bridge").

Runs on the mini (launchd org.mgr.hops, 127.0.0.1:8095, behind the doorman as miso.nøøb.org). It holds no truth of
its own: the laptop's phone/sync.py sends it the cards (finished hops that wait on Ash, from the hops feed) and
collects what he pressed; nothing ever connects in to the laptop.

  the phone (signed in)   GET /            the page (a home-screen web app)
                          GET /api/cards   the cards, and when the laptop last spoke
                          POST /api/act    {kind: "verdict", project, id, goal, verdict: ok|no, note}
                                           {kind: "show", url}       open the demo in a tab on the laptop
                          POST /api/subscribe   this phone's push subscription (alerts)
  the laptop (its key)    POST /sync       {cards: […]} -> {actions: […]}; held up to 25 s for an action, so a
                                           press on the phone reaches the laptop at once

Sign-in: who(handler) says whether a request is Ash's (see AUTH below). The laptop's key is ~/.secrets/hops-key
(made by install.sh, the same file on both machines), sent as the X-Hops-Key header.
Alerts are Web Push (RFC 8291, 8292) with the mini's `cryptography` module: one per new card, a burst sent as one.
State in ~/hops-phone/ (cards.json, actions.json, subs.json, vapid.pem). Standard library otherwise.
"""
import base64, hashlib, hmac, json, os, struct, sys, threading, time, urllib.parse, urllib.request, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOME = Path(os.environ.get("HOPS_HOME") or Path.home() / "hops-phone")
PORT = int(os.environ.get("HOPS_PORT") or 8095)
ORIGIN = os.environ.get("HOPS_ORIGIN") or "https://miso.xn--nb-lkaa.org"
KEYFILE = Path(os.environ.get("HOPS_KEY") or Path.home() / ".secrets/hops-key")
HOME.mkdir(parents=True, exist_ok=True)
LOCK = threading.Condition()


def log(*a):
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def load(name, default):
    try:
        return json.loads((HOME / name).read_text())
    except (OSError, ValueError):
        return default


def save(name, value):
    tmp = HOME / (name + ".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False))
    os.replace(tmp, HOME / name)


STATE = {"cards": load("cards.json", []), "actions": load("actions.json", []), "subs": load("subs.json", []),
         "seen": 0.0, "known": set(c["key"] for c in load("cards.json", []))}

# ---- sign-in -------------------------------------------------------------------------------------------------
# AUTH says how a phone request is known to be Ash's. "id": our own session cookie, given after the nøøb.org sign-in service
# (id-ash's) vouches for him: auth_id.py. "dev": only for trying it on the laptop, never on the mini.
AUTH = os.environ.get("HOPS_AUTH") or "id"


def who(h):
    if AUTH == "dev" and h.client_address[0] == "127.0.0.1" and not h.headers.get("X-Forwarded-For"):
        return "ash (dev)"
    if AUTH == "id":
        try:
            import auth_id
            return auth_id.who(h)
        except Exception as e:
            log("sign-in check failed:", e)
    return None


def laptop(h):
    try:
        key = KEYFILE.read_text().strip()
    except OSError:
        return False
    return bool(key) and hmac.compare_digest(h.headers.get("X-Hops-Key", ""), key)


# ---- alerts: Web Push ----------------------------------------------------------------------------------------
def b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def vapid():
    """(private key, public key as the 65 raw bytes). Made once, kept in ~/hops-phone/vapid.pem (600)."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    f = HOME / "vapid.pem"
    if f.exists():
        priv = serialization.load_pem_private_key(f.read_bytes(), None)
    else:
        priv = ec.generate_private_key(ec.SECP256R1())
        f.touch(mode=0o600)
        f.write_bytes(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    pub = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return priv, pub


def vapid_public():
    try:
        return b64u(vapid()[1])
    except Exception as e:   # no `cryptography` here (the laptop, when trying it): the page works, alerts don't
        return ""


def push_one(sub, payload):
    """Send one encrypted push (aes128gcm). Returns the push service's status; 404 or 410 means the phone is gone."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec, utils
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    priv, pub = vapid()
    ua_pub, auth = unb64u(sub["keys"]["p256dh"]), unb64u(sub["keys"]["auth"])
    eph = ec.generate_private_key(ec.SECP256R1())
    eph_pub = eph.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    secret = eph.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    ikm = HKDF(hashes.SHA256(), 32, auth, b"WebPush: info\0" + ua_pub + eph_pub).derive(secret)
    salt = os.urandom(16)
    cek = HKDF(hashes.SHA256(), 16, salt, b"Content-Encoding: aes128gcm\0").derive(ikm)
    nonce = HKDF(hashes.SHA256(), 12, salt, b"Content-Encoding: nonce\0").derive(ikm)
    body = salt + struct.pack(">IB", 4096, len(eph_pub)) + eph_pub + AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    u = urllib.parse.urlsplit(sub["endpoint"])
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    claims = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 6 * 3600, "sub": ORIGIN}).encode())
    r, s = utils.decode_dss_signature(priv.sign(f"{head}.{claims}".encode(), ec.ECDSA(hashes.SHA256())))
    jwt = f"{head}.{claims}.{b64u(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"
    req = urllib.request.Request(sub["endpoint"], data=body, method="POST", headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": "3600", "Urgency": "normal",
        "Authorization": f"vapid t={jwt}, k={b64u(pub)}"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status
    except urllib.error.HTTPError as e:
        return e.code


def alert(new):
    """One alert for the cards that just arrived (a burst is one alert)."""
    if not new or not STATE["subs"]:
        return
    title = f"{new[0]['project']}: to verify" if len(new) == 1 else f"{len(new)} hops to verify"
    text = new[0]["goal"] if len(new) == 1 else "; ".join(f"{c['project']}: {c['goal']}" for c in new)[:180]
    payload = json.dumps({"title": title, "body": text[:180], "n": len(STATE["cards"])}, ensure_ascii=False).encode()
    keep = []
    for sub in STATE["subs"]:
        try:
            st = push_one(sub, payload)
        except Exception as e:
            st = f"error: {e}"
        log("alert ->", urllib.parse.urlsplit(sub["endpoint"]).netloc, st)
        if st not in (404, 410):
            keep.append(sub)
    if len(keep) != len(STATE["subs"]):
        STATE["subs"] = keep
        save("subs.json", keep)


# ---- the icon (made here, so no image file to carry) ----------------------------------------------------------
def png(size):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    rows, c, r = [], size / 2, size * 0.26
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            row += bytes((95, 191, 107)) if (x - c) ** 2 + (y - c) ** 2 < r * r else bytes((20, 20, 20))
        rows.append(bytes(row))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)) + \
        chunk(b"IDAT", zlib.compress(b"".join(rows), 9)) + chunk(b"IEND", b"")


ICONS = {180: png(180), 512: png(512)}
MANIFEST = {"name": "miso hops", "short_name": "hops", "start_url": "/", "scope": "/", "display": "standalone",
            "background_color": "#141414", "theme_color": "#141414",
            "icons": [{"src": "/icon-180.png", "sizes": "180x180", "type": "image/png"},
                      {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png"}]}


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def out(self, code, body, ctype="application/json; charset=utf-8", extra=()):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def body(self, limit=400_000):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("too big")
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/health":
            return self.out(200, {"ok": True, "cards": len(STATE["cards"]), "laptop_seen": STATE["seen"]})
        if path == "/manifest.json":
            return self.out(200, MANIFEST, "application/manifest+json")
        if path in ("/icon-180.png", "/icon-512.png", "/apple-touch-icon.png"):
            return self.out(200, ICONS[512 if "512" in path else 180], "image/png")
        if path == "/sw.js":
            return self.out(200, (HERE / "sw.js").read_bytes(), "text/javascript; charset=utf-8")
        if AUTH == "id" and path in ("/auth/back", "/auth/out"):
            import auth_id
            if path == "/auth/out":
                return self.out(302, b"", extra=[("Location", "/signed-out")] + auth_id.out(self))
            ok, headers, msg = auth_id.back(self)
            log("sign-in:", msg)
            if ok:
                return self.out(302, b"", extra=[("Location", "/")] + headers)
            return self.out(403, (msg + " Open the page again to retry.").encode(), "text/plain; charset=utf-8", headers)
        if path == "/signed-out":
            return self.out(200, b"Signed out.", "text/plain; charset=utf-8")
        me = who(self)
        if path == "/":
            if not me:
                if AUTH != "id":
                    return self.out(401, b"Not signed in.", "text/plain; charset=utf-8")
                import auth_id
                where, remember = auth_id.start()
                return self.out(302, b"", extra=[("Location", where), remember])
            return self.out(200, (HERE / "app.html").read_bytes(), "text/html; charset=utf-8", [
                ("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline' 'self'")])
        if not me:
            return self.out(401, {"error": "not signed in"})
        if path == "/api/cards":
            with LOCK:
                return self.out(200, {"cards": STATE["cards"], "laptop_seen": STATE["seen"], "now": time.time(),
                                      "pending": len(STATE["actions"]), "vapid": vapid_public(), "who": me})
        self.out(404, {"error": "no such page"})

    def do_POST(self):
        path = self.path.split("?")[0]
        try:
            d = self.body()
        except Exception:
            return self.out(400, {"error": "bad request"})
        if path == "/sync":   # the laptop: here are the cards; what did he press?
            if not laptop(self):
                return self.out(403, {"error": "no key"})
            cards = [c for c in d.get("cards", []) if isinstance(c, dict) and c.get("key")][:200]
            with LOCK:
                new = [c for c in cards if c["key"] not in STATE["known"]]
                STATE["known"] |= {c["key"] for c in cards}
                STATE["cards"], STATE["seen"] = cards, time.time()
                save("cards.json", cards)
                done = set(d.get("done") or [])   # actions the laptop has carried out
                if done:
                    STATE["actions"] = [a for a in STATE["actions"] if a["n"] not in done]
                    save("actions.json", STATE["actions"])
                threading.Thread(target=alert, args=(new,), daemon=True).start() if new and d.get("alert", True) else None
                end = time.time() + min(25, float(d.get("wait", 25)))
                while not STATE["actions"] and time.time() < end:
                    LOCK.wait(end - time.time())
                return self.out(200, {"actions": STATE["actions"], "subs": len(STATE["subs"])})
        # everything else is the phone's, signed in, and from this page (same origin, JSON)
        if not who(self):
            return self.out(401, {"error": "not signed in"})
        if self.headers.get("Origin") not in (ORIGIN, None) or not self.headers.get("Content-Type", "").startswith("application/json"):
            return self.out(403, {"error": "not from this page"})
        if path == "/api/act":
            kind = d.get("kind")
            if kind == "verdict" and d.get("verdict") in ("ok", "no") and (d.get("verdict") == "ok" or str(d.get("note") or "").strip()):
                a = {"kind": "verdict", "project": str(d.get("project"))[:40], "id": str(d.get("id"))[:60],
                     "goal": str(d.get("goal") or "")[:200], "verdict": d["verdict"], "note": " ".join(str(d.get("note") or "").split())[:600]}
            elif kind == "show" and isinstance(d.get("url"), str) and len(d["url"]) < 600:
                a = {"kind": "show", "url": d["url"]}
            else:
                return self.out(400, {"error": "can't do that"})
            with LOCK:
                a["n"], a["at"] = int(time.time() * 1000), time.time()
                STATE["actions"].append(a)
                if a["kind"] == "verdict":   # the card goes from the phone at once; the laptop's next list confirms it
                    STATE["cards"] = [c for c in STATE["cards"] if c["key"] != f"{a['project']}/{a['id']}"]
                save("actions.json", STATE["actions"])
                LOCK.notify_all()
                fresh = time.time() - STATE["seen"] < 60
            log("act", a["kind"], a.get("project", ""), a.get("id", a.get("url", "")), a.get("verdict", ""))
            return self.out(200, {"ok": True, "laptop": "listening" if fresh else "not heard from: it will get this when it's back"})
        if path == "/api/subscribe":
            sub = d.get("subscription") or {}
            if not (isinstance(sub.get("endpoint"), str) and sub["endpoint"].startswith("https://") and sub.get("keys", {}).get("p256dh")):
                return self.out(400, {"error": "not a subscription"})
            with LOCK:
                STATE["subs"] = [s for s in STATE["subs"] if s["endpoint"] != sub["endpoint"]] + [{"endpoint": sub["endpoint"], "keys": sub["keys"]}]
                save("subs.json", STATE["subs"])
            st = push_one(sub, json.dumps({"title": "Alerts are on", "body": "New hops to verify will show here.", "n": len(STATE["cards"])}).encode())
            log("subscribed", urllib.parse.urlsplit(sub["endpoint"]).netloc, st)
            return self.out(200, {"ok": True, "test": st})
        self.out(404, {"error": "no such page"})


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    log(f"hops on the phone: 127.0.0.1:{PORT}, sign-in {AUTH}, origin {ORIGIN}")
    ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
