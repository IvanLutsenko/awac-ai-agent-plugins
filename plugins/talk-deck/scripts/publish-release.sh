#!/usr/bin/env bash
# Puts a deck that lives outside the site repo into <site>/res/<slug>: the full
# Craft check, then Craft's release (only the files the deck links to, cache
# busters on CSS and scripts) synced over the old copy. --hidden, or a site copy
# that already had it, keeps <meta name="robots" content="noindex, nofollow">;
# --public drops it, for a hidden deck that goes on the site with a card.
# A non-empty target is overwritten only when this deck released it before (the
# "deck" mark in its manifest.json); --replace takes over any other folder.
# Usage: publish-release.sh [deck] [--slug name] [--hidden | --public] [--replace]

source "$(dirname "$0")/lib.sh"

deck_arg="" slug="" hidden=0 public=0 replace=0 prev=""
for arg in "$@"; do
  if [[ "$prev" == --slug ]]; then slug="$arg"
  elif [[ "$arg" == --hidden ]]; then hidden=1
  elif [[ "$arg" == --public ]]; then public=1
  elif [[ "$arg" == --replace ]]; then replace=1
  elif [[ "$arg" != --slug ]]; then deck_arg="$arg"; fi
  prev="$arg"
done

(( hidden && public )) && { echo "talk-deck: --hidden and --public exclude each other" >&2; exit 1; }
td_require "$deck_arg" || exit 1
site="$(td_site_repo)"
[[ -n "$site" && -d "$site" ]] || { echo "talk-deck: site_repo is not set or missing" >&2; exit 1; }
slug="${slug:-$(basename "$deck")}"
[[ "$slug" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || { echo "talk-deck: bad slug '$slug'" >&2; exit 1; }
target="$site/res/$slug"
deck_real="$(cd "$deck" && pwd -P)" || exit 1
target_real="$(cd "$target" 2>/dev/null && pwd -P)"
# is_within <real path> <folder>: -ef sees through symlinks and letter case.
is_within() {
  local dir="$1"
  while [[ -n "$dir" ]]; do
    [[ "$dir" -ef "$2" ]] && return 0
    [[ "$dir" == / ]] && return 1
    dir="$(dirname "$dir")"
  done
  return 1
}
# rsync --delete would wipe the source when one of the two folders holds the other.
if is_within "$deck_real" "$target" || is_within "$target_real" "$deck_real"; then
  echo "talk-deck: the deck $deck and the site copy $target are one inside the other; publish it without publish-release.sh" >&2
  exit 1
fi
# The mark is the inode and the creation time of the deck folder: it survives a move or another letter
# case in the path, and the public manifest says nothing about where the deck lives. GNU stat, then BSD.
mark="$(stat -c '%i-%W' "$deck_real" 2>/dev/null || stat -f '%i-%B' "$deck_real")"
[[ -n "$mark" ]] || { echo "talk-deck: cannot read the inode of $deck_real" >&2; exit 1; }
if (( ! replace )) && [[ -n "$(ls -A "$target" 2>/dev/null)" ]] && ! grep -q "\"deck\": \"$mark\"" "$target/manifest.json" 2>/dev/null; then
  { echo "talk-deck: $target is not a copy this deck released, publishing would delete what is there:"
    ls -A "$target" | head -20
    echo "talk-deck: choose another --slug, or pass --replace if this folder is an old copy of the deck"; } >&2
  exit 1
fi

python3 "$craft/scripts/check_project.py" "$deck" --full || { echo "talk-deck: the deck fails the full check" >&2; exit 1; }
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
python3 "$craft/scripts/release.py" "$deck" --out "$work" --name "$slug" --check static >"$work/release.log" 2>&1 \
  || { cat "$work/release.log" >&2; echo "talk-deck: release.py failed" >&2; exit 1; }

if (( ! public )) && [[ -f "$target/index.html" ]] && grep -q 'name="robots" content="noindex' "$target/index.html"; then
  hidden=1
fi
# noindex goes into the release before the sync, so a hidden deck is never live without it.
# --public strips any robots meta the deck itself carries, so the card leads to an indexable page.
if (( hidden || public )); then
  python3 - "$work/$slug/index.html" "$hidden" <<'PY' || exit 1
import re, sys
path, hidden = sys.argv[1], sys.argv[2] == "1"
html = re.sub(r'\n?<meta name="robots"[^>]*>', "", open(path, encoding="utf-8").read())
if not hidden:
    open(path, "w", encoding="utf-8").write(html)
    sys.exit(0)
m = re.search(r'<meta name="viewport"[^>]*>', html) or re.search(r"<head[^>]*>", html)
if not m:
    sys.exit("talk-deck: no <head> in index.html")
html = html[:m.end()] + '\n<meta name="robots" content="noindex, nofollow">' + html[m.end():]
open(path, "w", encoding="utf-8").write(html)
PY
fi
python3 - "$work/$slug/manifest.json" "$mark" <<'PY' || exit 1
import json, sys
path, mark = sys.argv[1:]
with open(path, encoding="utf-8") as f:
    manifest = json.load(f)
manifest["deck"] = mark
with open(path, "w", encoding="utf-8") as f:
    f.write(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
PY
mkdir -p "$target"
# The site keeps its card cover next to the deck; the organizer README is for the archive only.
rsync -a --delete --exclude /cover.jpg --exclude /README.txt "$work/$slug/" "$target/" || exit 1

echo "deck=$target"
echo "path=res/$slug"
echo "hidden=$hidden"
