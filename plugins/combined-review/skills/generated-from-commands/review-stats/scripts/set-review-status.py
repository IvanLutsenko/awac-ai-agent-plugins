#!/usr/bin/env python3
"""Set your review status on a PR/MR from your own threads on the forge.

  set-review-status.py NUMBER --head SHA --review clean|findings|incomplete
                       [--hold ID,ID] [--body TEXT] [--forge github|gitlab] [--repo PATH] [--dry-run]

Run from the project's clone; --repo names another project on the same host. The caller says what it knows and the forge cannot: the head it
reviewed, how the review ended, and which open threads must not count against the author (--hold:
confirmed fixed and only waiting to be resolved, your own finding you judged wrong, no verdict).
Everything else is read here: whose PR/MR it is, whether you review it, your threads, your status.

  one of your threads is open and not held          -> request changes
  none open, review clean, head unchanged           -> approve, pinned to that head
  anything else                                     -> nothing, with the reason

Writes only when the user-level config (--user-config) says `status: on`: the caller is a model
following instructions, and a project file from the branch under review must not switch this on.

Prints `before: <state>` and then `set: <status>` or `none: <reason>`. Exit 1 when a write failed.
"""
import argparse
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

_spec = importlib.util.spec_from_file_location("review_sweep", Path(__file__).with_name("review-sweep.py"))
S = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S)

THREADS = """query($owner:String!,$name:String!,$n:Int!,$after:String){repository(owner:$owner,name:$name){
pullRequest(number:$n){reviewThreads(first:100,after:$after){pageInfo{hasNextPage endCursor}
nodes{id isResolved resolvedBy{login} comments(first:1){nodes{author{login} createdAt}}}}}}}"""


def decide(f):
    """-> (action, reason). action: 'approve' | 'request_changes' | None.

    f: forge, open (PR/MR not merged or closed), draft, own, reviewer, open_ids / foreign_ids (your threads:
    unresolved / resolved by someone else), late_ids (open ones newer than your approval), threads
    (how many are yours at all), state ('approved' |
    'requested_changes' | anything else), approved_head (the head your approval stands on, or None),
    head (reviewed), head_now, review, hold.
    """
    if not f["open"]:
        return None, "the PR/MR is merged or closed"
    if f["draft"]:
        return None, "it is a draft"
    if f["own"]:
        return None, "it is your own PR/MR"
    if not f["reviewer"]:
        return None, "you are not a reviewer of it"
    blocking = sorted(set(f["open_ids"]) - set(f["hold"]))
    if blocking:
        if (f["state"] == "approved" and f["approved_head"] in (None, f["head_now"])
                and not set(blocking) & set(f["late_ids"])):
            # every open thread is older than the approval: it was given over them, by hand or by a
            # run that saw them, and is not this script's to take back. A newer thread is.
            return None, f"you approved this head with {len(blocking)} thread(s) of yours open - the approval is left alone"
        if f["state"] == "requested_changes":
            return None, f"request changes is already set ({len(blocking)} open thread(s) of yours)"
        if f["forge"] == "github" and f["review"] == "incomplete":
            # a GitHub review is recorded against the head: it would mark code nobody read as reviewed
            return None, f"{len(blocking)} open thread(s) of yours, but the review is incomplete - no review submitted"
        return "request_changes", f"{len(blocking)} open thread(s) of yours"
    if f["open_ids"]:
        return None, f"{len(f['open_ids'])} open thread(s) of yours wait to be resolved or withdrawn - nothing to ask of the author"
    if f["foreign_ids"]:
        return None, "thread(s) of yours were resolved by someone else, check them: " + ", ".join(map(str, f["foreign_ids"]))
    if f["review"] == "findings":
        return None, "the review kept findings that are not on the PR/MR"
    if f["review"] != "clean":
        return None, "the review is incomplete"
    if f["head"] != f["head_now"]:
        return None, f"the branch moved: reviewed {f['head'][:8]}, now {f['head_now'][:8]}"
    if f["state"] == "requested_changes" and not f["threads"]:
        return None, "request changes is set and none of your threads explains it - set by hand, lift it yourself"
    if f["state"] == "approved" and f["approved_head"] in (None, f["head"]):
        return None, "already approved"
    return "approve", "no open threads of yours, clean review"


def run(cmd, stdin=None):
    r = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, r.stdout, r.stderr.strip()[:400]


