#!/usr/bin/env python3
"""Post inline, resolvable review threads to a GitLab MR as diff-anchored notes.

Encodes the ONE mechanism that actually anchors a note to a line:
a JSON body with a nested `position` object sent via `glab api --input`
with an explicit `Content-Type: application/json` header.

Do NOT use `glab api -f "position[new_line]=.."`: the bracket keys are sent
as flat JSON keys, GitLab ignores them, and you silently get a plain
(non-anchored) comment instead of an inline thread.

Usage:
    post-gitlab-mr-threads.py --repo <path-or-id> --mr <iid> --threads <file.json> \
        --expected-head <sha>

  --repo           "group/project" (URL-encoded automatically) or numeric project id
  --mr             MR iid (the !N number)
  --threads        JSON file: [{"path": "...", "line": 42, "body": "..."}, ...]
                    Optional per entry: `source` (the agent the finding came from),
                    `severity` and `class` (the kind of defect): one lowercase name each (`[a-z0-9_-]`), anything
                    else stops the run before anything is posted. They go into a hidden
                    marker that ends every posted thread, which `review-stats.py` reads.
                    `line` is the line number in the NEW (post-change) file; it must be
                    an added or in-hunk line of the MR diff, or GitLab rejects it.
                    A finding on a line the MR removed carries `old_line` instead of
                    `line`: its number in the OLD (pre-change) file, a `-` line of the
                    diff. Add `old_path` when the file was renamed and its old name
                    differs from `path`.
                    An entry with both `line` and `old_line`, or with neither,
                    stops the run before anything is posted. So does an entry that
                    is not an object, a `path` or `body` that is not a non-empty string,
                    or a line number that is not a positive integer.
  --footer         Optional. One visible line added under every posted thread, for
                    example a request to rate the finding with a thumbs-up or -down.
  --coverage       `full` when the review behind these threads read everything up to
                    --expected-head and every agent of it finished, else `partial` (the
                    default). Goes into the marker with that SHA: `/rereview` takes the
                    revision of a full review as read and diffs from it.
  --expected-head  SHA the findings were analyzed against. Required: compared against
                    the MR's live diff_refs.head_sha before posting anything; if the
                    branch moved since analysis, nothing is posted and the script exits
                    non-zero.

Reads diff_refs from the MR itself, so the caller only supplies findings.

Before posting, reads the MR's existing discussions and skips findings whose
`new_path` + `new_line` (for a removed line, `old_path` + `old_line`) already carry
a thread anchored to the current head — anyone's: `[DUP]`. Whose it is does not change what to do (never pile a
second thread onto a discussed line), so the author is not read at all. A skip is not
a failure — exit code is non-zero only if a thread that was actually attempted failed
to anchor.
"""
import argparse, json, subprocess, sys, tempfile, os, re


ZWSP = "\u200b"
# Only a closed fence is exempt; an unclosed one stays prose. Errors here must fall to the safe side.
_FENCE = re.compile(r"(^ {0,3}(?:```[^`\n]*\n.*?^ {0,3}```|~~~[^\n]*\n.*?^ {0,3}~~~)[ \t]*$)", re.M | re.S)
# one line only (a stray backtick must not swallow paragraphs); runs match whole, as in CommonMark
_INLINE = re.compile(r"(?<!`)(`+)(?!`)([^\n]+?)(?<!`)\1(?!`)")


def neutralize(body):
    """Defuse text an agent may have copied from the diff or MR before it is posted as you.

    A line starting with `/` is a GitLab quick action (`/merge`, `/approve`, `/assign`) run with
    the poster's rights; `@name` pings people. Both get a zero-width space after the trigger
    character. Fenced blocks and inline code are left byte-exact: quick actions and mentions
    don't fire there, and a snippet must stay copy-pasteable.
    """
    def prose(t):
        t = re.sub(r"^(\s*)/", r"\1/" + ZWSP, t, flags=re.M)  # before inline split: line starts only
        parts = _INLINE.split(t)  # [text, ticks, code, text, ...]
        for i in range(0, len(parts), 3):
            parts[i] = re.sub(r"@(?=[\w-])", "@" + ZWSP, parts[i])
        out, i = [], 0
        while i < len(parts):
            out.append(parts[i])
            if i + 2 < len(parts):
                out.append(parts[i + 1] + parts[i + 2] + parts[i + 1])
            i += 3
        return "".join(out)
    chunks = _FENCE.split(body)  # odd indexes are fenced blocks
    return "".join(c if i % 2 else prose(c) for i, c in enumerate(chunks))
