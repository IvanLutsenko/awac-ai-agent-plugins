#!/usr/bin/env bash
# Checks for talk-deck's lib.sh and the edit hook. Run: bash tests/test_lib.sh
set -u
root="$(cd "$(dirname "$0")/.." && pwd)"
tmp="$(mktemp -d)"; trap 'rm -rf "$tmp"' EXIT
fail=0
check() { if [[ "$2" == "$3" ]]; then echo "ok   $1"; else echo "FAIL $1: expected '$3', got '$2'"; fail=1; fi; }

export HOME="$tmp/home"; mkdir -p "$HOME/.claude"
cat > "$HOME/.claude/talk-deck.local.md" <<'CFG'
---
author: "Test Author"        # cover and closing byline
contact: https://example.com/a:b#c   # the one QR
site_repo: ~/site            # decks go to <site_repo>/res/<slug>
decks_dir:                   # optional
google_email: 'a # b'
nick: 'O'Brien # x' # a quote inside
---
body: ignored
CFG
mkdir -p "$HOME/site/res/talk/media" "$HOME/site/res/plain"
touch "$HOME/site/res/talk/index.html" "$HOME/site/res/talk/deck-theme.css" "$HOME/site/res/plain/index.html"
source "$root/scripts/lib.sh"
cd "$tmp"

check "quoted value" "$(td_author)" "Test Author"
check "colon and # inside a value, comment cut" "$(td_contact)" "https://example.com/a:b#c"
check "a comment is not a value" "$(td_get decks_dir)" ""
check "# inside quotes stays" "$(td_get google_email)" "a # b"
check "a quote inside quotes does not end the value" "$(td_get nick)" "O'Brien # x"
check "default language" "$(td_lang)" "ru"
check "decks dir from site repo" "$(td_decks_dir)" "$HOME/site/res"
check "deck of a nested file" "$(td_deck_of "$HOME/site/res/talk/media/x.png" 2>/dev/null || echo none)" "$HOME/site/res/talk"
td_deck_of "$HOME/site/res/plain/index.html" >/dev/null; check "folder without a theme is not a deck" "$?" "1"
check "deck by slug" "$(td_resolve_deck talk)" "$HOME/site/res/talk"
td_resolve_deck plain >/dev/null; check "slug that is not a deck fails" "$?" "1"
td_resolve_deck nope >/dev/null; check "unknown slug fails" "$?" "1"
td_resolve_deck >/dev/null; check "current folder outside a deck fails" "$?" "1"

# A stand-in Craft whose static check fails, so the hook's verdict is visible.
craft="$tmp/craft"; mkdir -p "$craft/scripts"; touch "$craft/scripts/scaffold.py"
printf 'import sys\nprint("Error: broken local asset")\nsys.exit(1)\n' > "$craft/scripts/check_project.py"
edit() { printf '{"tool_input":{"file_path":"%s"}}' "$1" | CRAFT_HOME="$2" bash "$root/scripts/check-on-edit.sh" 2>"$tmp/err"; }

edit "$HOME/site/res/talk/index.html" "$craft"
check "hook blocks a deck that fails the check" "$?" "2"
grep -q "broken local asset" "$tmp/err"; check "hook passes the check output on" "$?" "0"
edit "/etc/hosts" "$craft"
check "hook ignores files outside decks" "$?" "0"
mv "$craft/scripts/scaffold.py" "$tmp/away.py"
edit "$HOME/site/res/talk/index.html" "$tmp/none"
check "hook reports a missing Craft" "$?" "1"
grep -q "not checked" "$tmp/err"; check "missing Craft says the deck is unchecked" "$?" "0"
mv "$tmp/away.py" "$craft/scripts/scaffold.py"
printf 'not json' | bash "$root/scripts/check-on-edit.sh" 2>"$tmp/err"
check "hook reports unreadable input" "$?" "1"
grep -q "could not read" "$tmp/err"; check "unreadable input has a message" "$?" "0"

CRAFT_HOME="$craft" CHROMIUM=/bin/true td_require talk 2>/dev/null
check "td_require sets the deck" "$deck" "$HOME/site/res/talk"
check "td_require sets Craft" "$craft" "$tmp/craft"
CRAFT_HOME="$craft" CHROMIUM=/bin/true td_require nope 2>/dev/null; check "td_require fails off a deck" "$?" "1"
printf -- '---\ncraft_home: ~/missing\n---\n' > "$HOME/.claude/talk-deck.local.md"
td_craft_home >/dev/null 2>&1; check "a wrong craft_home is an error" "$?" "1"

