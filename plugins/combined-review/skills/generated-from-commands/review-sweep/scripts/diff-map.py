#!/usr/bin/env python3
"""Position maps of a change: which lines it adds, which it takes away, and what no line shows.

  diff-map.py positions --spec SPEC [--own SPEC] [--untracked] --out DIR
  diff-map.py since --baseline SHA --head SHA --target REF --spec SPEC --out DIR

SPEC is what `git diff` takes: `origin/main...pr/7`, `<sha>..pr/7`, `HEAD`. Run it anywhere in the clone.

`positions` (/review) writes to DIR
  positions.txt  `path:line` of every added line, numbered in the new file. With --own only the lines that
                 the --own diff adds too: a merge of the target branch is in the delta and not in the PR/MR.
  unread.txt     `path<TAB>why` of what has no readable line: binary, mode change, symlink, submodule. Taken
                 from the whole PR/MR (--own when given), so a file named once stays named.
  touched.txt    every path the whole PR/MR touches, also files that only lost lines; both names of a rename.
`--untracked` adds the files git does not track yet.

`since` (/rereview) answers what is new between BASELINE and HEAD; SPEC is the PR/MR's own diff. It writes
  positions.new  lines added since the baseline that are the PR/MR's own
  removed.new    `path<TAB>text` of lines removed since, minus those the target branch removed; also the
                 other changes with no line of their own in the PR/MR diff: `path<TAB>(renamed to ...)`,
                 `(file deleted)`, `(empty file added)`, `(back as in the target branch) <text>`
  positions.txt  positions.new, or the full PR/MR map when nothing was added
  unread.txt, touched.txt  as above, for the whole PR/MR
and ends on `verdict: new`, `verdict: unread-only` (only files from unread.txt changed) or
`verdict: nothing-new`. Never decided by the number of lines alone: a replaced binary has none.

A failed git command exits 2 with `POSITION MAP FAILED: ...` / `verdict: failed: ...` and leaves no map.
"""
import argparse
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path

# One set of flags for every diff: two maps are compared by path and number, and the user's own
# diff.* settings (noprefix, interHunkContext, external, color) must not shift either. Submodules: git's own
# default, over `ignore = all` in a .gitmodules that comes with the branch.
DIFF = ["-c", "core.quotepath=off", "diff", "-M", "--unified=0", "--inter-hunk-context=0", "--no-ext-diff",
        "--no-textconv", "--no-color", "--no-relative", "--submodule=short", "--ignore-submodules=untracked", "--src-prefix=a/", "--dst-prefix=b/"]
GONE = "000000"
ESCAPES = {"a": 7, "b": 8, "t": 9, "n": 10, "v": 11, "f": 12, "r": 13, '"': 34, "\\": 92}


class Failed(Exception):
    pass


def git(*args, ok=(0,), cwd=None):
    r = subprocess.run(["git", *args], capture_output=True, cwd=cwd)
    if r.returncode not in ok:
        raise Failed(f"git {' '.join(a for a in args if a == 'diff' or a not in DIFF)}: {(r.stderr.decode('utf-8', 'replace').strip().splitlines() or ['no message'])[0][:300]}")
    return r.stdout.decode("utf-8", "replace")


def diff(*args):
    return git(*DIFF, *args)


def name(field):
    """A path from a `---`/`+++` line. Git quotes one with `"`, `\\` or a control character in it, and
    ends one with a space in it with a tab."""
    field = field.removesuffix("\t")
    if field.startswith('"'):
        field = re.sub(rb"\\([0-7]{3}|.)", lambda m: bytes([int(m[1], 8) if len(m[1]) == 3 else ESCAPES[m[1].decode()]]),
                       field[1:-1].encode()).decode("utf-8", "replace")
    return field[2:] if field[:2] in ("a/", "b/") else field


def lines(patch):
    """(sign, path, number in the new file, text) of every changed line."""
    header, old, new, n = True, None, None, 0
    for raw in patch.split("\n"):  # not splitlines(): a form feed or a lone \r inside a line is text
        if raw.startswith("diff --git "):
            header = True
        elif raw.startswith("@@ "):
            header, n = False, int(re.search(r"\+(\d+)", raw)[1])
        elif header:  # inside a hunk `+++ b/x` is an added line, not a file name
            if raw.startswith("--- "):
                old = name(raw[4:])
            elif raw.startswith("+++ "):
                new = name(raw[4:])
        elif raw.startswith("+"):
            yield "+", new, n, raw[1:]
            n += 1
        elif raw.startswith("-"):
            yield "-", old, n, raw[1:]


