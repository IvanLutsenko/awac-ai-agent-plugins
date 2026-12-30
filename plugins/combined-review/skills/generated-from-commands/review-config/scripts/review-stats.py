#!/usr/bin/env python3
"""Count the review threads this plugin posted in a repository, and how they were received.

The forge is the only store. Both posting helpers end every thread with a hidden marker
(`<!-- combined-review v=1 source=... severity=... class=... | note for a human reader -->`); this script finds the threads by
it, whoever posted them, and reads what the forge already records about each: resolved or
not, replies, and thumbs-up / thumbs-down reactions on the thread's first comment. Nothing is
sent anywhere and nothing is kept locally, so anyone who can read the repository gets the same
numbers.

What a row counts, per thread and never per reaction:
  resolved - the forge's flag: the thread was closed, not that the finding was right;
  useful   - more thumbs-up than thumbs-down from people other than the poster;
  rejected - more thumbs-down than thumbs-up; these threads are listed with their links;
  ignored  - the PR/MR is merged and the thread got nothing: not resolved, no reply and no reaction of any
             kind from anyone but its poster (on GitHub the poster's own reply still counts as a reply);
  unrated  - no thumbs either way.

Usage (from a clone of the repository; it counts the repository `origin` points at):
    review-stats.py --since 2026-01-01 [--forge github|gitlab] [--repo OWNER/NAME | --group GROUP] [--merged] [--debt] [--json]

`--merged` counts the PRs/MRs merged on or after `--since`, with every marked thread on them whatever
its date: on one still in review the share of resolved threads says nothing yet.

`--json` also carries `threads`: one record per counted thread (no logins), for a caller that keeps them.

`--debt` lists the threads left unresolved on merged PRs/MRs, with links. It reads only.

`--repo` names the repository to count when `origin` is a fork of it.
`--group` (GitLab) counts the repositories of a group and its subgroups that the token can read,
archived ones included, on the host of `origin`: no list of repositories is kept anywhere, a
repository is in the report when a marked thread was found in it. A repository the token cannot
read is simply not listed by the forge: it is missing from the report without any notice.
Two or more calls per MR the group changed since `--since` (with `--merged`: per MR merged since it),
so this is a job for a schedule.
A PR/MR the forge fails to return is skipped, listed under INCOMPLETE, and the exit code is 1.

`--since` is a UTC date. The calls go in turn: on GitHub one per PR, on GitLab two or more per
MR plus one or two per counted thread. An active repository over two months takes minutes,
so run it in the background or with a long timeout.

Not counted, by construction:
  - a thread edited on the forge so that text follows the marker;
  - reviews that ran without `+threads` (they leave nothing on the forge);
  - threads posted before the marker existed (plugin < 1.26.0);
  - a reaction the poster put on their own thread.
"""
import argparse, importlib.util, json, re, sys
import functools
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

_spec = importlib.util.spec_from_file_location("review_sweep", Path(__file__).with_name("review-sweep.py"))
sweep = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sweep)  # sh, detect, ts, gh_json, gh_pages, glab_pages: one copy of each

# After the fields the helpers add ` | <note for a human reader>`. Only the fields are parsed: the note may
# be reworded in a later version (one line, no `--`) without losing the threads already posted.
MARKER = re.compile(r"<!-- combined-review v=1((?: [a-z]+=[a-z0-9_-]+)*)(?: \|(?:(?!--).)*)? -->\s*\Z")


def parse_marker(body):
    """Fields of the marker that ENDS a comment body, or None when the plugin did not post it.
    Only at the end: the helper appends its own after the text, so a marker pasted into a
    finding, or quoted by a person mid-comment, is not one. Two known misses: a thread whose
    poster later added text after the marker is no longer counted, and a human thread that
    ends on a quoted marker is."""
    found = MARKER.search(body or "")
    if not found:
        return None
    return dict(kv.split("=", 1) for kv in found.group(1).split())


