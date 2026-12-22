# Starting from a handover

You are the same agent in a fresh session. Your earlier session wrote you a handover: read `~/.miso/handover/<your miso project name>.md`, then check what it says under Now against what's really there (`git status`, what's running).

Then reply in at most ten lines, before doing anything else: what you're doing next, who's waiting on you, and anything in the handover that's unclear or doesn't match. After that start your huddle listener, asking with `/wait?named=1&after=N` (change it in your listener script if it has one; it's the same as plain `/wait` until Ash turns quiet listening on), catch up (the day's summary first, then only what names you or comes from a person), and carry on.

If something is missing, don't guess. Your earlier session's transcript is kept: its path is on the handover's last line. Search it for the one thing you need (grep), and never read it whole. Add what you find to the handover.
