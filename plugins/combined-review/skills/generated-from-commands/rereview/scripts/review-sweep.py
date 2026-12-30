#!/usr/bin/env python3
"""Review sweep: decide what every open PR/MR needs from you, then run it.

  review-sweep.py plan [--forge github|gitlab] [--out FILE]      (run from the project's clone)
  review-sweep.py run PLAN [--jobs 3] [--timeout 2400] [--only 12,15] [--panes]
  review-sweep.py baseline NUMBER [--forge github|gitlab] [--repo PATH]   (what /rereview diffs from)

`plan` classifies by the forge's own record of what you reviewed - reviewer state, approvals, the
revision a full review wrote into its threads - never by when you last typed something: a reply or a
comment typed after a push must not mark that push as reviewed. See baselines().

`run` starts each review as its own headless session (`claude -p`), so it is a main session that can
fan out its own agents - a subagent cannot. No terminal multiplexer involved. A run that exits
non-zero or prints nothing is reported as failed; it is never "no findings".
"""
import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

LARGE = 300  # changed files; above it the sweep asks before spending a review on it


def classify(pr):
    """-> (bucket, detail, steps). steps: 'rereview' | 'review' | 'review --since <sha>', in run order.

    pr: draft, files, head, ball ('mine' | 'author' | 'done'), reviewed_sha (the head your last full review
    or approval covers, see baselines(); None when there is none), open_threads (your unresolved ones),
    answered (how many of those end with someone else's note), commits ([{sha, parents: [sha]}], any order).
    """
    if pr["draft"]:
        return "hold", "draft", []
    if pr["files"] > LARGE:
        return "hold", f"{pr['files']} files changed - ask before reviewing", []
    seen, threads = pr["reviewed_sha"], pr["open_threads"]
    recheck = ["rereview"] if threads else []
    # A review step follows: /rereview checks the threads only (-new), or its own new-code pass would
    # review the same code the next step reviews.
    then_review = ["rereview -new"] if threads else []
    if not seen:
        if pr["ball"] == "done":
            return "done", "", []
        if threads:
            return "review", "no full review of yours on record - full review", then_review + ["review"]
        return "review", "", ["review"]
    graph = {c["sha"]: c["parents"] for c in pr["commits"]}
    if seen == pr["head"]:
        new = []
    elif seen not in graph:
        return "review", f"the head you reviewed ({seen[:8]}) is gone - rebase or force-push", then_review + ["review"]
    else:
        new = unseen(graph, seen)
    # A merge of the target brings in commits that are not the PR's own, so the forge leaves them out
    # of the PR's list; a merge of a side branch brings in commits that are. Only the first is the
    # target's code. ponytail: a target merge that resolved conflicts by hand can still carry the
    # author's lines; merge_only is listed in the report for that reason. Diff it against its first
    # parent if this ever hides real code.
    own = [c for c in new if len(c["parents"]) < 2 or any(p in graph for p in c["parents"][1:])]
    if own:  # whoever's turn the forge says it is: pushed code that nobody read is yours to read
        return "delta", f"{len(own)} new commits since {seen[:8]}", then_review + [f"review --since {seen}"]
    merges = f"only merges since {seen[:8]}: {len(new)}" if new else ""
    if pr["ball"] == "author":
        if pr["answered"]:
            return "rereview", f"waiting on the author, but {pr['answered']} of your threads got a reply", recheck
        return "waiting", merges or (f"{threads} open threads of yours" if threads else ""), []
    if pr["ball"] == "done" and not pr["answered"]:
        return "done", merges, []
    if threads:
        return "rereview", merges or (f"{pr['answered']} replies to read" if pr["answered"] else ""), recheck
    if new:
        return "merge_only", merges, []
    return "review", "review requested again, nothing of yours is open", ["review"]