def added(patch):
    return list(dict.fromkeys(f"{path}:{n}" for sign, path, n, _ in lines(patch) if sign == "+"))


def entries(*args):
    """(old mode, new mode, new blob, status letter, old path, new path) of every changed file."""
    fields, out = diff("--raw", "-z", "--no-abbrev", *args).split("\0"), []
    while fields and fields[0]:
        old_mode, new_mode, _, blob, status = fields.pop(0).lstrip(":").split()
        old = fields.pop(0)
        out.append((old_mode, new_mode, blob, status[0], old, fields.pop(0) if status[0] in "RC" else old))
    return out


def binaries(*args, run=diff):
    """New paths git shows no lines for: `-` counts, also for text that .gitattributes marks as binary."""
    fields, out = run("--numstat", "-z", *args).split("\0"), set()
    while fields and fields[0]:
        count, _, path = fields.pop(0).split("\t", 2)
        if not path:  # a rename: the old and the new path follow
            fields.pop(0)
            path = fields.pop(0)
        if count == "-":
            out.add(path)
    return out


def unread(*args):
    """{path: why} of the changed files whose change is not in the added and removed lines."""
    binary, out = binaries(*args), {}
    for old_mode, new_mode, _, _, _, path in entries(*args):
        why = [{"160000": "submodule", "120000": "symlink"}.get(new_mode), "binary" if path in binary else None,
               f"mode {old_mode} -> {new_mode}" if old_mode not in (GONE, new_mode) else None]
        if new_mode != GONE and any(why):  # a file that is gone holds nothing to read
            out[path] = ", ".join(w for w in why if w)
    return out


def touched(*args):
    return {path for entry in entries(*args) for path in entry[4:]}


def untracked():
    """(patch, {path: why}, paths) of the files git does not track yet."""
    top = git("rev-parse", "--show-toplevel").rstrip("\n")
    patch, blind = "", {}
    paths = list(filter(None, git("ls-files", "--others", "--exclude-standard", "-z", cwd=top).split("\0")))
    for path in paths:
        if path.endswith("/"):
            blind[path] = "nested repository"
            continue
        one = lambda *flags: git(*DIFF, "--no-index", *flags, "--", "/dev/null", path, ok=(0, 1), cwd=top)  # 1: they differ
        patch += one()
        if os.path.islink(os.path.join(top, path)):
            blind[path] = "symlink"
        elif binaries(run=one):
            blind[path] = "binary"
    return patch, blind, paths


def write(out, file, rows):
    Path(out, file).write_text("".join(r.replace("\n", "\\n") + "\n" for r in rows), encoding="utf-8")


def report_unread(out, blind):
    write(out, "unread.txt", [f"{path}\t{why}" for path, why in sorted(blind.items())])
    print(f"unread: {len(blind)} file(s) with a change no line shows" + "".join(f"\n  {p}: {w}" for p, w in sorted(blind.items())))


def positions(a):
    found, blind, paths = added(diff(a.spec)), unread(a.own or a.spec), touched(a.own or a.spec)
    if a.own:
        own = set(added(diff(a.own)))
        found = [p for p in found if p in own]
    if a.untracked:
        patch, more, new = untracked()
        found, blind, paths = found + added(patch), {**blind, **more}, paths | set(new)
    write(a.out, "positions.txt", found)
    write(a.out, "touched.txt", sorted(paths))
    report_unread(a.out, blind)
    print(f"positions: {len(found)} added line(s)")


