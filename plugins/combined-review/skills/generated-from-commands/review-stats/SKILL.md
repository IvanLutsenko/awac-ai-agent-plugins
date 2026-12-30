---
name: combined-review-review-stats
description: Count the review threads this plugin posted in the repository and how they were received: resolved, useful, rejected, ignored, by source agent and severity. Use when the user invokes /review-stats.
version: 0.1.0
---

> Converted from Claude Code command `/review-stats`.
> Review and adapt: hooks and MCP tool IDs may need manual mapping for Codex.
> Helper scripts ship in this skill's own `scripts/` directory. Replace
> `<this skill directory>` with the path Codex reported when it loaded this skill —
> a bare relative path would resolve against the repository under review instead.

# Review stats: what happened to the threads

Arguments: **$ARGUMENTS**

Every thread `/review +threads` and `/rereview +threads` post ends with a hidden marker. This command
finds those threads on the forge, whoever posted them, and reports what the forge recorded about each.
It reads only; nothing is posted, stored or sent anywhere else.

Every number is a count of threads, never of reactions:
- `resolved` — the forge's flag that the thread was closed;
- `useful` — more 👍 than 👎 on its first comment, from people other than the poster;
- `rejected` — more 👎 than 👍; the script lists these threads with their links;
- `ignored` — the PR/MR is merged and the thread got no resolution, no reply and no reaction of any kind
  from anyone but its poster (on GitHub the poster's own reply still counts as a reply);
- `unrated` — no 👍 or 👎 at all;
- `fixed` — signs that the finding led to a code change: the forge no longer finds the commented line
  at the head of the PR/MR, or someone other than the poster replied naming a commit of that PR/MR made
  after the thread;
- `ticket` — not fixed, and such a reply names an issue key (`PROJ-123`) that is neither the PR/MR's own
  (title, branch, description) nor already in the finding: a sign the work moved to another ticket.

Run from a clone of the repository. No `--since` in the arguments → the first day of the previous
month (`date` gives it; say which date you took).

```bash
python3 "<this skill directory>/scripts/review-stats.py" --since "<YYYY-MM-DD>"   # plus --forge / --repo / --group / --merged / --debt / --json when given
```
Start it in the background and wait for it; a ten-minute timeout is enough only for a small repository.
The calls go in turn: on GitHub one per PR, on GitLab two or more per MR plus one or two per counted
thread (measured: 24 MRs with no marked threads took 36 seconds), so the shell tool's default
two-minute limit is reached at a few dozen MRs. A call killed by a timeout printed nothing: report it
as "not counted" and run it again in the background, with the same `--since`.

The first line of the output names the forge, host and repository that were counted: the one `origin`
points at. In a clone of a fork that is the fork, not the upstream where the PRs/MRs are: pass
`--repo <owner>/<name>` of the upstream there. `--since` is a UTC date.

`--group <group>` (GitLab only) counts the repositories of the group and its subgroups that the token
can read, archived ones included, on the host of `origin`, and adds a breakdown by repository. Nobody
keeps a list of repositories: one is in the report when a marked thread was found in it. The script
makes two or more calls per MR the group changed (with `--merged`: merged) since `--since`, hundreds of MRs a week in an active
group, so it takes minutes to tens of minutes: always in the background, and better from a schedule
than by hand. A repository the token cannot read is not listed by the forge at all: it is missing from
the report without a notice, and INCOMPLETE names only the MRs that were listed and then failed. Say
so when you show a group report: the numbers cover what this account can see.

Show the script's output as is, then at most three lines of reading, each tied to a number in it:
which source has the most rejected threads against its total, which has the most ignored ones, how
many threads nobody rated. With fewer than five threads for a source, say the count and draw no
conclusion from it. Do not rank reviewers and do not name them: the script counts posters, it does not
list them.

The numbers come three ways: by source agent, by severity and by class of defect. A thread posted without
a class (plugin 1.26.0 writes one; a side note may have none) is counted as `unclassified`.

`--merged` counts the PRs/MRs merged on or after `--since`, with every marked thread on them whatever its
own date. Use it when the share of resolved threads is the point: on a PR/MR still in review that share
is not final. `--json` also carries `threads`, one record per counted thread without logins.

`--debt` adds the list of threads left unresolved on merged PRs/MRs, with links: the follow-ups nobody
closed before the merge. It is a list to read in the terminal. Do not post on those PRs/MRs and do not
resolve anything from it: a comment on merged work notifies people about something already closed.

The `Rejected` list is the reading list for the reviewer's `rules` file: a person reads those threads
and decides what rule, if any, would have stopped each. Do not write rules from them yourself.

Say these limits with the numbers, once:
- a review that ran without `+threads` left nothing on the forge and is not counted;
- threads posted by plugin versions before 1.26.0 carry no marker and are not counted;
- a reaction the poster put on their own thread is not counted;
- a thread its poster edited on the forge, adding text after the hidden marker, is not counted;
- "resolved" is the forge's flag: it says the thread was closed, not that the finding was right;
- "ignored" is counted only on merged PRs/MRs; an open thread on an open one is still waiting;
- a 👍 and a 👎 on one thread cancel out: it is neither useful nor rejected;
- `fixed` and `ticket` are signs read off the forge; nobody reads the replies, and they err both ways.
  Missed: a fix on another line that no reply named a commit for, a named commit that a later rebase
  replaced. Counted wrongly: a line that moved or changed for another reason, a reply that names a new
  commit or another ticket while refusing the finding. Read them on merged PRs/MRs (`--merged`); on one
  still in review the answer may yet change.

A PR/MR the forge failed to return is skipped: the output ends with `INCOMPLETE:` naming each one (with
`--json`, they are the `unread` array, and the repository is the `forge`, `host` and `repo` fields), and
the exit code is 1. Report the numbers as partial and name the skipped PRs/MRs. A failed call that lists
the PRs/MRs stops the script with the forge's message: report that as "not counted", never as zero
threads.