# Remote URLs -> web base, and the blob link of a file in a repo.
check "gitlab ssh remote" "$(td_remote_web git@gitlab.example.kz:group/sub/repo.git)" "https://gitlab.example.kz/group/sub/repo"
check "ssh:// remote with a port" "$(td_remote_web ssh://git@gitlab.example.kz:2222/group/repo.git)" "https://gitlab.example.kz/group/repo"
check "https remote with a user" "$(td_remote_web https://user@github.com/owner/repo.git)" "https://github.com/owner/repo"
check "https remote without .git" "$(td_remote_web https://github.com/owner/repo/)" "https://github.com/owner/repo"
td_remote_web /local/path >/dev/null; check "a local path is not a web remote" "$?" "1"
repo="$tmp/repo"; mkdir -p "$repo/docs/deck"
git -C "$repo" init -q -b main && git -C "$repo" remote add origin git@gitlab.example.kz:group/repo.git
touch "$repo/docs/deck/talk.pdf"
check "gitlab blob link on the current branch" "$(td_blob_link "$repo/docs/deck/talk.pdf")" "https://gitlab.example.kz/group/repo/-/blob/main/docs/deck/talk.pdf"
git -C "$repo" remote set-url origin https://github.com/owner/repo.git
# A remote default branch other than the local one: origin/HEAD -> origin/trunk.
git -C "$repo" symbolic-ref refs/remotes/origin/HEAD refs/remotes/origin/trunk
check "github blob link on the remote default branch" "$(td_blob_link "$repo/docs/deck/talk.pdf")" "https://github.com/owner/repo/blob/trunk/docs/deck/talk.pdf"
td_blob_link "$HOME/.claude/talk-deck.local.md" >/dev/null; check "a file outside a repo has no link" "$?" "1"

# frames.sh: names from the deck map, one PNG per PDF page, with stand-ins for Craft and poppler.
# The stand-in map gives final frames with --final and every reveal step without it.
cat > "$craft/scripts/deck_map.py" <<'PY'
import json, sys
final = [{"page": 1, "key": "cover", "step": 0}, {"page": 2, "key": "Why Now", "step": 1}]
steps = [{"page": 1, "key": "cover", "step": 0}, {"page": 2, "key": "Why Now", "step": 0}, {"page": 3, "key": "Why Now", "step": 1}]
print(json.dumps(final if "--final" in sys.argv else steps))
PY
cat > "$craft/scripts/lib.py" <<'PY'
def chromium_args(width, height):
    code = "import sys; [open(a.split('=', 1)[1], 'w').write('pdf') for a in sys.argv if a.startswith(('--print-to-pdf=', '--screenshot='))]"
    return ["python3", "-c", code]
PY
mkdir -p "$tmp/bin"
printf '#!/bin/bash\nfor i in 01 02; do : > "${@: -1}-$i.png"; done\n' > "$tmp/bin/pdftoppm"; chmod +x "$tmp/bin/pdftoppm"
printf -- '---\nauthor: x\n---\n' > "$HOME/.claude/talk-deck.local.md"
out="$(PATH="$tmp/bin:$PATH" CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/frames.sh" "$HOME/site/res/talk" "$tmp/frames" 2>&1)"
check "frames.sh names files by page and key" "$(ls "$tmp/frames" | tr '\n' ' ')" "01-cover.png 02-why-now.png "
check "frames.sh reports the count" "$(grep '^count=' <<<"$out")" "count=2"
printf '#!/bin/bash\n: > "${@: -1}-1.png"\n' > "$tmp/bin/pdftoppm"
err="$(PATH="$tmp/bin:$PATH" CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/frames.sh" "$HOME/site/res/talk" "$tmp/frames2" 2>&1 >/dev/null)"
check "frames.sh fails when pages and map differ" "$(grep -o 'the PDF has 1 pages, the deck map 2' <<<"$err")" "the PDF has 1 pages, the deck map 2"