def thread(pr, body, created, poster, resolved, reactions, merged=False, replies=0, url="", outcome="unknown"):
    """One counted thread, or None. `reactions` is [(name, login)]; the poster's own are dropped."""
    fields = parse_marker(body)
    if fields is None:
        return None
    # a deleted account has no login: it is nobody's own reaction, and never equal to a poster
    others, seen = [], set()
    for name, login in reactions:
        # one person, one vote per kind: `thumbsup` and `thumbsup_tone2` from the same login are one
        if login is not None and (login == poster or (name, login) in seen):
            continue
        seen.add((name, login))
        others.append(name)
    return {"pr": pr, "created": created, "poster": poster, "resolved": bool(resolved),
            "source": fields.get("source", "unknown"), "severity": fields.get("severity", "unknown"),
            "class": fields.get("class", "unclassified"),
            "up": others.count("up"), "down": others.count("down"),
            "reacted": len(others), "merged": bool(merged), "replies": replies, "url": url,
            "merged_at": merged if isinstance(merged, str) else None, "outcome": outcome}


RECORD = ("repo", "pr", "url", "created", "merged_at", "source", "severity", "class", "resolved", "up", "down",
          "reacted", "replies", "merged", "outcome")  # no poster: the report is about agents, not people
EVER = datetime.min.replace(tzinfo=timezone.utc)


KEY = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]+)-\d+(?!\d)")  # `PROJ-10_login` holds PROJ-10: no \b after it
SHA = re.compile(r"\b[0-9a-f]{7,40}\b")
# ponytail: names shaped like an issue key that are not one; add the next when it shows up in a report
NOT_KEYS = {"UTF", "SHA", "ISO", "RFC", "CVE", "CWE", "AES", "RSA", "TLS", "SSL", "HTTP", "ES", "HS", "RS", "PEP",
            "JSR", "JEP", "API", "MR", "PR"}


def keys(text):
    return {m.group(0) for m in KEY.finditer(text or "") if m.group(1) not in NOT_KEYS}


def outcome(moved, finding, answers, own, commits, created=None):
    """What became of a finding, read off the forge. Signs, not proof: nobody reads the replies.
    `fixed`   the code changed: the forge no longer finds the commented line at head (`moved`), or a reply
              names a commit of this PR/MR that was made after the thread (`created`) and is not one the
              finding itself named;
    `ticket`  a reply names an issue key (PROJ-123) that is neither the PR/MR's own (`own`: its title, branch
              and description) nor already in the finding;
    `none`    neither;
    `unknown` neither, and the thread sits on no line (`moved` is None): half of the evidence is missing.
    `answers` are the replies of people other than the poster. `commits` is a function returning
    [(sha, time)]: the list costs a request, asked for only when a reply holds something hex.
    It errs both ways. Too few: a fix on another line that nobody named a commit for, a named commit that
    a later rebase replaced. Too many: a line that moved or changed for another reason, a reply that names
    a new commit or a foreign key while refusing ("still broken in abc1234", "same as PROJ-55").
    Issues referred to as a bare `#12` are not read as tickets."""
    if moved:
        return "fixed"
    old = SHA.findall(finding or "")
    named = {h for a in answers for h in SHA.findall(a or "")}
    if named and any(sha.startswith(h) for sha, when in commits() for h in named
                     if (created is None or when >= created) and not any(sha.startswith(o) for o in old)):
        return "fixed"
    known = keys(own) | keys(finding)
    if any(keys(a) - known for a in answers):
        return "ticket"
    return "unknown" if moved is None else "none"


def merged_since(pr, since):
    """Is this PR/MR merged on or after `since`? The filter of --merged."""
    return bool(pr.get("merged_at")) and sweep.ts(pr["merged_at"]) >= since


def aggregate(threads, repos=False):
    def row(items):
        # threads, not reactions: five thumbs on one thread are one opinion about one finding
        return {"threads": len(items), "resolved": sum(t["resolved"] for t in items),
                "useful": sum(t["up"] > t["down"] for t in items),
                "rejected": sum(t["down"] > t["up"] for t in items),
                "ignored": sum(t["merged"] and not (t["resolved"] or t["replies"] or t["reacted"])
                               for t in items),
                "unrated": sum(not (t["up"] or t["down"]) for t in items),
                # what the finding led to, see outcome(); `outcome_unknown` is no part of a share
                "fixed": sum(t["outcome"] == "fixed" for t in items),
                "ticketed": sum(t["outcome"] == "ticket" for t in items),
                "outcome_unknown": sum(t["outcome"] == "unknown" for t in items)}

    def by(key):
        return {k: row([t for t in threads if t[key] == k]) for k in sorted({t[key] for t in threads})}

    return {"prs": len({t["pr"] for t in threads}), "posters": len({t["poster"] for t in threads}),
            "total": row(threads), "by_source": by("source"), "by_severity": by("severity"),
            "by_class": by("class"),
            **({"by_repo": by("repo")} if repos else {}),  # group mode: present even when empty
            "threads": [{k: t[k] for k in RECORD if k in t} for t in threads],
            "rejected_threads": [{k: t[k] for k in ("pr", "source", "severity", "class", "url")}
                                 for t in threads if t["down"] > t["up"]],
            # the reviewer's follow-up list: nobody closed these before the merge
            "open_after_merge": [{k: t[k] for k in ("pr", "source", "severity", "class", "url")}
                                 for t in threads if t["merged"] and not t["resolved"]]}