def unseen(graph, seen):
    """Commits of the PR that are neither `seen` nor its ancestors - by the parent graph, not by the
    list order: a side branch merged after the review can hold commits dated before it."""
    reached, stack = set(), [seen]
    while stack:
        sha = stack.pop()
        if sha in graph and sha not in reached:
            reached.add(sha)
            stack += graph[sha]
    return [{"sha": sha, "parents": parents} for sha, parents in graph.items() if sha not in reached]


def sh(cmd):
    # utf-8 explicitly: without UTF-8 mode, Windows decodes as cp1251 and fails on Cyrillic and Kazakh text
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8")
    if r.returncode:
        sys.exit(f"{' '.join(cmd[:4])} ... failed ({r.returncode}): {r.stderr.strip()[:400]}")
    return r.stdout


def detect(forge):
    url = sh(["git", "remote", "get-url", "origin"]).strip()
    if "://" in url:
        host, _, path = url.split("://", 1)[1].partition("/")
    else:
        host, _, path = url.partition(":")
    host = host.split("@")[-1]
    if not forge:
        signs = {"github": "github" in host or Path(".github").is_dir(),
                 "gitlab": "gitlab" in host or Path(".gitlab-ci.yml").is_file()}
        if signs["github"] == signs["gitlab"]:
            sys.exit(f"cannot tell the forge of {host} - pass --forge github|gitlab")
        forge = "github" if signs["github"] else "gitlab"
    if forge == "github" and host != "github.com" and "." in host:  # Enterprise; not an ssh alias
        os.environ["GH_HOST"] = host
    return forge, host, path.removesuffix(".git")


def ts(stamp):
    """Forge timestamps come with and without milliseconds; as strings 'Z' sorts after '.'."""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00"))


# After the fields the helpers add ` | <note for a human reader>`. Only the fields are parsed: the note may
# be reworded in a later version (one line, no `--`) without losing the threads already posted.
MARKER = re.compile(r"(?m:^)<!-- combined-review v=1((?: [a-z]+=[a-z0-9_-]+)*)(?: \|(?:(?!--).)*)? -->\s*\Z")


def parse_marker(body):
    """Fields of the marker that ENDS a comment body, or None when the plugin did not post it.
    Only at the end: the helper appends its own after the text, so a marker pasted into a
    finding, or quoted by a person in a line of text or a blockquote, is not one. Two known misses:
    a thread whose poster later added text after the marker is no longer counted, and a human
    thread that ends on a marker pasted as a line of its own is."""
    found = MARKER.search(body or "")
    if not found:
        return None
    return dict(kv.split("=", 1) for kv in found.group(1).split())


UNKNOWN = "a thread from before the plugin recorded coverage: whether that review was complete is not known"


def baselines(threads, approvals):
    """[(sha, why)]: the revisions you have read in full, best first. The code after the first is unread.

    threads: your own, (created, body, revision it was written on); approvals: yours, (time, revision).
    Counted: a thread whose marker says the review that posted it was complete (`full=1`, up to `rev`), and
    an approval. Not counted: a comment typed by hand, request changes, a review an agent dropped out of -
    each can sit on a revision nobody read through. Only when nothing counts: threads marked before the
    marker carried `rev` (plugin < 1.31).

    The marker is text, and on both forges people other than you can edit your comment. So `rev` counts only
    when it names the revision the forge itself recorded for the thread, and that record is what is returned:
    a marker rewritten to a later head counts for nothing. Not covered: an edit that makes a thread claim a
    complete review of the revision it was written on - `full=0` rewritten to `full=1`, `rev` and `full`
    deleted (the thread then reads as one from before 1.31), a marker appended to a comment typed by hand."""
    marked = [(at, parse_marker(body), sha) for at, body, sha in threads]
    marked = [(at, m, sha) for at, m, sha in marked if m is not None]
    found = ([(at, sha, "a full review") for at, m, sha in marked
              if m.get("full") == "1" and "rev" in m and sha and sha.startswith(m["rev"])]
             + [(at, sha, "your approval") for at, sha in approvals]
             or [(at, sha, UNKNOWN) for at, m, sha in marked if "rev" not in m and sha])
    return [(sha, why) for _, sha, why in sorted(found, key=lambda c: ts(c[0]), reverse=True)]