# --steps: one PNG per reveal step, named by page, key and step.
printf '#!/bin/bash\nfor i in 1 2 3; do : > "${@: -1}-$i.png"; done\n' > "$tmp/bin/pdftoppm"
out="$(PATH="$tmp/bin:$PATH" CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/frames.sh" "$HOME/site/res/talk" "$tmp/steps" --steps 2>&1)"
check "frames.sh --steps names files by page, key and step" "$(ls "$tmp/steps" | tr '\n' ' ')" "001-cover-0.png 002-why-now-0.png 003-why-now-1.png "
check "frames.sh --steps reports the count" "$(grep '^count=' <<<"$out")" "count=3"
printf '#!/bin/bash\nfor i in 1 2; do : > "${@: -1}-$i.png"; done\n' > "$tmp/bin/pdftoppm"
err="$(PATH="$tmp/bin:$PATH" CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/frames.sh" "$HOME/site/res/talk" "$tmp/steps2" --steps 2>&1 >/dev/null)"
check "frames.sh --steps fails when pages and map differ" "$(grep -o 'the PDF has 2 pages, the deck map 3' <<<"$err")" "the PDF has 2 pages, the deck map 3"

# rehearse.sh: one script tag after the last script, the length set once and replaced on request.
mkdir -p "$tmp/rh"; : > "$tmp/rh/deck-theme.css"
printf '<div class="deck" data-target="desktop">\n<script src="deck.js"></script>\n</body>\n' > "$tmp/rh/index.html"
out="$(bash "$root/scripts/rehearse.sh" "$tmp/rh" 2>&1)"
check "rehearse.sh default length" "$(grep '^minutes=' <<<"$out")" "minutes=20"
bash "$root/scripts/rehearse.sh" "$tmp/rh" 25 >/dev/null
check "rehearse.sh adds the script once" "$(grep -c 'src="rehearsal.js"' "$tmp/rh/index.html")" "1"
check "rehearse.sh replaces the length" "$(grep -o 'data-talk-minutes="[0-9]*"' "$tmp/rh/index.html")" 'data-talk-minutes="25"'
check "rehearse.sh copies the script" "$([[ -f "$tmp/rh/rehearsal.js" ]] && echo yes)" "yes"

# rehearsal-report.py: speech split by the slide log, a cached transcript, no whisper needed.
printf '%s' '{"date":"2026-11-06T08:00:00Z","total":20,"plan":60,"audio":"run.webm","slides":[{"slide":"a","title":"A","spent":8,"plan":10},{"slide":"b","title":"B","spent":12,"plan":5}],"log":[{"slide":"a","start":0,"end":8},{"slide":"b","start":8,"end":20}]}' > "$tmp/rh/run.json"
: > "$tmp/rh/run.webm"
printf '%s' '{"segments":[{"start":0,"end":2,"text":"","words":[{"start":0,"end":0.5,"word":" Ну"},{"start":0.6,"end":1,"word":" привет"}]},{"start":9,"end":15,"text":"","words":[{"start":9,"end":9.5,"word":" как"},{"start":9.6,"end":10,"word":" бы"},{"start":14,"end":14.5,"word":" да"}]}]}' > "$tmp/rh/run.whisper.json"
python3 "$root/scripts/rehearsal-report.py" "$tmp/rh/run.json" >/dev/null
check "report puts speech on its slide" "$(grep -c '^> Ну привет$' "$tmp/rh/run.md")" "1"
check "report counts fillers" "$(grep -c '«как бы» ×1' "$tmp/rh/run.md")" "2"
check "report flags an overrun" "$(grep -c 'перебор' "$tmp/rh/run.md")" "1"
check "report finds a pause" "$(grep -c 'Паузы: 0:10 (4 с)' "$tmp/rh/run.md")" "1"
check "report finds silence before a slide change" "$(grep -c 'Паузы: 0:01 (7 с)' "$tmp/rh/run.md")" "1"