def glab_graphql(query):
    rc, out, err = run(["glab", "api", "--method", "POST", "graphql", "-H", "Content-Type: application/json",
                        "--input", "-"], json.dumps({"query": query}))
    try:
        data = json.loads(out)
    except ValueError:
        data = {}
    return rc, data, err


def gitlab_facts(repo, n):
    base = f"projects/{quote(repo, safe='')}/merge_requests/{n}"
    me = json.loads(S.sh(["glab", "api", "user"]))["username"]
    mr = json.loads(S.sh(["glab", "api", base]))
    states = {r["user"]["username"]: r["state"] for r in json.loads(S.sh(["glab", "api", f"{base}/reviewers"]))}
    approved = me in [a["user"]["username"] for a in json.loads(S.sh(["glab", "api", f"{base}/approvals"]))["approved_by"]]
    discussions = S.glab_pages(f"{base}/discussions")
    mine = [d for d in discussions
            if d["notes"][0].get("resolvable") and d["notes"][0]["author"]["username"] == me]
    done = [d for d in mine if d["notes"][0].get("resolved")]
    opened = [d for d in mine if d not in done]
    approvals = [S.ts(n["created_at"]) for d in discussions for n in d["notes"] if n.get("system")
                 and n["author"]["username"] == me and n["body"] == "approved this merge request"]
    # no approval note to date it by: every open thread counts as newer
    late = [d["id"] for d in opened
            if not approvals or S.ts(d["notes"][0]["created_at"]) > max(approvals)]
    return {"forge": "gitlab", "open": mr["state"] == "opened", "draft": bool(mr.get("draft")), "own": mr["author"]["username"] == me,
            "reviewer": me in states, "threads": len(mine),
            "open_ids": [d["id"] for d in opened], "late_ids": late,
            "foreign_ids": [d["id"] for d in done if (d["notes"][0].get("resolved_by") or {}).get("username") != me],
            # GitLab drops an approval when the approved code changes (where the project says so) and
            # reports none then; an approval that survived a push is the project's own rule
            "state": "approved" if approved else states.get(me, "none"), "approved_head": None,
            "head_now": mr["sha"], "base": base, "repo": repo, "n": n}


def github_threads(repo, n):
    owner, name = repo.split("/")
    nodes, after = [], None
    while True:
        args = ["api", "graphql", "-f", f"query={THREADS}", "-f", f"owner={owner}", "-f", f"name={name}",
                "-F", f"n={n}"] + (["-f", f"after={after}"] if after else [])
        page = S.gh_json(*args)["data"]["repository"]["pullRequest"]["reviewThreads"]
        nodes += page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return nodes
        after = page["pageInfo"]["endCursor"]