from urllib.parse import quote


# One lowercase name, as an agent or a report section is called: `code-reviewer`, `critical`.
META = re.compile(r"(?!.*--)[a-z0-9][a-z0-9_-]{0,39}")


def meta_ok(v):
    return isinstance(v, str) and META.fullmatch(v) is not None


# Fixed words, never built from thread data, one line, no `--` (it would end the HTML comment): whoever opens the comment for editing sees what the tag is.
NOTE = "machine tag of the combined-review plugin, read by /review-stats: do not edit, keep it the last line of the comment"


def marker(t, rev=None, full=False):
    """Hidden HTML comment that ends every posted thread: `review-stats.py` finds the plugin's
    threads by it, whoever posted them. `source`, `severity` and `class` of the entry are optional.
    `rev` and `full` come from the run, never from the entry: `review-sweep.py` reads them.
    `resolve_anchors` refuses a malformed one before anything is posted; here a value that is
    not one plain name is left out, never reshaped, so nothing can close the comment or fake
    a field."""
    parts = ["combined-review v=1"]
    for key in ("source", "severity", "class"):
        if meta_ok(t.get(key)):
            parts.append(f"{key}={t[key]}")
    if rev:
        parts.append(f"rev={rev} full={int(full)}")
    return "<!-- " + " ".join(parts) + " | " + NOTE + " -->"


def final_body(t, footer=None, rev=None, full=False):
    """What goes to the forge: the neutralized finding, the optional visible footer, the marker."""
    return "\n\n".join(x for x in (neutralize(t["body"]), neutralize(footer or "").strip(), marker(t, rev, full)) if x)


def glab_api(path, method=None, headers=None, input_file=None, paginate=False):
    args = ["glab", "api", path]
    if method:
        args += ["-X", method]
    if paginate:
        args += ["--paginate"]
    for h in headers or []:
        args += ["-H", h]
    if input_file:
        args += ["--input", input_file]
    r = subprocess.run(args, capture_output=True, text=True)
    if paginate and r.returncode != 0:
        # `glab api --paginate` streams one page at a time. A failure on page 2+
        # (rate limit, dropped connection, expired token) leaves the earlier pages
        # on stdout as valid JSON, so the caller would decode a partial list and
        # treat it as the complete one - and post duplicates against it.
        sys.exit(
            f"`glab api --paginate {path}` failed (exit {r.returncode}) after "
            f"{len(r.stdout)} bytes: {(r.stderr or r.stdout)[:300]}"
        )
    return r.stdout, r.stderr


def get_mr(proj, mr):
    out, err = glab_api(f"projects/{proj}/merge_requests/{mr}")
    try:
        data = json.loads(out)
        data["diff_refs"]["head_sha"]
        return data
    except Exception:
        sys.exit(f"cannot read diff_refs for {proj}!{mr}: {(out + err)[:300]}")


def author_line(mr):
    """`Name (@login) · URL` - the last line of the run, so the summary the user reads
    names who receives the threads. Login alone when the forge returns no name."""
    author = mr.get("author") or {}
    login, name = author.get("username"), author.get("name")
    if not login:
        return ""
    who = f"{name} (@{login})" if name else f"@{login}"
    return f"{who} · {mr.get('web_url', '')}".rstrip(" ·")