def reviewed(found, head, commits):
    """(sha, why) of the baseline a sweep starts from: the best one still in the PR/MR, else the best one (its
    loss is reported); (None, None) without one."""
    known = {head, *(c["sha"] for c in commits)}
    return next(((sha, why) for sha, why in found if sha in known), found[0] if found else (None, None))


def noted(pr, bucket, detail):
    """The plan's detail, saying so when what follows starts from a review of unknown completeness: whoever
    posts the findings must not record them as a full review (`--coverage`)."""
    if not pr.get("unknown") or bucket in ("review", "hold"):  # a full review follows, or nothing does
        return detail
    return "; ".join(filter(None, [detail, f"baseline: {UNKNOWN}"]))


# --- GitHub ---------------------------------------------------------------------------------------

THREADS = """query($owner:String!,$name:String!,$n:Int!,$after:String){repository(owner:$owner,name:$name){
pullRequest(number:$n){reviewThreads(first:100,after:$after){pageInfo{hasNextPage endCursor}
nodes{isResolved first:comments(first:1){nodes{body author{login} createdAt originalCommit{oid}}}
last:comments(last:1){nodes{author{login}}}}}}}}"""


def gh_json(*args):
    return json.loads(sh(["gh", *args]))


def gh_pages(path):
    return [x for page in gh_json("api", "--paginate", "--slurp", path) for x in page]


def github_threads(repo, n):
    owner, name = repo.split("/")
    nodes, after = [], None
    while True:
        args = ["api", "graphql", "-f", f"query={THREADS}", "-f", f"owner={owner}", "-f", f"name={name}",
                "-F", f"n={n}"] + (["-f", f"after={after}"] if after else [])
        page = gh_json(*args)["data"]["repository"]["pullRequest"]["reviewThreads"]
        nodes += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return nodes
        after = page["pageInfo"]["endCursor"]


def github_baselines(me, reviews, threads):
    first = [t["first"]["nodes"][0] for t in threads if t["first"]["nodes"]]
    return baselines([(c["createdAt"], c.get("body"), (c.get("originalCommit") or {}).get("oid")) for c in first
                      if (c.get("author") or {}).get("login") == me],
                     [(r["submitted_at"], r["commit_id"]) for r in reviews
                      if (r.get("user") or {}).get("login") == me and r["state"] == "APPROVED"])