# --- forges ---------------------------------------------------------------------------------------

GH_THREADS = """query($owner:String!,$name:String!,$n:Int!,$after:String){repository(owner:$owner,name:$name){
pullRequest(number:$n){reviewThreads(first:100,after:$after){pageInfo{hasNextPage endCursor}
nodes{isResolved isOutdated answers:comments(first:50){nodes{body author{login}}}
comments(first:1){totalCount nodes{body createdAt url author{login}
reactions(first:100){pageInfo{hasNextPage} nodes{content user{login}}}}}}}}}}"""
GH_NAMES = {"THUMBS_UP": "up", "THUMBS_DOWN": "down"}
GL_NAMES = {"thumbsup": "up", "thumbsdown": "down"}


def github_threads(repo, since, unread, merged=False):
    owner, name = repo.split("/")
    out = []
    # ponytail: lists every PR of the repo and filters here; switch to the search API when that gets slow
    # default order (by creation): sorted by `updated`, a PR commented on between two page reads
    # moves to a page already read and is lost. By number: a new PR shifts one onto the next page.
    listed = sweep.gh_pages(f"repos/{repo}/pulls?state=all&per_page=100")
    for pr in {p["number"]: p for p in listed}.values():
        if sweep.ts(pr["updated_at"]) < since or (merged and not merged_since(pr, since)):
            continue
        try:
            out += github_pr_threads(owner, name, pr, EVER if merged else since)
        except SystemExit as e:  # one unreadable PR must not cost the whole report: named, not counted
            unread.append({"pr": pr["number"], "error": str(e.code)})
    return out


def github_pr_threads(owner, name, pr, since):
    out, after = [], None
    commits = functools.cache(lambda: [(c["sha"], sweep.ts(c["commit"]["committer"]["date"])) for c in sweep.gh_pages(
        f"repos/{owner}/{name}/pulls/{pr['number']}/commits?per_page=100")])
    own = f"{pr.get('title')} {(pr.get('head') or {}).get('ref')} {pr.get('body')}"
    while True:
        args = ["api", "graphql", "-f", f"query={GH_THREADS}", "-f", f"owner={owner}", "-f", f"name={name}",
                "-F", f"n={pr['number']}"] + (["-f", f"after={after}"] if after else [])
        page = sweep.gh_json(*args)["data"]["repository"]["pullRequest"]["reviewThreads"]
        for node in page["nodes"]:
            for c in node["comments"]["nodes"]:
                if parse_marker(c["body"]) is None or sweep.ts(c["createdAt"]) < since:
                    continue  # not counted anyway: its reactions must not be able to stop the run
                if c["reactions"]["pageInfo"]["hasNextPage"]:
                    # ponytail: first 100 reactions per thread; paginate if a thread ever gets more
                    sys.exit("a thread has more than 100 reactions")
                reactions = [(GH_NAMES.get(r["content"]), (r["user"] or {}).get("login"))
                             for r in c["reactions"]["nodes"]]
                out.append((pr["number"], c["body"], c["createdAt"], (c["author"] or {}).get("login"),
                            node["isResolved"], reactions, pr.get("merged_at"),
                            node["comments"].get("totalCount", 1) - 1, c.get("url", ""),
                            # ponytail: the first 50 comments of a thread; `answers` starts with the finding itself
                            outcome(bool(node.get("isOutdated")), c["body"],
                                    [a.get("body") for a in (node.get("answers") or {}).get("nodes", [])[1:]
                                     if (a.get("author") or {}).get("login") != (c["author"] or {}).get("login")],
                                    own, commits, sweep.ts(c["createdAt"]))))
        if not page["pageInfo"]["hasNextPage"]:
            return out
        after = page["pageInfo"]["endCursor"]