def get_discussions(proj, mr):
    """All discussions of the MR. `--paginate` matters: an MR with 100+ threads
    hides the older ones on page 2+, and a partial read posts duplicates."""
    out, err = glab_api(
        f"projects/{proj}/merge_requests/{mr}/discussions?per_page=100", paginate=True
    )
    # A failed `glab` call leaves stdout empty; an MR with no threads still returns `[]`.
    # Without this the decode loop below never runs, returns [], and dedup silently turns off.
    if not out.strip():
        sys.exit(f"cannot read discussions for {proj}!{mr}: {err[:300] or 'empty response'}")
    # --paginate emits one JSON array per page, concatenated - decode them in turn.
    dec, items, i = json.JSONDecoder(), [], 0
    try:
        while i < len(out):
            page, i = dec.raw_decode(out, i)
            items += page
            while i < len(out) and out[i].isspace():
                i += 1
        return items
    except Exception:
        sys.exit(f"cannot read discussions for {proj}!{mr}: {(out + err)[:300]}")


def line_number(t, key):
    """`t[key]` as a line number. JSON `true` is a Python bool, which is an int,
    so `type(...) is int` is the check: `line: true` must not post on line 1."""
    x = t[key]
    if type(x) is not int or x < 1:
        raise ValueError(f"`{key}` must be a positive integer, got {x!r}")
    return x


def anchor_of(t):
    """("new", path, line) for a thread entry, or ("old", old_path, old_line) for a
    removed line. Raises ValueError for an entry with both `line` and `old_line`, or
    with neither."""
    if t.get("old_line") is not None:
        if t.get("line") is not None:
            raise ValueError("a thread takes `line` or `old_line`, not both")
        return "old", t.get("old_path") or t["path"], line_number(t, "old_line")
    if t.get("line") is None:
        raise ValueError("a thread needs `line` or `old_line`")
    return "new", t["path"], line_number(t, "line")


def resolve_anchors(threads):
    """Anchors of all entries, in order. Exits on the first malformed one, so a bad
    entry stops the run before anything is posted, not halfway through it: every
    field the posting loop reads is checked here."""
    if not isinstance(threads, list):
        sys.exit(f"threads file must hold a JSON list, got {type(threads).__name__} - nothing posted")
    anchors = []
    for i, t in enumerate(threads, 1):
        label = "<no path>"
        try:
            if not isinstance(t, dict):
                raise ValueError(f"an entry must be an object, got {type(t).__name__}")
            path = t.get("path")
            if not isinstance(path, str) or not path:
                raise ValueError("a thread needs `path` as a non-empty string")
            label = path
            old_path = t.get("old_path")
            if old_path is not None and (not isinstance(old_path, str) or not old_path):
                raise ValueError("`old_path`, when given, must be a non-empty string")
            body = t.get("body")
            if not isinstance(body, str) or not body.strip():
                raise ValueError("a thread needs `body` as a non-empty string")
            for key in ("source", "severity", "class"):
                # a mangled name would open a new row in review-stats and cannot be fixed after posting
                if t.get(key) is not None and not meta_ok(t[key]):
                    raise ValueError(f"`{key}`, when given, must be one lowercase name like `code-reviewer`, got {t[key]!r}")
            anchors.append(anchor_of(t))
        except (ValueError, TypeError) as e:
            sys.exit(f"threads[{i}] {label}: {e} - nothing posted")
    return anchors


def match_thread(discussions, path, line, side="new", head=None):
    """Is this finding's line already covered by an existing thread?

    Match is on the first note's `position.new_path` + `new_line`; a thread with
    `position: null` is a plain MR comment, not anchored to a line, and never matches.
    A removed line (`side="old"`) matches on `old_path` + `old_line` with no
    `new_line`: a position with both numbers is an unchanged line, a different place.
    With `head`, only threads anchored to that revision count. GitLab moves a thread to the
    new head while its line is unchanged and leaves it on the old revision once the line
    changes, so the same number on an older revision is other text, not this line.

    Returns (outcome, discussion_id):
      ("post", None)   - nothing there, post it
      ("dup", <id>)    - a thread is already on that line; skip and name it
    """
    for d in discussions:
        notes = d.get("notes") or []
        if not notes:
            continue
        pos = notes[0].get("position") or {}
        if head and pos.get("head_sha") != head:
            continue
        if side == "old":
            if (
                pos.get("old_path") != path
                or pos.get("old_line") != line
                or pos.get("new_line") is not None
            ):
                continue
        elif pos.get("new_path") != path or pos.get("new_line") != line:
            continue
        return "dup", d.get("id")
    return "post", None