# publish-release.sh: a deck outside the site lands in res/<slug>, hidden stays hidden on re-publish.
printf -- '---\nsite_repo: ~/site\n---\n' > "$HOME/.claude/talk-deck.local.md"
printf 'import sys\n' > "$craft/scripts/check_project.py"
cat > "$craft/scripts/release.py" <<'PY'
import sys, pathlib
a = sys.argv
out = pathlib.Path(a[a.index("--out") + 1]) / a[a.index("--name") + 1]
out.mkdir(parents=True)
(out / "index.html").write_text('<head>\n<meta name="viewport" content="width=device-width">\n</head>\n')
(out / "README.txt").write_text("for the organizer")
(out / "manifest.json").write_text('{"name": "talk"}')
PY
publish() { CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/publish-release.sh" "$@"; }
# A copy released before the mark existed: refused once, taken over with --replace, ours from then on.
mkdir -p "$HOME/site/res/talk-x"; : > "$HOME/site/res/talk-x/stale.css"; : > "$HOME/site/res/talk-x/cover.jpg"
err="$(publish "$tmp/rh" --slug talk-x --hidden 2>&1 >/dev/null)"
check "a folder without this deck's mark is refused" "$? $(ls "$HOME/site/res/talk-x" | tr '\n' ' ')" "1 cover.jpg stale.css "
check "the refusal lists what is there" "$(grep -c 'stale.css' <<<"$err") $(grep -c -- '--replace' <<<"$err")" "1 1"
publish "$tmp/rh" --slug talk-x --hidden --replace >/dev/null
check "publish-release adds noindex when hidden" "$(grep -c 'noindex' "$HOME/site/res/talk-x/index.html")" "1"
check "publish-release drops stale files, keeps the cover, skips the README" "$(ls "$HOME/site/res/talk-x" | tr '\n' ' ')" "cover.jpg index.html manifest.json "
check "the public manifest does not give away the deck's path" "$(grep -c '"deck"' "$HOME/site/res/talk-x/manifest.json") $(grep -c "$tmp" "$HOME/site/res/talk-x/manifest.json")" "1 0"
out="$(CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/publish-release.sh" "$tmp/rh" --slug talk-x 2>&1)"
check "a hidden deck stays hidden on re-publish" "$(grep -c 'noindex' "$HOME/site/res/talk-x/index.html") $(grep '^hidden=' <<<"$out")" "1 hidden=1"
out="$(CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/publish-release.sh" "$tmp/rh" --slug talk-x --public 2>&1)"
check "--public makes a hidden deck indexable" "$(grep -c 'noindex' "$HOME/site/res/talk-x/index.html") $(grep '^hidden=' <<<"$out")" "0 hidden=0"
CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/publish-release.sh" "$tmp/rh" --slug talk-x --hidden --public >/dev/null 2>&1
check "--hidden with --public is refused" "$?" "1"
cat > "$craft/scripts/release.py" <<'PY'
import sys, pathlib
a = sys.argv
out = pathlib.Path(a[a.index("--out") + 1]) / a[a.index("--name") + 1]
(out / "media").mkdir(parents=True)
(out / "index.html").write_text('<head>\n<meta name="robots" content="index, follow">\n</head>\n')
(out / "media" / "cover.jpg").write_text("a picture of the deck")
(out / "manifest.json").write_text('{"name": "talk"}')
PY
CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/publish-release.sh" "$tmp/rh" --slug talk-y --hidden >/dev/null
check "hidden replaces an indexing robots meta" "$(grep -c 'content="noindex, nofollow"' "$HOME/site/res/talk-y/index.html") $(grep -c 'index, follow' "$HOME/site/res/talk-y/index.html")" "1 0"
check "a nested cover.jpg is published" "$([[ -f "$HOME/site/res/talk-y/media/cover.jpg" ]] && echo yes)" "yes"
sed -i.bak 's/index, follow/noindex, nofollow/' "$craft/scripts/release.py"
CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/publish-release.sh" "$tmp/rh" --slug talk-y --public >/dev/null
check "--public strips a noindex the deck itself carries" "$(grep -c 'robots' "$HOME/site/res/talk-y/index.html")" "0"
CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/publish-release.sh" "$tmp/rh" --slug ../escape >/dev/null 2>&1
check "a slug with a path is refused" "$?" "1"

# publish-release.sh never wipes what is not a copy of this deck.
mkdir -p "$HOME/site/res/images"; echo logo > "$HOME/site/res/images/logo.png"
publish "$tmp/rh" --slug images >/dev/null 2>&1
check "a foreign site folder survives" "$? $(cat "$HOME/site/res/images/logo.png")" "1 logo"
mkdir -p "$tmp/other/rh"; cp "$tmp/rh/index.html" "$tmp/rh/deck-theme.css" "$tmp/other/rh/"
publish "$tmp/rh" >/dev/null; cp -R "$HOME/site/res/rh" "$tmp/before"; publish "$tmp/other/rh" >/dev/null 2>&1
check "another deck with the same folder name is refused" "$?" "1"
check "the refused deck changed nothing" "$(diff -r "$tmp/before" "$HOME/site/res/rh" 2>&1)" ""
publish "$tmp/rh" >/dev/null 2>&1
check "the first deck still publishes over its own copy" "$?" "0"
# Another volume may give a deck the same inode number: a mark with another creation time is not ours.
m="$HOME/site/res/rh/manifest.json"; cp "$m" "$tmp/m"
sed 's/\("deck": "[0-9]*\)-[^"]*"/\1-1"/' "$tmp/m" > "$m"; publish "$tmp/rh" >/dev/null 2>&1
check "the same inode number alone is not enough" "$?" "1"
cp "$tmp/m" "$m"
mv "$tmp/rh" "$tmp/moved"; publish "$tmp/moved" --slug rh >/dev/null 2>&1
check "a moved deck keeps its copy" "$?" "0"
mv "$tmp/moved" "$tmp/rh"
if [[ -d "$tmp/RH" ]]; then
  publish "$tmp/RH" --slug rh >/dev/null 2>&1; check "the deck's path in another case is the same deck" "$?" "0"