def github_facts(repo, n):
    base = f"repos/{repo}/pulls/{n}"
    me = S.gh_json("api", "user")["login"]
    pr = S.gh_json("api", base)
    author = lambda t: ((t["comments"]["nodes"] or [{}])[0].get("author") or {}).get("login")
    mine = [t for t in github_threads(repo, n) if author(t) == me]
    # your newest review that carries a status; a comment-only or pending one changes nothing
    reviews = [r for r in S.gh_pages(f"{base}/reviews?per_page=100")
               if (r.get("user") or {}).get("login") == me and r["state"] in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED")]
    last = reviews[-1] if reviews else {}
    opened = [t for t in mine if not t["isResolved"]]
    when = lambda t: S.ts(t["comments"]["nodes"][0]["createdAt"])
    state = {"APPROVED": "approved", "CHANGES_REQUESTED": "requested_changes"}.get(last.get("state"), "none")
    return {"forge": "github", "open": pr["state"] == "open", "draft": bool(pr.get("draft")), "own": pr["user"]["login"] == me,
            "reviewer": bool(reviews or mine or me in [u["login"] for u in pr.get("requested_reviewers", [])]),
            "threads": len(mine), "open_ids": [t["id"] for t in opened],
            "late_ids": [t["id"] for t in opened if not last.get("submitted_at") or when(t) > S.ts(last["submitted_at"])],
            "foreign_ids": [t["id"] for t in mine if t["isResolved"] and (t.get("resolvedBy") or {}).get("login") != me],
            "state": state, "approved_head": last.get("commit_id") if state == "approved" else None,
            "head_now": pr["head"]["sha"], "base": base, "repo": repo, "n": n}


def gitlab_set(f, action, body):
    """-> error text or None."""
    if action == "approve":
        rc, _, err = run(["glab", "api", "-X", "POST", f"{f['base']}/approve", "-F", f"sha={f['head']}"])
        # 409: the branch moved after the read above - the server is the guard. An approve removes
        # your own request changes on the server (seen live on 19.5), so there is nothing to lift.
        return f"approve refused: {err}" if rc else None
    mutation, field = "mergeRequestRequestChanges", "request changes not set"
    rc, data, err = glab_graphql(f'mutation {{ {mutation}(input: {{projectPath: "{f["repo"]}", iid: "{f["n"]}"}}) {{ errors }} }}')
    errors = ((data.get("data") or {}).get(mutation) or {}).get("errors")
    if rc or errors != []:
        return f"{field}: {err or errors or data.get('errors') or 'no answer'}"
    return None


def github_set(f, action, body):
    event = "APPROVE" if action == "approve" else "REQUEST_CHANGES"
    cmd = ["gh", "api", "-X", "POST", f"{f['base']}/reviews", "-f", f"event={event}", "-f", f"commit_id={f['head']}"]
    rc, _, err = run(cmd + (["-f", f"body={body}"] if action == "request_changes" else []))
    return f"{event} refused: {err}" if rc else None


def status_on(path):
    """`status: on` in the frontmatter of the user-level config; a missing file is off."""
    try:
        text = Path(path).expanduser().read_text(encoding="utf-8")
    except OSError:
        return False
    front = text.split("---", 2)[1] if text.startswith("---") else ""
    return bool(re.search(r"^status:[ \t]*on[ \t]*(#.*)?$", front, re.M))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("number", type=int)
    p.add_argument("--head", required=True, help="the head commit the review covered")
    p.add_argument("--review", required=True, choices=["clean", "findings", "incomplete"])
    p.add_argument("--hold", default="", help="comma-separated ids of open threads that do not ask anything of the author")
    p.add_argument("--body", help="GitHub request-changes text; default names the number of open threads")
    p.add_argument("--forge", choices=["github", "gitlab"])
    p.add_argument("--repo", help="group/project or owner/repo when the PR/MR is not in origin's project")
    p.add_argument("--user-config", default="~/.claude/combined-review.md")
    p.add_argument("--dry-run", action="store_true", help="read and decide, write nothing")
    a = p.parse_args()
    forge, _, repo = S.detect(a.forge)
    repo = a.repo or repo
    f = (github_facts if forge == "github" else gitlab_facts)(repo, a.number)
    hold = [h.strip() for h in a.hold.split(",") if h.strip()]
    unknown = [h for h in hold if h not in f["open_ids"]]
    if unknown:  # a mistyped id would silently turn "nothing to ask" into request changes
        sys.exit("failed: --hold names what is not an open thread of yours: " + ", ".join(unknown))
    f.update(head=a.head, review=a.review, hold=hold)
    action, reason = decide(f)
    print(f"before: {f['state']}")
    if not action:
        print(f"none: {reason}")
        return
    if a.dry_run:
        print(f"would set: {action} ({reason})")
        return
    if not status_on(a.user_config):
        print(f"none: `status: on` is not set in {a.user_config} - nothing written (it would be: {action})")
        return
    body = a.body or f"{len(set(f['open_ids']) - set(f['hold']))} open review thread(s)."
    error = (github_set if forge == "github" else gitlab_set)(f, action, body)
    if error:
        sys.exit(f"failed: {error}")
    try:
        now = (github_facts if forge == "github" else gitlab_facts)(repo, a.number)
    except (SystemExit, Exception) as e:  # the write went through; say so, or the report claims nothing was set
        sys.exit(f"set: {action} ({reason}) - sent, but the forge could not be read back: {e}")
    after = now["state"]
    print(f"set: {action} ({reason}); the forge now shows: {after}")
    if after != {"approve": "approved", "request_changes": "requested_changes"}[action]:
        sys.exit("failed: the forge does not show the status that was set")
    if action == "approve" and now["approved_head"] not in (None, now["head_now"]):
        # GitHub has no server-side pin: a push between the read and the write leaves the approval behind
        sys.exit(f"failed: approved {a.head[:8]}, but the head is now {now['head_now'][:8]} - that commit is not approved")


if __name__ == "__main__":
    main()
