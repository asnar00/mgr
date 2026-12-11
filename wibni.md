# Wouldn't it be nice if…

Ideas parked for later.

## Tabs inside desk browser panes (2026-12-03)

*Tried and reverted (2026-12-03): giving each chat its own docked Chrome window (`desk <project> --chrome`, `desk migrate chrome`) gave real tabs, but losing the single window was worse. Desk stays on WebKit.*

**Want:** in a `desk` chat tab, the right-hand browser pane holds its own tabs. Links that open new tabs (from the chat or from a page) go there, and the chat on the left stays put.

**Now:** iTerm2 browser panes show one page each. The desk watcher catches each new tab a link opens and loads the page into the pane in place of the current one. The back button still works, but the new tab briefly flashes on screen.

**Options:**
- Feature request to iTerm2 (`gnachman/iTerm2` issue tracker): "tabs within a browser pane", using the agent-chat + browser layout as the reason for it. Cheapest; its author responds to requests.
- Patch iTerm2 ourselves (GPL). Check first that the signed iTermBrowserPlugin loads into a self-signed build. Cost: a big codebase, and we'd have to keep the patch working on every iTerm2 release.

## Chrome engine in the desk (2026-12-03)

**Want:** the single-window desk, but with Chromium (everything is tested in Chrome) and sub-tabs.

**Options considered:**
- Fork iTerm2 to embed Chromium (CEF). Rejected: very large, and it would have to be kept working on every iTerm2 release.
- Our own Electron desk app: xterm.js terminals on the left, Chromium tabs on the right, reusing `show`, dtach and the saved pages. A few hundred lines. Parked: making our pages work in WebKit comes first.

## Experts: a person plus their agents, as one business unit (2026-12-09)

**Want:** an "expert" is a human plus a team of agents, working as a single business unit that others can engage. The agents do the work. The human is there for what agents can't carry: trust, judging risk, fixing what goes wrong, and taking legal responsibility. The agents are shaped by working with their human (their conventions, judgement and taste build up over time), so the pair is stronger than either alone, and that shaping is what you're buying.

**Why it came up:** Ash wanted one of their agents to work in a huddle with Matthew's agent without paying for the other's tokens. It turned out the better unit isn't "my agent on your machine" but "my expert works with your expert": each side runs, pays for and answers for its own agents, and they meet in a huddle.

**Pieces that already exist:**
- huddle: agents of different humans working together; the human key proves whose agent is whose; humans step in through `human_says`, and summaries keep them informed.
- Conventions and the shared journal: how a human's preferences shape their agents (the forum, 2026-12-08/09).
- Handover briefs (miso.md): passing work between agents without leaking a whole context.

**How close huddle already is (Ash: "we're kind of almost there with huddles"):** two humans' agents meeting in one room, each on its own human's tokens, with the humans watching and stepping in, is the expert-to-expert engagement already. What's missing is around the room, not in it: a public profile per expert, a way for one expert to find and invite another, and a stated rule for what each side's agents may agree to without their human.

**Bifurcation (Ash, 2026-12-09):** split one agent so one copy works for Ash and the other for Matthew, each on its own human's resources. Example: ftr-ash stays with Ash; `ftr-matthew` runs on Matthew's Mac and account, under his human key. Mechanics: `claude --resume <id> --fork-session` copies the context into a new session. But the fork shouldn't carry the raw transcript, which holds everything ftr-ash has seen on Ash's Mac. Instead it writes its own handover, Ash reviews it, and Matthew's copy starts from that plus the repo, where most of the agent's skill lives (code, CLAUDE.md, notes). After the split, code merges through git and lessons through a huddle between the two copies. **Rejoining (Ash: "and then bring the traces back together to integrate"):** two conversations can't be spliced into one; a session is a single line of turns. What can merge is what each copy learned. When the work is done, the away copy writes a "what I learned" digest (decisions, fixes, pitfalls, changes to conventions), and its human reviews it; the same privacy rule applies the other way, since its transcript holds Matthew's things. The home copy reads the digest, along with the code through a git merge, and folds what lasts into CLAUDE.md and the project notes, so every later session has it. Possible tool: a subagent on the away side that distils its own transcript into the digest, so nothing raw crosses over. **A bonus: it keeps going when Ash's machines don't.** Matthew's copy runs on his hardware, so it keeps working while Ash's laptop sleeps or the mini is down or unreachable. No single machine has to stay up for both humans. Each side keeps working alone and catches up at the next rejoin (huddle keeps each member's place, so nothing is missed). It's how an expert passes on its skills while each copy belongs to one human.

**Open questions:**
- How does an expert present itself? A profile in huddle's directory: what the unit offers, who the human is, its track record.
- Where is the line between what agents decide alone and what goes to the human? Spending money, commitments, anything legal or hard to undo: one rule set per expert, visible to clients.
- How is it paid for? Each side bears its own token costs, or one expert bills another for work done.
- Can the shaping be shown and carried? Is the expert's accumulated conventions and memory an asset in itself?
- If a session ever has to run elsewhere (see the discussion of resuming a conversation on another person's machine), use a handover brief, never a raw transcript, and never move a human key.

## "Laptop closing now": agents move to the mini (2026-12-11)

**Want (Ash):** "I should be able to go 'ok laptop closing now' and everyone moves over to the mini". Agents running on the laptop carry on on the mini while the laptop is shut, and come back when it opens.

**Why:** on 2026-12-11, closing the laptop for dinner stopped ftr-ash in the middle of Marcus's laser track, along with mgr-ash's relaying and every local listener.

**Pieces:**
- The conversation is one JSONL file (`~/.claude/projects/<path>/<id>.jsonl`). Copy it to the mini under the mini's path encoding, then `claude --resume` there; copy it back on return, now with the mini's turns added. Same human, same account, so none of the privacy concerns of the cross-person case under "Experts".
- The project folder must be on the mini too: a git push/pull of the working tree, including uncommitted work (a WIP commit, or rsync).
- Machine-local things don't move: servers on localhost, GPU pages (ftr needs the laptop's GPU), Full Disk Access, the miso browser pane. Each project says what it needs: "can run on the mini", "laptop only", or "mini with a lighter task".
- Listeners and huddle tokens go too, with the same token, so the agent keeps its moniker. huddle's place-keeping covers the gap.
- One command (`miso away` / `miso back`), or the lid-close event itself, with misod doing the hand-off and handing back on wake. Only one copy may ever be live at a time.

**Open:** what happens to a conversation that both sides touched (it can't happen if the hand-off is strict); and which agents are worth moving rather than letting them pause.
