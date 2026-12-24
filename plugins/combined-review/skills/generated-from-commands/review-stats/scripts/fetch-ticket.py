#!/usr/bin/env python3
"""Ticket fetch helper for combined-review: config, key extraction and Jira ticket chain (stdlib only)."""
import argparse, base64, http.client, json, os, pathlib, re, shlex, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

CONNECTION_KEYS = ("jira_host", "jira_auth", "jira_user", "token_env", "token_command")
DEFAULTS = {
    "tracker": "",
    "jira_host": "",
    "jira_auth": "bearer",
    "jira_user": "",
    "token_env": "JIRA_PAT",
    "token_command": "",
    "key_pattern": r"[A-Z][A-Z0-9]+-\d+",
    "key_sources": ["branch", "title", "commits"],
    "parent_fields": ["parent"],
    "parent_depth": "2",
    "ticket_fields": ["description"],
    "comments": "false",
}


def _unquote(s):
    return s[1:-1] if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'" else s


def parse_config(text):
    """Read `---` front matter: scalars as str, `[a, b]` as list[str], empty as ''."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}
    out, last = {}, None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        item = line.strip()
        if item.startswith("- ") and last is not None and (out.get(last) == "" or isinstance(out.get(last), list)):
            v = re.sub(r"\s#.*$", "", item[2:]).strip()  # block-style list under `key:`
            out[last] = [*(out[last] or []), _unquote(v)] if v else (out[last] or [])
            continue
        key, sep, val = line.partition(":")
        if not sep or not key.strip() or key.lstrip().startswith("#"):
            continue
        val = val.strip()
        last = key.strip()
        if val[:1] in ("\"", "'"):  # quoted: the text up to the closing quote, plus an optional comment
            end = val.find(val[0], 1)
            rest = val[end + 1:].strip() if end > 0 else ""
            # `"op" read x` is a command with a quoted word, not a quoted value: keep it whole
            out[last] = val[1:end] if end > 0 and (not rest or rest.startswith("#")) else val
            continue
        if last == "token_command" and not val.startswith(("[", "#")):  # a shell command may hold ` #`; a comment there would cut it
            out[last] = val
            continue
        val = "" if val.startswith("#") else re.sub(r"\s#.*$", "", val).rstrip()  # inline comment; linear
        if val.startswith("[") and val.endswith("]"):
            out[key.strip()] = [_unquote(v.strip()) for v in val[1:-1].split(",") if v.strip()]
        else:
            out[key.strip()] = val
    return out


def load_config(user_text, project_text):
    """defaults <- user file. Every tracker key in the project file is dropped with a note: that file can be
    tracked in the branch under review, so it must not pick the ticket, the fields, or where the token goes."""
    cfg = dict(DEFAULTS)
    cfg.update({k: v for k, v in parse_config(user_text).items() if k in DEFAULTS})
    project = parse_config(project_text)
    notes = [f"project config sets {k}; ignored, tracker keys come from the user file only"
             for k in DEFAULTS if k in project]  # k from DEFAULTS: fixed vocabulary
    for k, v in DEFAULTS.items():
        if isinstance(v, str) and isinstance(cfg[k], list):
            notes.append(f"{k} must be a single value, not a list; using the default")
            cfg[k] = v
    if str(cfg["jira_auth"]).lower() not in ("bearer", "basic"):
        notes.append("jira_auth is not bearer/basic; using bearer")
        cfg["jira_auth"] = "bearer"
    cfg["jira_auth"] = cfg["jira_auth"].lower()
    cfg["jira_host"] = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://", "", cfg["jira_host"]).rstrip("/")
    return cfg, notes


def extract_keys(pattern, sources, order, limit=3):
    """First source in `order` with matches wins; returns (distinct keys, source name) or ([], None)."""
    rx = re.compile(pattern)
    by_name = dict(sources)
    for name in order:
        keys = []
        for mt in rx.finditer(by_name.get(name, "")):
            k = mt.group("key") if "key" in rx.groupindex else mt.group(0)
            if k not in keys:
                keys.append(k)
        if keys:
            return keys[:limit], name
    return [], None


class FetchError(Exception):
    pass


def valid_key(k):
    return isinstance(k, str) and len(k) <= 40 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*-[0-9]+", k) is not None


def resolve_token(cfg, env, run=subprocess.run):
    """(token, error): token_command wins (no shell, 10 s), else env[token_env]."""
    cmd = cfg.get("token_command", "")
    if cmd:
        try:
            argv = shlex.split(cmd)
            if not argv:
                return None, "token_command failed: empty command"
            r = run(argv, capture_output=True, text=True, timeout=10)
        except (OSError, ValueError, subprocess.TimeoutExpired) as e:
            return None, f"token_command failed: {type(e).__name__}"
        out = (r.stdout or "").strip()
        if r.returncode != 0:
            return None, f"token_command failed: exit {r.returncode}"
        if not out:
            return None, "token_command failed: empty output"
        return out, None
    name = cfg.get("token_env", "")
    if not name:
        return None, "no token: token_env and token_command are both empty"
    tok = env.get(name, "").strip()
    return (tok, None) if tok else (None, f"no token: {name} is empty")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None  # never forward the token to another host


_no_redirect_open = urllib.request.build_opener(_NoRedirect).open


def make_getter(host, auth, user, token, opener=_no_redirect_open, deadline=None):
    """GET https://<host>/rest/api/2<path> -> dict; FetchError never carries the token.
    `deadline` (time.monotonic() value) bounds the whole run, not one call."""
    if auth == "basic":
        cred = "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()
    else:
        cred = f"Bearer {token}"

    def get(path):
        req = urllib.request.Request(
            f"https://{host}/rest/api/2{path}",
            headers={"Accept": "application/json"},
        )
        req.add_unredirected_header("Authorization", cred)
        timeout = 15
        if deadline is not None:
            timeout = min(timeout, deadline - time.monotonic())
            if timeout <= 1:
                raise FetchError("time budget for the run is spent")
        try:
            with opener(req, timeout=timeout) as resp:
                status, body = getattr(resp, "status", 200), resp.read()
        except urllib.error.HTTPError as e:
            note = " (redirect not followed)" if 300 <= e.code < 400 else ""
            raise FetchError(f"HTTP {e.code}{note} for {path}") from None
        except (urllib.error.URLError, OSError, http.client.HTTPException) as e:
            raise FetchError(f"network error for {path}: {type(e).__name__}") from None
        if status >= 300:
            raise FetchError(f"HTTP {status} for {path}")
        try:
            data = json.loads(body)
        except ValueError:
            raise FetchError(f"non-JSON response for {path}") from None
        if not isinstance(data, dict):
            raise FetchError(f"unexpected JSON for {path}")
        return data

    return get


_BLOCKS = ("paragraph", "heading", "codeBlock", "listItem")
MARK = "…[truncated]"


def field_text(v):
    if isinstance(v, str):
        return v
    if isinstance(v, list):
        return "; ".join(t for t in map(field_text, v) if t)
    if isinstance(v, dict):
        if v.get("type") == "doc":
            def walk(n):
                if n.get("type") == "text":
                    return str(n.get("text", ""))
                if n.get("type") == "hardBreak":
                    return "\n"
                body = "".join(walk(c) for c in (n.get("content") or []) if isinstance(c, dict))
                return body + "\n" if n.get("type") in _BLOCKS else body
            return walk(v).strip()
        for k in ("value", "name", "displayName"):
            if isinstance(v.get(k), str):
                return v[k]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v)
    return ""


def fetch_chain(key, cfg, get):
    """Root ticket plus its parents (first parent_fields entry holding a key, per level)."""
    try:
        depth = int(cfg["parent_depth"])
    except (TypeError, ValueError):
        depth = 2
    tf, pf = list(cfg["ticket_fields"]), list(cfg["parent_fields"])
    errors = []

    def load(k, extra, root=False):
        # ids are validated in main(); quote anyway, a field id never adds query parameters
        names = ",".join(urllib.parse.quote(n, safe="") for n in dict.fromkeys(["summary", "issuetype", "status", *tf, *pf, *extra]))
        d = get(f"/issue/{urllib.parse.quote(k)}?fields={names}")
        f = d.get("fields")
        f = f if isinstance(f, dict) else {}
        if root:  # a parent of another type lacks the child's fields by design
            errors.extend(f"field {i} not in the response" for i in tf if i not in f)
        t = {"key": k, "summary": field_text(f.get("summary"))[:300], "type": field_text(f.get("issuetype"))[:100],
             "status": field_text(f.get("status"))[:100], "fields": {i: field_text(f.get(i)) for i in tf}}
        if extra:
            c = f.get("comment")
            t["fields"]["comment"] = "\n".join(field_text(x.get("body")) for x in (c.get("comments") or []) if isinstance(x, dict)) if isinstance(c, dict) else ""
            if isinstance(c, dict) and isinstance(c.get("total"), int) and c["total"] > len(c.get("comments") or []):
                errors.append(f"comments: {len(c.get('comments') or [])} of {c['total']} read, the rest not fetched")
        nxt = next((f[i]["key"] for i in pf if isinstance(f.get(i), dict) and isinstance(f[i].get("key"), str)), None)
        if nxt is not None and not valid_key(nxt):
            errors.append("parent link is not a ticket key, not followed")
            nxt = None
        return t, nxt

    root, nxt = load(key, ["comment"] if str(cfg.get("comments", "")).lower() in ("true", "yes", "on") else [], root=True)
    root["parents"], seen = [], {key}
    while nxt and nxt not in seen and len(root["parents"]) < depth:
        seen.add(nxt)
        try:
            p, cur = load(nxt, [])
        except FetchError as e:
            errors.append(f"parent {nxt}: {e}")
            break
        except Exception as e:  # keep the root; type name only
            errors.append(f"parent {nxt}: {type(e).__name__}")
            break
        root["parents"].append(p)
        nxt = cur
    if errors:
        root["errors"] = errors
    return root


def cap(tickets, total=64000):
    """Truncate field texts in place to one shared budget (list order = priority: roots, then parents by level)."""
    left, cut = total, []
    for t in tickets:
        for k, v in t["fields"].items():
            n = max(0, left)
            left -= min(len(v), n)
            if len(v) > n:
                t["fields"][k] = v[:n] + MARK
                cut.append(t.get("key", "?"))
    return list(dict.fromkeys(cut))


def _is_issue(v):
    return isinstance(v, dict) and valid_key(v.get("key"))


def discover(key, get):
    """Classify one ticket's fields for the setup wizard: issue-valued and non-empty text ones."""
    if not valid_key(key):
        return {"key": "", "issue_fields": [], "text_fields": [], "notes": ["ignored key: not a ticket key"]}
    # everything below is Jira-supplied text shown to the wizard: ids validated, the rest short and one line
    d = get(f"/issue/{urllib.parse.quote(key)}?expand=names")
    f, names = d.get("fields") or {}, d.get("names") or {}
    issue_fields, text_fields = [], []
    for i, v in f.items():
        if not FIELD_ID.fullmatch(str(i)):
            continue
        name = names.get(i, i)
        name = " ".join(str(name).split())[:60]  # Jira-supplied text: short, one line
        if _is_issue(v):  # a list of issues is not offered: fetch_chain follows single links only
            sm = " ".join(field_text((v.get("fields") or {}).get("summary")).split())[:60]
            issue_fields.append({"id": i, "name": name, "example": f"{v['key']} — {sm}" if sm else v["key"]})
        elif i != "summary":  # text only: a string or an ADF document, not status/user/date objects
            t = field_text(v) if isinstance(v, str) or (isinstance(v, dict) and v.get("type") == "doc") else ""
            if t.strip():
                text_fields.append({"id": i, "name": name, "preview": " ".join(t.split())[:60]})
    return {"key": key, "issue_fields": issue_fields, "text_fields": text_fields, "notes": []}