def since(a):
    delta = (a.baseline, a.head)
    old_base, new_base = (git("merge-base", rev, a.target).strip() for rev in delta)
    patch, own = diff(*delta), added(diff(a.spec))
    new = set(added(patch)) & set(own)
    # What the target branch did over the same span is not the author's. Lines are compared by file and text,
    # once per occurrence. The PR/MR's own renames are applied to the target's paths, so both sides name a
    # file the same way.
    renamed = {old: path for _, _, _, status, old, path in entries(old_base, a.baseline) if status == "R"}
    target = Counter((sign, renamed.get(path, path), text) for sign, path, _, text in lines(diff(old_base, new_base)))
    gone = Counter((sign, path, text) for sign, path, _, text in lines(patch) if sign == "-") - target
    removed = [f"{path}\t{text}" for _, path, text in sorted(gone.elements())]
    # Added since, absent from the PR/MR diff and not brought by the target: the author undid a change.
    back = Counter((sign, path, text) for sign, path, n, text in lines(patch) if sign == "+" and f"{path}:{n}" not in new) - target
    removed += [f"{path}\t(back as in the target branch) {text}" for _, path, text in sorted(back.elements())]
    # A merge of the target resolved against it changes no line of the branch, yet the PR/MR now undoes what
    # the target did: a line the PR/MR diff gained that neither its diff at the baseline nor the delta holds.
    moved_to = {old: path for _, _, _, status, old, path in entries(*delta) if status == "R"}
    was = Counter((sign, moved_to.get(path, path) if sign == "+" else path, text)
                  for sign, path, _, text in lines(diff(old_base, a.baseline)))
    now = Counter((sign, path, text) for sign, path, _, text in lines(diff(a.spec)))
    undone = now - was - Counter((sign, path, text) for sign, path, _, text in lines(patch))
    removed += [f"{path}\t(the target's change undone by a merge) {sign}{text}" for sign, path, text in sorted(undone.elements())]
    # What changes a file without changing a line in it, unless the target branch did the same.
    target_files = entries("--no-renames", old_base, new_base)
    theirs = {path: (mode, blob) for _, mode, blob, _, _, path in target_files}
    their_modes = {path for old_mode, mode, _, _, _, path in target_files if old_mode != mode}
    left_by_target = lambda path: theirs.get(path, ("",))[0] == GONE
    with_lines, binary = {path for _, path, _, _ in lines(patch)}, binaries(*delta)
    for _, mode, blob, status, old, path in entries(*delta):
        if status == "R" and not (left_by_target(old) and path in theirs):
            removed.append(f"{old}\t(renamed to {path})")
        elif status == "D" and old not in with_lines and not left_by_target(old):
            removed.append(f"{old}\t(file deleted)")
        elif status == "A" and path not in with_lines | binary and theirs.get(path) != (mode, blob):
            removed.append(f"{path}\t(empty file added)")
    blind, moved = unread(a.spec), unread(*delta)
    for _, mode, blob, _, _, path in entries(*delta):
        why, there = moved.get(path), theirs.get(path)
        # a mode is the target's doing only when the target changed the mode, not just the content
        by_target = (why and there and there[0] == mode and ("mode " not in why or path in their_modes)
                     and (why.startswith("mode ") or there[1] == blob))
        if why and path not in blind and not by_target:
            removed.append(f"{path}\t(back as in the target branch) {why}")
    write(a.out, "touched.txt", sorted(touched(a.spec) | touched(*delta)))
    write(a.out, "positions.new", [p for p in own if p in new])
    write(a.out, "removed.new", removed)
    write(a.out, "positions.txt", [p for p in own if p in new or not new])
    report_unread(a.out, blind)
    print(f"since the baseline: {len(new)} added, {len(removed)} removed")
    print("verdict: " + ("new" if new or removed else "unread-only" if blind.keys() & moved.keys() else "nothing-new"))


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    one, two = sub.add_parser("positions"), sub.add_parser("since")
    one.add_argument("--own")
    one.add_argument("--untracked", action="store_true")
    for flag in ("--baseline", "--head", "--target"):
        two.add_argument(flag, required=True)
    for cmd in (one, two):
        cmd.add_argument("--spec", required=True)
        cmd.add_argument("--out", required=True)
    a = p.parse_args()
    files = ("positions.txt", "positions.new", "removed.new", "unread.txt", "touched.txt")
    for file in files:  # a map left by an earlier run must not stand in for one that failed now
        Path(a.out, file).unlink(missing_ok=True)
    try:
        {"positions": positions, "since": since}[a.cmd](a)
    except Failed as e:
        print(f"{'POSITION MAP FAILED' if a.cmd == 'positions' else 'verdict: failed'}: {e}")
        sys.exit(2)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    main()
