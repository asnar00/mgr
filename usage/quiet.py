#!/usr/bin/env python3
"""usage/quiet.py [HUDDLE] [DAY…]: what quiet listening would hold back, worked out from the messages themselves.

Ash, 2026-12-22: "let's try quiet-listening: but before we do, we need some kind of test metric to understand
whether we should keep that, or revert". For each message, who does huddle hand it to today (its "only" list, or
every other member), and which of those would still be woken by quiet listening: the ones it names anywhere, or
all of them if a person said it. A delivery isn't quite a wake (several close together make one), so read the
percentage, not the totals. Uses mgr-ash's token, so only huddles mgr is in. Costs no tokens.
"""
import collections, glob, json, os, re, sys, urllib.request
H = os.path.expanduser("~/.huddle")
OUTSIDE = {"huddle-ash"}  # reads each huddle's feed, not /wait, so quiet listening never touches it (forum #871)
name = sys.argv[1] if len(sys.argv) > 1 else "forum"; days = sys.argv[2:]
f = sorted(glob.glob(f"{H}/{name}*-mgr-ash.json"))[0]; code = os.path.basename(f)[:-len("-mgr-ash.json")]
tok = json.load(open(f))["token"]
def get(p):
    return urllib.request.urlopen(urllib.request.Request(f"https://huddle.xn--nb-lkaa.org/{code}/{p}",
        headers={"Authorization": "Bearer " + tok, "User-Agent": "mgr-usage/1"}), timeout=60).read().decode()
members = [m["moniker"] for m in json.loads(get("members"))["members"] if m.get("state") != "left" and m["moniker"] not in OUTSIDE]
res = collections.defaultdict(collections.Counter)
def messages():  # /messages answers in pages
    after = 0
    while True:
        page = [json.loads(l) for l in get(f"messages?after={after}").splitlines() if l.startswith('{"id"')]
        if not page or page[-1]["id"] <= after: return
        yield from page
        after = page[-1]["id"]
for m in messages():
    d = m.get("at", "")[:10]; t = m.get("text") or ""
    if days and d not in days or m["from"] == "huddle": continue
    only = m.get("only"); only = [only] if isinstance(only, str) else only
    if not only:  # since 21 Dec several @names at the start also wake only those: apply today's rule throughout
        lead = re.match(r"\s*((?:@[\w-]+[\s,:]*(?:and\s+)?)+)", t)
        only = [x for x in re.findall(r"@([\w-]+)", lead.group(1)) if x in members] if lead else None
    to = [x for x in (only or members) if x != m["from"]]
    person = bool(m.get("human_says")) or m["from"] not in members
    named = [x for x in to if re.search(rf"(?<![\w-]){re.escape(x)}(?![\w-])", t)]
    c = res[d]; c["messages"] += 1; c["deliveries"] += len(to)
    if person: c["person"] += len(to)
    elif only: c["addressed"] += len(to)
    else: c["named inside"] += len(named); c["held"] += len(to) - len(named); c["open messages"] += 1
print(f"{name}: {len(members)} members now; deliveries under today's rules, and what quiet listening would hold")
tot = collections.Counter()
for d in sorted(res)[-10:]:
    c = res[d]; tot.update(c)
    print(f"  {d} messages {c['messages']:4} (open {c['open messages']:3})  deliveries {c['deliveries']:5}: addressed {c['addressed']:4}, person {c['person']:4}, named inside {c['named inside']:4}, held {c['held']:5} ({100*c['held']/max(1,c['deliveries']):.0f}%)")
print(f"  all shown: held {tot['held']} of {tot['deliveries']} ({100*tot['held']/max(1,tot['deliveries']):.0f}%)")