def github_pr(me, pr, requested, reviews, threads, commits):
    login = lambda c: (c.get("author") or {}).get("login")
    mine = [t for t in threads if t["first"]["nodes"] and login(t["first"]["nodes"][0]) == me]
    decisive = [r for r in reviews if (r.get("user") or {}).get("login") == me
                and r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")]
    head = pr["headRefOid"]
    seen, why = reviewed(github_baselines(me, reviews, threads), head, commits)
    opened = [t for t in mine if not t["isResolved"]]
    state = decisive[-1]["state"] if decisive else None
    # GitHub has no "waiting for author" state: the ball is theirs only while nothing moved.
    ball = ("mine" if requested or not seen or seen != head or state == "DISMISSED"
            else "done" if state == "APPROVED" else "author")
    return {"draft": pr["isDraft"], "files": pr["changedFiles"], "head": head, "ball": ball, "reviewed_sha": seen,
            "unknown": why == UNKNOWN,
            "open_threads": len(opened), "answered": sum(login(t["last"]["nodes"][0]) != me for t in opened),
            "commits": [{"sha": c["sha"], "parents": [p["sha"] for p in c["parents"]]} for c in commits]}


def github_plan(repo):
    me = gh_json("api", "user")["login"]
    fields = "number,title,author,isDraft,headRefOid,changedFiles,url,updatedAt"
    found, requested = {}, set()
    for query in ("review-requested:@me", "reviewed-by:@me"):
        for pr in gh_json("pr", "list", "-R", repo, "--state", "open", "--limit", "1000",
                          "--search", query, "--json", fields):
            found[pr["number"]] = pr
            if query.startswith("review-requested"):
                requested.add(pr["number"])
    for n, pr in sorted(found.items()):
        if pr["author"]["login"] == me:
            continue
        base = f"repos/{repo}/pulls/{n}"
        yield pr, github_pr(me, pr, n in requested, gh_pages(f"{base}/reviews?per_page=100"),
                            github_threads(repo, n), gh_pages(f"{base}/commits?per_page=100"))


# --- GitLab ---------------------------------------------------------------------------------------

def glab_pages(path):
    items, page = [], 1
    while batch := json.loads(sh(["glab", "api", f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}"])):
        items += batch
        page += 1
    return items


def gitlab_baselines(me, discussions, versions):
    who = lambda n: n["author"]["username"]
    # The head a thread was written on is the newest version that existed then. Not position.head_sha:
    # GitLab moves a thread on an unchanged line to every new head, which would mark each push as
    # reviewed. Without a version that old, the position is all there is.
    heads = [v["head_commit_sha"] for v in versions]  # newest first

    def at(n):
        pos = (n.get("position") or {}).get("head_sha")
        i = next((k for k, v in enumerate(versions) if ts(v["created_at"]) <= ts(n["created_at"])), None)
        if i is None:
            return pos
        # a comment submitted after a push is dated after it, yet sits on the older head it was written
        # on: of the two, the older version is the one that was read
        return heads[max(i, heads.index(pos))] if pos in heads else heads[i]
    first = [d["notes"][0] for d in discussions if who(d["notes"][0]) == me]
    approvals = []
    for n in first:  # the head an approval was given on: the newest version that existed then
        if n["system"] and n["body"] == "approved this merge request":
            approvals += [(n["created_at"], v["head_commit_sha"])
                          for v in versions if ts(v["created_at"]) <= ts(n["created_at"])][:1]  # versions: newest first
    return baselines([(n["created_at"], n["body"], at(n)) for n in first if n.get("resolvable")], approvals)


def gitlab_mr(me, mr, approved_by, state, discussions, versions, commits):
    who = lambda n: n["author"]["username"]
    mine = [d for d in discussions if d["notes"][0].get("resolvable") and who(d["notes"][0]) == me]
    opened = [d for d in mine if not d["notes"][0].get("resolved")]
    human = lambda d: [n for n in d["notes"] if not n["system"]]
    commits = [{"sha": c["id"], "parents": c["parent_ids"]} for c in commits]
    seen, why = reviewed(gitlab_baselines(me, discussions, versions), mr["sha"], commits)
    ball = ("done" if me in approved_by or state == "approved"
            else "author" if state in ("requested_changes", "reviewed") else "mine")
    return {"draft": mr["draft"], "files": int(str(mr.get("changes_count") or 0).rstrip("+") or 0),
            "head": mr["sha"], "ball": ball, "reviewed_sha": seen, "unknown": why == UNKNOWN, "open_threads": len(opened),
            "answered": sum(who(human(d)[-1]) != me for d in opened),
            "commits": commits}


def gitlab_plan(repo):
    project = f"projects/{quote(repo, safe='')}"
    me = json.loads(sh(["glab", "api", "user"]))["username"]
    # Like reviewed-by:@me on GitHub: an MR you approved stays yours after you leave its reviewers.
    # ponytail: one you only left threads on, or whose approval a push reset, is not found - GitLab
    # has no filter for past participation. Scan open MRs' discussions if that ever matters.
    found, reviewer = {}, set()
    for query in (f"reviewer_username={me}", f"approved_by_usernames[]={me}"):
        for listed in glab_pages(f"{project}/merge_requests?state=opened&{query}"):
            found[listed["iid"]] = listed
            if query.startswith("reviewer"):
                reviewer.add(listed["iid"])
    for iid, listed in sorted(found.items()):
        if listed["author"]["username"] == me:
            continue
        base = f"{project}/merge_requests/{iid}"
        approved_by = [a["user"]["username"] for a in json.loads(sh(["glab", "api", f"{base}/approvals"]))["approved_by"]]
        if iid not in reviewer and me not in approved_by:
            continue  # a GitLab without approval filters ignores the parameter and lists every open MR
        mr = json.loads(sh(["glab", "api", base]))  # the list has no changes_count
        state = next((r["state"] for r in json.loads(sh(["glab", "api", f"{base}/reviewers"]))
                      if r["user"]["username"] == me), "unreviewed")
        yield ({"number": mr["iid"], "title": mr["title"], "author": {"login": mr["author"]["username"]},
                "url": mr["web_url"], "updatedAt": mr["updated_at"]},
               gitlab_mr(me, mr, approved_by, state, glab_pages(f"{base}/discussions"),
                         glab_pages(f"{base}/versions"), glab_pages(f"{base}/commits")))


# --- plan / run -----------------------------------------------------------------------------------

def plan(args):
    forge, host, repo = detect(args.forge)
    if not me_ok(forge):
        sys.exit(f"{forge} CLI is not authenticated - nothing was swept")
    items = []
    for meta, pr in (github_plan if forge == "github" else gitlab_plan)(repo):
        bucket, detail, steps = classify(pr)
        detail = noted(pr, bucket, detail)
        ref = f"{'!' if forge == 'gitlab' else ''}{meta['number']}"
        items.append({"number": meta["number"], "ref": ref, "title": meta["title"], "author": meta["author"]["login"],
                      "url": meta["url"], "updated": meta["updatedAt"][:10], "head": pr["head"],
                      "bucket": bucket, "detail": detail,
                      # -status: a sweep reads; with `status: on` a plain step would approve or block on its own
                      "steps": [" ".join([f"/combined-review:{s.split()[0]}", ref, *s.split()[1:], "-status"])
                                for s in steps]})
    out = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="review-sweep-")) / "plan.json"
    out.write_text(json.dumps({"forge": forge, "host": host, "repo": repo, "items": items}, ensure_ascii=False, indent=1),
                   encoding="utf-8")
    print(f"{forge} {host}/{repo}: {len(items)} open PR/MR where you are a reviewer")
    for bucket in ("review", "delta", "rereview", "merge_only", "waiting", "hold", "done"):
        rows = [i for i in items if i["bucket"] == bucket]
        if rows:
            print(f"\n{bucket} ({len(rows)}):")
            for i in rows:
                print(f"  {i['ref']}  {i['title']} ({i['author']}, {i['updated']})"
                      + (f" - {i['detail']}" if i["detail"] else "")
                      + ("".join(f"\n      {s}" for s in i["steps"])))
    print(f"\nPlan: {out}")


def in_clone(sha):
    return subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], capture_output=True).returncode == 0