fi
for flag in "" --replace; do
  mkdir -p "$tmp/rh/media"; echo raw > "$tmp/rh/media/orig.psd"; ln -sfn "$tmp/rh/media" "$HOME/site/res/linked"
  publish "$tmp/rh" --slug linked $flag >/dev/null 2>&1
  check "a target inside the deck is refused ${flag:-without flags}" "$? $(cat "$tmp/rh/media/orig.psd" 2>/dev/null)" "1 raw"
  rm -r "$tmp/rh/media"
  mkdir -p "$HOME/site/res/nest/a/b"; cp "$tmp/rh/index.html" "$tmp/rh/deck-theme.css" "$HOME/site/res/nest/a/b/"
  publish "$HOME/site/res/nest/a/b" --slug nest $flag >/dev/null 2>&1
  check "a deck inside the target is refused ${flag:-without flags}" "$? $([[ -f "$HOME/site/res/nest/a/b/deck-theme.css" ]] && echo kept)" "1 kept"
  publish "$HOME/site/res/talk" $flag >/dev/null 2>&1
  check "the site copy itself is refused ${flag:-without flags}" "$? $([[ -f "$HOME/site/res/talk/deck-theme.css" ]] && echo kept)" "1 kept"
  if [[ -d "$HOME/site/res/PLAIN" ]]; then  # a case-insensitive disk, the macOS default
    cp "$tmp/rh/index.html" "$tmp/rh/deck-theme.css" "$HOME/site/res/plain/"
    publish "$HOME/site/res/plain" --slug PLAIN $flag >/dev/null 2>&1
    check "the site copy under another case is refused ${flag:-without flags}" "$? $([[ -f "$HOME/site/res/plain/deck-theme.css" ]] && echo kept)" "1 kept"
  fi
done

# publish-prep.sh: the cover is made aside, so the deck's own cover.png stays.
cat > "$tmp/bin/sips" <<'SH'
#!/bin/bash
if [[ "$1" == -g ]]; then printf '  pixelWidth: 1600\n  pixelHeight: 900\n'; else cp "$7" "$9"; fi  # -s format jpeg -s formatOptions 82 IN --out OUT
SH
chmod +x "$tmp/bin/sips"
echo "the deck's own picture" > "$HOME/site/res/talk/cover.png"
out="$(PATH="$tmp/bin:$PATH" CRAFT_HOME="$craft" CHROMIUM=/bin/true bash "$root/scripts/publish-prep.sh" talk 2>&1)"
check "publish-prep makes the card cover from the screenshot" "$(grep '^cover=' <<<"$out") $(cat "$HOME/site/res/talk/cover.jpg")" "cover=res/talk/cover.jpg pdf"
check "publish-prep keeps the deck's cover.png" "$(cat "$HOME/site/res/talk/cover.png" 2>/dev/null)" "the deck's own picture"

# slides-frames.sh: no flags must survive bash 3.2 under set -u; flags pass through to node.
printf '#!/bin/bash\necho "node $*"\n' > "$tmp/bin/node"; chmod +x "$tmp/bin/node"
out="$(PATH="$tmp/bin:$PATH" CRAFT_HOME="$craft" CHROMIUM=/bin/true /bin/bash "$root/scripts/slides-frames.sh" "$tmp/rh" "$tmp/sf" 2>&1)"
check "slides-frames.sh runs with no flags" "$(grep -c "slides-frames.mjs $tmp/rh $tmp/sf\$" <<<"$out")" "1"
out="$(PATH="$tmp/bin:$PATH" CRAFT_HOME="$craft" CHROMIUM=/bin/true /bin/bash "$root/scripts/slides-frames.sh" "$tmp/rh" "$tmp/sf" --only a,b 2>&1)"
check "slides-frames.sh passes --only through" "$(grep -c -- "--only a,b\$" <<<"$out")" "1"

exit $fail