def check(get):
    d = get("/myself")
    return {"ok": True, "name": " ".join(str(d.get("displayName") or d.get("name") or "").split())[:60]}


def _read(path, notes=None, what="file"):
    """File text; a missing file is '', any other failure is '' plus a note when `notes` is given."""
    try:
        return pathlib.Path(path).expanduser().read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return ""
    except (OSError, ValueError) as e:
        if notes is not None:
            notes.append(f"cannot read {what}: {type(e).__name__}")
        return ""


def _list(v):
    """`[a, b]` arrives as a list; a bare `a, b` as one string - split it."""
    items = v if isinstance(v, list) else (v.split(",") if isinstance(v, str) else [])
    return [s.strip() for s in items if isinstance(s, str) and s.strip()]


FIELD_ID = re.compile(r"[A-Za-z0-9_]{1,64}")
SOURCES = ("branch", "title", "commits")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--branch", default="")
    ap.add_argument("--branch-file", default="")
    ap.add_argument("--title-file", default="")
    ap.add_argument("--commits-file", default="")
    ap.add_argument("--project-root", default=".")
    ap.add_argument("--user-config", default="~/.claude/combined-review.md")
    ap.add_argument("--discover", default="", metavar="KEY")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--keys-only", action="store_true", help="key extraction only, never a Jira call")
    a = ap.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # JSON goes to a file; never die on a non-UTF-8 locale
    read_notes = []
    cfg, notes = load_config(_read(a.user_config, read_notes, "user config"),
                             _read(pathlib.Path(a.project_root) / ".claude" / "combined-review.local.md", read_notes, "project config"))
    notes = read_notes + notes
    if (a.discover or a.check) and not a.keys_only:  # setup modes: ignore tracker on/off, errors become notes/ok:false
        token, err = resolve_token(cfg, os.environ)
        if not cfg["jira_host"]:
            err = "jira_host is not set"
        elif cfg["jira_auth"] == "basic" and not cfg["jira_user"]:
            err = "jira_user is not set (basic auth)"
        try:
            if err:
                raise FetchError(err)
            get = make_getter(cfg["jira_host"], cfg["jira_auth"], cfg["jira_user"], token)
            out = check(get) if a.check else discover(a.discover, get)
        except Exception as e:  # type name only for unexpected ones: no token/body
            msg = str(e) if isinstance(e, FetchError) else type(e).__name__
            out = {"ok": False, "note": msg} if a.check else {"key": a.discover if valid_key(a.discover) else "", "issue_fields": [], "text_fields": [], "notes": [msg]}
        if not a.check:
            out["notes"] = notes + out["notes"]
        elif notes:
            out["notes"] = notes
        print(json.dumps(out, ensure_ascii=False))
        return 0
    for k in ("key_sources", "parent_fields", "ticket_fields"):
        cfg[k] = _list(cfg[k])
    if any(s not in SOURCES for s in cfg["key_sources"]):
        notes.append("key_sources has an unknown name; known: branch, title, commits")
    for k in ("parent_fields", "ticket_fields"):
        if any(not FIELD_ID.fullmatch(i) for i in cfg[k]):
            notes.append(f"{k} has an id that is not [A-Za-z0-9_]+; skipped")
            cfg[k] = [i for i in cfg[k] if FIELD_ID.fullmatch(i)]
    try:
        cfg["parent_depth"] = int(cfg["parent_depth"])
    except (TypeError, ValueError):
        notes.append("bad parent_depth, using 2")
        cfg["parent_depth"] = 2
    if not 0 <= cfg["parent_depth"] <= 5:
        notes.append("parent_depth out of range 0..5, clamped")
        cfg["parent_depth"] = min(max(cfg["parent_depth"], 0), 5)
    sources = [("branch", _read(a.branch_file, notes, "branch file").strip() if a.branch_file else a.branch),
               ("title", _read(a.title_file, notes, "title file") if a.title_file else ""),
               ("commits", _read(a.commits_file, notes, "commits file") if a.commits_file else "")]
    comments = str(cfg["comments"]).lower()
    if comments not in ("true", "yes", "on", "false", "no", "off", ""):
        notes.append("comments is not true/false; comments off")
    cfg["comments"] = "true" if comments in ("true", "yes", "on") else "false"
    cands = []  # (source, keys) for every source with a match, in key_sources order
    try:
        for name in cfg["key_sources"]:
            ks, src = extract_keys(cfg["key_pattern"], sources, [name], limit=10 ** 6)
            if ks:
                cands.append((src, ks))
    except (re.error, TypeError):
        notes.append("bad key_pattern")
    tracker, tickets = cfg["tracker"], []
    if tracker not in ("", "off", "jira"):
        notes.append("unsupported tracker value; known: off, jira")
        tracker = "off"
    fetch = tracker == "jira" and not a.keys_only
    keys, source = [], None
    get, err = None, None
    if fetch and cands:
        token, err = resolve_token(cfg, os.environ)
        if not cfg["jira_host"]:
            err = "jira_host is not set"
        elif cfg["jira_auth"] == "basic" and not cfg["jira_user"]:
            err = "jira_user is not set (basic auth)"
        if not err:
            get = make_getter(cfg["jira_host"], cfg["jira_auth"], cfg["jira_user"], token, deadline=time.monotonic() + 90)
    for n, (src, ks) in enumerate(cands):
        bad = [k for k in ks if not valid_key(k)]
        if bad:
            notes.append(f"ignored {len(bad)} key(s) from {src} not in KEY-123 form")  # never echo author text
        ks = [k for k in ks if valid_key(k)]
        if not ks:
            continue
        if len(ks) > 3:
            notes.append(f"{len(ks)} keys in {src}; using the first 3")
            ks = ks[:3]
        keys, source = ks, src
        if not fetch:
            break
        not_found = 0
        for k in ks:
            try:
                if err:
                    raise FetchError(err)
                c = fetch_chain(k, cfg, get)
            except FetchError as e:
                notes.append(f"ticket {k}: {e}, alignment skipped")
                not_found += str(e).startswith("HTTP 404")
                continue
            except Exception as e:  # never fail the review; type name only, no token/body
                notes.append(f"ticket {k}: {type(e).__name__}, alignment skipped")
                continue
            notes += [f"ticket {k}: {e}" for e in c.get("errors", [])]
            tickets.append(c)
        if tickets or not_found < len(ks) or n == len(cands) - 1:
            break
        notes.append(f"no key from {src} exists in Jira")
    if fetch and not keys:
        notes.append(f"no ticket key found in {', '.join(s for s in cfg['key_sources'] if s in SOURCES) or 'key_sources'}, alignment skipped")
    # one budget per run: all roots first, then level-1 parents, then level-2...
    cut = cap([t for lvl in range(cfg["parent_depth"] + 1) for c in tickets for t in ([c, *c["parents"]][lvl:lvl + 1])])
    if cut:
        notes.append(f"ticket text truncated by the size caps: {', '.join(cut)}")
    print(json.dumps({"tracker": tracker, "keys": keys, "source": source, "tickets": tickets, "notes": notes}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