def baseline(args):
    """The revision /rereview diffs from, and why. A revision a force-push took away gives way to the next one."""
    forge, _, repo = detect(args.forge)
    repo = args.repo or repo
    if forge == "github":
        found = github_baselines(gh_json("api", "user")["login"], gh_pages(f"repos/{repo}/pulls/{args.number}/reviews?per_page=100"),
                                 github_threads(repo, args.number))
    else:
        base = f"projects/{quote(repo, safe='')}/merge_requests/{args.number}"
        me = json.loads(sh(["glab", "api", "user"]))["username"]
        found = gitlab_baselines(me, glab_pages(f"{base}/discussions"), glab_pages(f"{base}/versions"))
    for sha, why in dict.fromkeys(found):
        if in_clone(sha):
            print(f"baseline: {sha} ({why})")
            return
        print(f"skipped: {sha} ({why}) is not in this clone - rebase or force-push")
    print("baseline: none - " + ("none of these revisions is left" if found else "no full review of yours on record"))


def me_ok(forge):
    cmd = ["gh", "api", "user"] if forge == "github" else ["glab", "api", "user"]
    return shutil.which(cmd[0]) and subprocess.run(cmd, capture_output=True).returncode == 0


LIVE = set()  # sessions still running, killed with their children when the sweep itself is stopped
STOP = threading.Event()  # set when the sweep is stopped: no further step may start


