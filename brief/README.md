# The morning brief

Ash, 2026-12-14: at the start of each workday (a fuller one at the start of the week), an
agent-side "where are we / reminders / what's on" on mgr's page, with a ? so Ash comes to
look. Not project news (msg covers that): what the agents are doing, what's unresolved,
what waits on whom. Over time it becomes more interactive and the source of truth for agent
work.

How it runs:
1. launchd `org.mgr.brief` runs `brief/morning.py` Mon-Fri at 07:45 (log `brief/morning.log`).
2. It runs `gather.py`, which writes `brief/data.json` (1 day back; 7 on Mondays).
3. It waits until mgr's agent is idle, then types `[morning brief] …` into mgr's terminal.
4. mgr's agent writes `brief/YYYY-MM-DD.md` (format below). The dashboard's "Today" panel,
   first on http://localhost:8700, shows the newest one.
5. mgr's agent puts up the ? for Ash: a need in the one-human huddle morning-brief-ua9ugr,
   where mgr-ash is the only member, so it shows on mgr's tab (in the forum it would land on
   the lead agent's): `curl -s -X POST "https://huddle.xn--nb-lkaa.org/morning-brief-ua9ugr/need?for=ash&kind=ask"
   -H "Authorization: Bearer $TOKEN" --data-binary '<one line: it's ready, the thing that most needs Ash>'`
   (token in `~/.huddle/morning-brief-ua9ugr-mgr-ash.json`). Close yesterday's first if it's still
   open (`POST …/need?close=ID`). Ash's answer comes back as a huddle message: act on it, and
   send Ash's words back with `/send?human_says=1&answers=ID`.

The briefs and data.json are gitignored: they hold private huddle and project text.

## Writing it

Read `data.json`. The summaries are a day old at most: before listing something as open,
check it's still open where you can (a go answered since, a fix shipped, a huddle settled).
Plain sentences, short, for Ash reading on a phone. No message numbers, no codes in
full unless a link needs one. People before agents. At most about a screen; leave out what
doesn't need Ash's eye.

```
# Brief: Monday 14 December

## In short
One or two sentences: the state of things, and the one thing that most needs Ash.

## Waiting on you
- **Short title:** the question, put so it stands alone; since when. [→ project]
  (Gos, secrets, purchases, huddle needs, questions. End each item Ash can answer in words
  with `[→ project]`, the miso project whose agent should get the answer: the card becomes
  clickable, and Ash's words are typed into that agent's chat as
  `[Ash, answering a card in mgr's morning brief: "<title>"] <words>`. Answers are kept in
  brief/answers.json and shown on the card. Use it in other sections too, for anything
  waiting on Ash. Every such card also gets an "open <project>'s chat" link, which selects
  that project in miso, where its own ? or question card is. Add `[↗ url]` before the
  `[→ …]` when the detail lives somewhere Ash can read (a huddle Files doc, a huddle page):
  never write "seven decisions" without a way to see them.)

## People
- Huddles with people other than Ash that moved, and anything owed to them.

## In flight
- agent: what it's doing (working / idle / waiting), one line each; only agents doing something.

## Unresolved
- Open items, grouped by who they wait on (Ash, an agent, someone outside). Merge duplicates.

## Coming up
- Scheduled things and reminders (restarts, deadlines, follow-ups promised).

## Health
- The mini, the watcher, mobile agents: one line unless something is wrong.
```

A workstream with several decisions waiting on Ash can have its own section,
`## <Name>: N decisions`, one card each, right after "Waiting on you".

On Mondays add `## Last week` after "In short": what got done and decided, in a few lines.
