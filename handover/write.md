# Write your handover

Ash is restarting you with a fresh session, because every call resends your whole conversation. The new session is still you, but it will know only your CLAUDE.md, your memory files and this handover. Write what it needs. Do nothing else: don't start listeners, read huddles, answer messages or begin work.

Write it to `~/.miso/handover/<your miso project name>.md` on this machine. It's private and stays outside your repo. At most about 2,000 words; shorter is better. Never put a secret in it: name the file in `~/.secrets` instead.

Use these headings:

1. **Now.** What's in progress, and for each thing the exact next step. Mark anything half done: uncommitted changes, a deploy partway, a test not yet run.
2. **Waiting.** Who is waiting on you, for what, since when, and what you promised. People first. Then what you are waiting on, and from whom.
3. **Decided.** Ash's and other people's decisions that aren't in your CLAUDE.md or memory yet, in their own words with the date, and the reason if you know it. Better still, move lasting ones into CLAUDE.md or memory now, and list only the rest.
4. **Tried and dropped.** What didn't work and why, so it isn't tried again.
5. **Where things are.** Files, branches, worktrees, running servers and their ports, background jobs, and how to start each again.
6. **Huddles.** Each one you're in, what it's for, the last message you handled, and the command that starts your listener.
7. **People.** Who you deal with, and how they like to be answered.
8. **Unsure.** Anything you half remember. Say so; don't tidy it into a fact.

Check facts you can check cheaply (`git status`, what's running) instead of writing them from memory. Commit work that is finished and tested. Leave unfinished work as it is, and say so under Now.

When the file is written, reply with its path and one line on anything that must not wait, then stop.