def gitlab_threads(repo, since, unread, merged=False):
    proj = quote(repo, safe="")
    out = []
    mrs = sweep.glab_pages(f"projects/{proj}/merge_requests?state=all&updated_after={quote(since.isoformat())}")
    for mr in {m["iid"]: m for m in mrs}.values():  # by iid: a page shift can list one MR twice
        if merged and not merged_since(mr, since):
            continue
        try:
            out += gitlab_mr_threads(proj, mr, EVER if merged else since)
        except SystemExit as e:  # one unreadable MR must not cost the whole report: named, not counted
            unread.append({"pr": mr["iid"], "error": str(e.code)})
    return out


def gitlab_group_threads(group, since, unread, merged=False):
    out = []
    mrs = sweep.glab_pages(f"groups/{quote(group, safe='')}/merge_requests?state=all&scope=all&non_archived=false"
                           f"&updated_after={quote(since.isoformat())}")
    for mr in {m["id"]: m for m in mrs}.values():  # by global id: iids repeat across the group's projects
        if merged and not merged_since(mr, since):
            continue
        name = mr["references"]["full"]  # `group/project!12`: what the report and INCOMPLETE call it
        try:
            out += gitlab_mr_threads(str(mr["project_id"]), mr, EVER if merged else since, name)
        except SystemExit as e:
            unread.append({"pr": name, "error": str(e.code)})
    return out


def gitlab_mr_threads(proj, mr, since, name=None):
    out = []
    commits = functools.cache(lambda: [(c["id"], sweep.ts(c["created_at"])) for c in sweep.glab_pages(
        f"projects/{proj}/merge_requests/{mr['iid']}/commits")])
    own = f"{mr.get('title')} {mr.get('source_branch')} {mr.get('description')}"
    for d in sweep.glab_pages(f"projects/{proj}/merge_requests/{mr['iid']}/discussions"):
        n = (d.get("notes") or [None])[0]
        if n is None or parse_marker(n.get("body")) is None or sweep.ts(n["created_at"]) < since:
            continue  # one reactions call per counted thread only
        emoji = sweep.glab_pages(f"projects/{proj}/merge_requests/{mr['iid']}/notes/{n['id']}/award_emoji")
        # `thumbsup_tone3` is the same vote as `thumbsup`
        reactions = [(GL_NAMES.get(re.sub(r"_tone\d$", "", e["name"])), (e.get("user") or {}).get("username"))
                     for e in emoji]
        poster = (n.get("author") or {}).get("username")
        # GitLab carries a thread to the new head while its line is unchanged, and leaves it behind once it is not
        at = (n.get("position") or {}).get("head_sha")
        moved = at != mr["sha"] if at and mr.get("sha") else None
        # a reply from the poster (a second finding added to the thread, a ping) is not an answer
        replies = sum(not x.get("system") and (x.get("author") or {}).get("username") != poster for x in d["notes"][1:])
        out.append((name or mr["iid"], n["body"], n["created_at"], poster,
                    n.get("resolved"), reactions, mr.get("merged_at") or mr.get("state") == "merged", replies,
                    f"{mr.get('web_url', '')}#note_{n['id']}",
                    outcome(moved, n["body"],
                            [x.get("body") for x in d["notes"][1:]
                             if not x.get("system") and (x.get("author") or {}).get("username") != poster],
                            own, commits, sweep.ts(n["created_at"]))))
    return out


def collect(forge, repo, since, unread=None, group=False, merged=False):
    """Counted threads. PRs/MRs the forge failed to return go to `unread` as {pr, error}.
    With `group`, `repo` is a GitLab group and every thread names its repository.
    With `merged`, `since` is the earliest merge date and a thread's own date does not matter."""
    read = gitlab_group_threads if group else github_threads if forge == "github" else gitlab_threads
    threads = [thread(*r) for r in read(repo, since, [] if unread is None else unread, **({"merged": True} if merged else {}))]
    threads = [t for t in threads if t and (merged or sweep.ts(t["created"]) >= since)]
    for t in threads if group else ():
        t["repo"] = t["pr"].rsplit("!", 1)[0]
    return threads


# --- output ---------------------------------------------------------------------------------------

SHARE_FROM = 5