def kill_tree(proc):
    """The session and everything it started: on Windows `claude` is claude.cmd, and its node outlives it."""
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        # The second vendor runs in a process group of its own (vendor-run.py), and a SIGKILL leaves its
        # cleanup handler no chance: kill every group the session's descendants are in. Groups are
        # stopped and listed again until no new one shows up - a stopped process starts nothing, and a
        # fork already under way surfaces in the next listing - and only then killed.
        # ponytail: a descendant that forks into a new session and exits before the listing is
        # reparented to pid 1 and escapes the tree walk; only a cgroup or a job object would catch it.
        groups = {proc.pid}
        for _ in range(10):
            for group in groups:
                signal_group(group, signal.SIGSTOP)
            found = groups | descendant_groups(proc.pid)
            if found == groups:
                break
            groups = found
        for group in groups:
            signal_group(group, signal.SIGKILL)
    proc.wait()


def signal_group(group, sig):
    try:
        os.killpg(group, sig)
    except ProcessLookupError:
        pass
    except PermissionError:
        if sig == signal.SIGKILL:
            print(f"cannot kill process group {group}: permission denied; it may still be running", file=sys.stderr)


def descendant_groups(pid):
    """Process groups of everything below pid, except our own."""
    try:
        r = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid="], capture_output=True, text=True)
    except OSError as e:
        r = None
        why = str(e)
    if r is None or r.returncode:
        why = why if r is None else f"ps exited {r.returncode}: {r.stderr.strip()}"
        # the session's own group is still killed by the caller
        print(f"cannot list processes ({why}); only the session's own process group is killed", file=sys.stderr)
        return set()
    rows = r.stdout
    procs = [tuple(map(int, r.split())) for r in rows.splitlines()
             if len(r.split()) == 3 and all(x.isdigit() for x in r.split())]
    children, found, todo = {}, set(), [pid]
    for p, pp, g in procs:
        children.setdefault(pp, []).append((p, g))
    while todo:
        for p, g in children.get(todo.pop(), []):
            found.add(g)
            todo.append(p)
    return found - {os.getpgrp()}


def run_item(item, outdir, timeout, claude):
    results = []
    for k, step in enumerate(item["steps"]):
        if STOP.is_set():
            break
        report = outdir / f"{item['number']}-{k}-{step.split()[0].rsplit(':', 1)[1]}.md"
        with open(report, "w", encoding="utf-8") as out, open(report.with_suffix(".err"), "w", encoding="utf-8") as err:
            # own process group, so a timeout takes down the agents and tools the session started too
            proc = subprocess.Popen([claude, "-p", step], stdout=out, stderr=err, start_new_session=True)
            LIVE.add(proc)
            if STOP.is_set():  # stopped between the start and the line above: the kill pass missed it
                kill_tree(proc)
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_tree(proc)
                rc = None
            finally:
                LIVE.discard(proc)
        # Exit 0 with text is not yet a review: a session that stopped early ("cannot check out ...")
        # or never loaded the command also prints something. Both reports open with a "## " heading.
        if rc is None:
            status = f"failed (no result in {timeout}s)"
        elif rc:
            status = f"failed (exit {rc}, see {report.with_suffix('.err')})"
        elif not any(line.startswith("## ") for line in report.read_text(encoding="utf-8", errors="replace").splitlines()):
            status = "failed (the session ended without a report - read the file)"
        else:
            status = "ok"
        results.append({"step": step, "status": status, "report": str(report)})
        print(f"{item['ref']}  {status:<8}  {step}\n      {report}", flush=True)
    return {"ref": item["ref"], "head": item["head"], "results": results}


def pane_command(item):
    """What a herdr pane runs: the link, the steps still to type, then an interactive session on the first."""
    later = "".join(f"; echo {shlex.quote('then: ' + s)}" for s in item["steps"][1:])
    return f"clear; echo {shlex.quote(item['url'])}{later}; claude {shlex.quote(item['steps'][0])}"