def build_position(refs, path, line, side="new", old_path=None):
    pos = {
        "position_type": "text",
        "base_sha": refs["base_sha"],
        "start_sha": refs["start_sha"],
        "head_sha": refs["head_sha"],
        "new_path": path,
        "old_path": old_path or path,
    }
    pos["old_line" if side == "old" else "new_line"] = line
    return pos


def post_thread(proj, mr, refs, path, line, body, side="new", old_path=None):
    payload = {
        "body": body,
        "position": build_position(refs, path, line, side, old_path),
    }
    fd, fn = tempfile.mkstemp(suffix=".json")
    os.write(fd, json.dumps(payload).encode())
    os.close(fd)
    try:
        out, err = glab_api(
            f"projects/{proj}/merge_requests/{mr}/discussions",
            method="POST",
            headers=["Content-Type: application/json"],
            input_file=fn,
        )
    finally:
        os.unlink(fn)
    try:
        d = json.loads(out)
        n = d["notes"][0]
        pos = n.get("position") or {}
        if side == "old":
            ok = (
                n.get("type") == "DiffNote"
                and pos.get("old_path") == (old_path or path)
                and pos.get("old_line") == line
                and pos.get("new_line") is None
            )
            return ok, (
                f"{d['id'][:10]} type={n.get('type')} "
                f"old_path={pos.get('old_path')} old_line={pos.get('old_line')}"
            ), d["id"]
        ok = n.get("type") == "DiffNote" and pos.get("new_line") == line
        return ok, f"{d['id'][:10]} type={n.get('type')} line={pos.get('new_line')}", d["id"]
    except Exception:
        return False, (out + err)[:300], None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--mr", required=True)
    ap.add_argument("--threads", required=True)
    ap.add_argument("--expected-head", required=True)
    ap.add_argument("--footer", help="one visible line added under every thread, e.g. a request to rate it")
    ap.add_argument("--coverage", choices=["full", "partial"], default="partial",
                    help="full: the review read everything up to --expected-head and every agent finished")
    a = ap.parse_args()

    proj = a.repo if a.repo.isdigit() else quote(a.repo, safe="")
    threads = json.load(open(a.threads))
    anchors = resolve_anchors(threads)
    mr = get_mr(proj, a.mr)
    refs = mr["diff_refs"]

    if refs["head_sha"] != a.expected_head:
        sys.exit(
            f"branch moved: analyzed {a.expected_head}, now {refs['head_sha']}"
        )

    discussions = get_discussions(proj, a.mr)

    ok = tried = skipped = 0
    posted = {}  # anchor -> thread posted by this run: `discussions` was read once, before the loop
    for t, anchor in zip(threads, anchors):
        side, at_path, line = anchor
        path = t["path"]
        short = f"{path.split('/')[-1]}:{line}" + (" (removed)" if side == "old" else "")
        outcome, did = ("dup", posted[anchor]) if anchor in posted else match_thread(discussions, at_path, line, side, refs["head_sha"])
        if outcome == "dup":
            skipped += 1
            print(f"[DUP] {short} -> thread {did} already on that line, not posted")
            continue
        tried += 1
        good, msg, did = post_thread(
            proj, a.mr, refs, path, line, final_body(t, a.footer, a.expected_head, a.coverage == "full"), side, t.get("old_path")
        )
        print(f"[{'OK ' if good else 'ERR'}] {short} -> {msg}")
        ok += 1 if good else 0
        if good:
            posted[anchor] = did  # the full id: the caller replies into that discussion by it
    print(f"--- {ok}/{tried} inline threads posted, {skipped} skipped as already covered ---")
    if line := author_line(mr):
        print(line)
    sys.exit(0 if ok == tried else 1)


if __name__ == "__main__":
    main()