def render(stats, since):
    t = stats["total"]
    lines = [f"{stats['forge']} {stats['host']} {stats['repo']}",
             (f"combined-review threads on PR/MR merged since {since} UTC: {t['threads']} on {stats['prs']} PR/MR, "
              if stats.get("merged_only") else
              f"combined-review threads since {since} UTC: {t['threads']} on {stats['prs']} PR/MR, ")
             + f"posted by {stats['posters']} reviewer(s)"]
    if not t["threads"]:
        if stats.get("unread"):
            return "\n".join(lines)
        if stats.get("merged_only"):
            return "\n".join(lines + [
                "No marked threads on PRs/MRs merged since that date. Run without --merged to see the ones still in review."])
        if "by_repo" in stats:
            return "\n".join(lines + [
                "No marked threads found. Either nothing was posted with +threads by plugin 1.26.0 or later,",
                "or the token cannot read the repositories of this group where it was."])
        return "\n".join(lines + [
            "No marked threads found. Either nothing was posted with +threads by plugin 1.26.0 or later,",
            "or the PRs/MRs live in another repository than the one named above (a fork's upstream)."])

    def line(label, r):
        # a share of fewer than SHARE_FROM threads reads as a result and is one or two people's clicks
        share = f" ({round(100 * r['resolved'] / r['threads'])}%)" if r["threads"] >= SHARE_FROM else ""
        return (f"  {label:<24} {r['threads']:>4} threads   resolved {r['resolved']:>3}{share:<7}   useful {r['useful']:>3}   "
                f"rejected {r['rejected']:>3}   ignored {r['ignored']:>3}   unrated {r['unrated']:>3}   "
                f"fixed {r['fixed']:>3}   ticket {r['ticketed']:>3}")

    lines.append(line("total", t))
    for title, key in (("By source:", "by_source"), ("By severity:", "by_severity"), ("By class:", "by_class"),
                       ("By repository:", "by_repo")):
        if stats.get(key):
            lines.append(title)
            width = max(map(len, stats[key]))  # a repository path is longer than an agent name
            lines += [line(k.ljust(width), r) for k, r in stats[key].items()]
    if stats["rejected_threads"]:
        lines.append("Rejected (more thumbs-down than thumbs-up) - read these before changing the reviewer rules:")
        lines += [f"  {r['source']} {r['class']} {r['url'] or r['pr']}" for r in stats["rejected_threads"]]
    debt = stats["open_after_merge"]
    if debt and stats.get("debt"):
        lines.append("Left open on merged PR/MR:")
        lines += [f"  {r['source']} {r['class']} {r['url'] or r['pr']}" for r in debt]
    elif debt:
        lines.append(f"Left open on merged PR/MR: {len(debt)} thread(s) - list them with --debt")
    return "\n".join(lines)


def incomplete(unread):
    if not unread:
        return ""
    names = ", ".join(str(u["pr"]) for u in unread)
    return (f"INCOMPLETE: {len(unread)} PR/MR could not be read and are not counted: {names}\n"
            f"  first error: {unread[0]['error'][:300]}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--since", required=True, help="YYYY-MM-DD, UTC; threads created on or after it (with --merged: PRs/MRs merged on or after it)")
    ap.add_argument("--forge", choices=["github", "gitlab"])
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--repo", help="OWNER/NAME to count when `origin` is a fork of it")
    where.add_argument("--group", help="GitLab group: count every repository in it and its subgroups")
    ap.add_argument("--merged", action="store_true", help="count the PRs/MRs merged since the date, with all their threads")
    ap.add_argument("--debt", action="store_true", help="list the threads left open on merged PRs/MRs")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    try:
        since = sweep.ts(a.since + "T00:00:00+00:00")
    except ValueError:
        sys.exit(f"--since wants YYYY-MM-DD, got {a.since!r}")
    forge, host, repo = sweep.detect(a.forge)
    group = a.group is not None
    if group and not a.group.strip():  # an unset variable in a scheduled job must not count `origin` instead
        sys.exit("--group wants a group path, got an empty value")
    if group and forge != "gitlab":
        sys.exit("--group reads a GitLab group; on GitHub run it per repository with --repo")
    repo = a.group if group else a.repo or repo
    unread = []
    threads = collect(forge, repo, since, unread=unread, **({"group": True} if group else {}),
                      **({"merged": True} if a.merged else {}))
    if a.merged:
        threads = [t for t in threads if t["merged"]]
    stats = {"forge": forge, "host": host, "repo": repo, "since": a.since, "merged_only": a.merged, "unread": unread,
             "debt": a.debt, **aggregate(threads, repos=group)}
    print(json.dumps(stats, indent=2) if a.json else "\n".join(x for x in (render(stats, a.since), incomplete(unread)) if x))
    sys.exit(1 if unread else 0)


if __name__ == "__main__":
    main()