def panes(items, per_workspace=3):
    """Opt-in, herdr only: interactive sessions to watch, three panes per workspace. Reports stay in the panes."""
    def herdr(*args):
        out = sh(["herdr", *args])
        return json.loads(out) if out.strip() else {}
    cwd = os.getcwd()
    for n in range(0, len(items), per_workspace):
        chunk = items[n:n + per_workspace]
        label = f"review {n // per_workspace + 1}"
        ids = [herdr("workspace", "create", "--cwd", cwd, "--label", label, "--no-focus")["result"]["root_pane"]["pane_id"]]
        for k in range(1, len(chunk)):  # equal columns: ratio is the share kept by the pane being split
            ids.append(herdr("pane", "split", "--pane", ids[-1], "--direction", "right", "--ratio",
                             f"{1 / (len(chunk) - k + 1):.4f}", "--cwd", cwd, "--no-focus")["result"]["pane"]["pane_id"])
        for pane, item in zip(ids, chunk):
            herdr("pane", "rename", pane, item["ref"])
            herdr("pane", "run", pane, pane_command(item))
        print(f"{label}: " + ", ".join(i["ref"] for i in chunk))


def run(args):
    plan_path = Path(args.plan)
    items = [i for i in json.loads(plan_path.read_text(encoding="utf-8"))["items"] if i["steps"]]
    if args.only:
        keep = {s.strip().lstrip("!") for s in args.only.split(",")}
        items = [i for i in items if str(i["number"]) in keep]
        if missing := keep - {str(i["number"]) for i in items}:
            sys.exit(f"--only: nothing to run for {', '.join(sorted(missing))} - not in the plan, or its bucket has no steps")
    if args.panes:
        if not shutil.which("herdr"):
            sys.exit("--panes needs herdr on PATH; without it, drop the flag - the headless run needs no multiplexer")
        return panes(items)
    claude = shutil.which("claude")
    if not claude:
        sys.exit("NO_HEADLESS_RUNNER: `claude` is not on PATH - run the plan's steps one after another in this session")
    outdir = Path(tempfile.mkdtemp(prefix="review-sweep-"))  # 0700: reports of private repos
    print(f"Reports: {outdir}", flush=True)  # first, so a stopped sweep still leaves its finished reports
    if os.name != "nt":
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # through the finally below
    # ponytail: the sessions share one clone, so two fetches of the same base can collide on a ref
    # lock. That session then fails and is reported as failed; rerun it with --only, or use --jobs 1.
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        try:
            done = list(pool.map(lambda i: run_item(i, outdir, args.timeout, claude), items))
        finally:  # stopped: no session may outlive the sweep and keep spending, none may start
            STOP.set()
            pool.shutdown(wait=False, cancel_futures=True)
            for proc in list(LIVE):
                kill_tree(proc)
    (outdir / "results.json").write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    failed = sum(r["status"] != "ok" for d in done for r in d["results"])
    print(f"\n{len(done)} PR/MR, {failed} failed steps. Results: {outdir / 'results.json'}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    os.umask(0o077)
    sys.stdout.reconfigure(encoding="utf-8")  # titles in Kazakh do not encode in a cp1251 console
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("plan")
    a.add_argument("--forge", choices=["github", "gitlab"])
    a.add_argument("--out")
    c = sub.add_parser("baseline")
    c.add_argument("number", type=int)
    c.add_argument("--forge", choices=["github", "gitlab"])
    c.add_argument("--repo", help="group/project or owner/repo when the PR/MR is not in origin's project")
    b = sub.add_parser("run")
    b.add_argument("plan")
    b.add_argument("--jobs", type=int, default=3)
    b.add_argument("--timeout", type=int, default=2400)
    b.add_argument("--only")
    b.add_argument("--panes", action="store_true", help="herdr panes with interactive sessions instead of headless runs")
    args = p.parse_args()
    {"plan": plan, "run": run, "baseline": baseline}[args.cmd](args)
