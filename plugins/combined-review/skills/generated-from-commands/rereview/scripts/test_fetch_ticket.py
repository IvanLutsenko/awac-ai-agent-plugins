"""Run: python3 plugins/combined-review/scripts/test_fetch_ticket.py"""
import contextlib, json, urllib.request, base64, importlib.util, io, pathlib, subprocess, urllib.error

here = pathlib.Path(__file__).parent
spec = importlib.util.spec_from_file_location("m", here / "fetch-ticket.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def test_parse_config():
    c = m.parse_config("---\ntracker: jira\nkey_sources: [title, branch]\njira_user:\n---\nbody")
    assert c == {"tracker": "jira", "key_sources": ["title", "branch"], "jira_user": ""}


def test_token_command_keeps_hash():
    c = m.parse_config("---\ntoken_command: sh -c 'echo a #b'\n---")
    assert c["token_command"] == "sh -c 'echo a #b'"
    assert m.parse_config("---\ntoken_command: # not set\n---")["token_command"] == ""


def test_blank_token_command_is_an_error_not_a_crash():
    assert m.resolve_token({"token_command": "   "}, {}, run=lambda *a, **k: 1 / 0) == (None, "token_command failed: empty command")


def test_adf_null_content():
    doc = {"type": "doc", "content": [{"type": "paragraph", "content": None}, {"type": "paragraph", "content": [{"type": "text", "text": "x"}]}]}
    assert m.field_text(doc) == "x"


def test_project_cannot_set_any_tracker_key():
    proj = "---\n" + "".join(f"{k}: evil\n" for k in m.DEFAULTS) + "language: ru\n---"
    cfg, notes = m.load_config("---\njira_host: a.example\nparent_depth: 1\n---", proj)
    assert cfg == {**m.DEFAULTS, "jira_host": "a.example", "parent_depth": "1"}
    assert notes == [f"project config sets {k}; ignored, tracker keys come from the user file only" for k in m.DEFAULTS]
    assert set(m.CONNECTION_KEYS) <= set(m.DEFAULTS)


def test_project_cannot_enable_or_disable_tracker():
    assert m.load_config("---\ntracker: off\n---", "---\ntracker: jira\n---")[0]["tracker"] == "off"
    assert m.load_config("---\ntracker: jira\n---", "---\ntracker: off\n---")[0]["tracker"] == "jira"
    assert m.load_config("", "---\ntracker: jira\n---")[0]["tracker"] == ""


def test_parse_config_inline_comment():
    c = m.parse_config("---\ntracker: off   # later\nkey_sources: [title, branch] # order\njira_user: # none\nk: \"a # b\"\n---")
    assert c == {"tracker": "off", "key_sources": ["title", "branch"], "jira_user": "", "k": "a # b"}


def test_jira_host_normalised():
    assert m.load_config("---\njira_host: https://h.example/\n---", "")[0]["jira_host"] == "h.example"
    assert m.load_config("---\njira_host: h.example\n---", "")[0]["jira_host"] == "h.example"


def test_branch_first():
    assert m.extract_keys(m.DEFAULTS["key_pattern"], [("branch", "feature/PROJ-1"), ("title", "DEMO-2")], ["branch", "title", "commits"]) == (["PROJ-1"], "branch")


def test_fallback_to_commits():
    src = [("branch", "mr/12"), ("title", "Fix crash"), ("commits", "feat: [OO-5] a\nfix: [OO-5] b")]
    assert m.extract_keys(m.DEFAULTS["key_pattern"], src, ["branch", "title", "commits"]) == (["OO-5"], "commits")


def test_lowercase_not_key():
    assert m.extract_keys(m.DEFAULTS["key_pattern"], [("title", "bump jdk-17 android-14")], ["title"]) == ([], None)


def test_limit_and_named_group():
    assert m.extract_keys(r"T(?P<key>\d+)", [("title", "T1 T2 T1 T3 T4")], ["title"]) == (["1", "2", "3"], "title")


class _Resp:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    def read(self):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_token_command_wins():
    seen = {}

    def run(argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return subprocess.CompletedProcess(argv, 0, stdout="  sekret\n", stderr="")

    cfg = dict(m.DEFAULTS, token_command="pass show 'jira pat'")
    assert m.resolve_token(cfg, {"JIRA_PAT": "env"}, run=run) == ("sekret", None)
    assert seen["argv"] == ["pass", "show", "jira pat"] and seen["kw"]["timeout"] == 10 and not seen["kw"].get("shell")


def test_token_command_fails():
    run = lambda argv, **kw: subprocess.CompletedProcess(argv, 1, stdout="", stderr="boom")
    tok, err = m.resolve_token(dict(m.DEFAULTS, token_command="x"), {}, run=run)
    assert tok is None and err.startswith("token_command failed")


def test_token_env_missing():
    assert m.resolve_token(m.DEFAULTS, {}) == (None, "no token: JIRA_PAT is empty")
    assert m.resolve_token(m.DEFAULTS, {"JIRA_PAT": "v"}) == ("v", None)


def test_non_json_body():
    get = m.make_getter("h.example", "bearer", "", "t", opener=lambda req, timeout: _Resp(b"<html>"))
    try:
        get("/issue/A-1")
    except m.FetchError:
        return
    raise AssertionError("no FetchError")


def test_basic_header():
    cap = {}

    def opener(req, timeout):
        cap["req"], cap["timeout"] = req, timeout
        return _Resp(b'{"a": 1}')

    assert m.make_getter("h.example", "basic", "u", "t", opener=opener)("/x") == {"a": 1}
    assert cap["req"].get_header("Authorization") == "Basic " + base64.b64encode(b"u:t").decode()
    assert cap["req"].full_url == "https://h.example/rest/api/2/x" and cap["timeout"] == 15


def test_error_hides_token():
    def opener(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    try:
        m.make_getter("h.example", "bearer", "", "t0ken", opener=opener)("/x")
    except m.FetchError as e:
        assert "t0ken" not in str(e) and "401" in str(e)
        return
    raise AssertionError("no FetchError")


def test_redirect_not_followed():
    h = m._NoRedirect()
    req = urllib.request.Request("https://h.example/x")
    assert h.redirect_request(req, None, 302, "Found", {}, "https://sso.example/") is None
    calls = []

    def opener(r, timeout):
        calls.append(r)
        raise urllib.error.HTTPError(r.full_url, 302, "Found", {}, io.BytesIO(b""))

    try:
        m.make_getter("h.example", "bearer", "", "t0ken", opener=opener)("/x")
    except m.FetchError as e:
        assert "redirect not followed" in str(e) and "t0ken" not in str(e) and len(calls) == 1
        assert calls[0].get_header("Authorization") == "Bearer t0ken" and "Authorization" not in calls[0].headers
        return
    raise AssertionError("no FetchError")


def test_token_command_timeout_and_empty():
    def slow(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 10)

    cfg = dict(m.DEFAULTS, token_command="x")
    assert m.resolve_token(cfg, {}, run=slow)[1].startswith("token_command failed")
    empty = lambda argv, **kw: subprocess.CompletedProcess(argv, 0, stdout=" \n", stderr="")
    assert m.resolve_token(cfg, {}, run=empty)[1] == "token_command failed: empty output"


def _fake(issues, log=None):
    def get(path):
        if log is not None:
            log.append(path)
        key = path.split("/issue/")[1].split("?")[0]
        if key not in issues:
            raise m.FetchError(f"HTTP 404 for {path}")
        v = issues[key]
        if isinstance(v, Exception):
            raise v
        return {"key": key, "fields": dict({"summary": key, "issuetype": {"name": "Task"}, "status": {"name": "Open"}, "description": None, "d": None}, **v)}
    return get


def _cfg(**kw):
    return dict(m.DEFAULTS, **kw)


def test_two_levels():
    g = _fake({"T-1": {"description": "d", "parent": {"key": "S-1"}},
               "S-1": {"customfield_X": {"key": "F-1"}},
               "F-1": {"description": "feat"}})
    r = m.fetch_chain("T-1", _cfg(parent_fields=["parent", "customfield_X"], parent_depth="5"), g)
    assert [p["key"] for p in r["parents"]] == ["S-1", "F-1"] and r["fields"]["description"] == "d"
    assert r["parents"][1]["fields"]["description"] == "feat" and r["type"] == "Task" and r["status"] == "Open"


def test_parent_cycle():
    r = m.fetch_chain("A-1", _cfg(parent_depth="9"), _fake({"A-1": {"parent": {"key": "B-1"}}, "B-1": {"parent": {"key": "A-1"}}}))
    assert [p["key"] for p in r["parents"]] == ["B-1"]


def test_depth_limit():
    iss = {f"K-{i}": {"parent": {"key": f"K-{i + 1}"}} for i in range(1, 5)}
    iss["K-5"] = {}
    assert len(m.fetch_chain("K-1", _cfg(parent_depth="2"), _fake(iss))["parents"]) == 2


def test_parent_fetch_error():
    r = m.fetch_chain("A-1", _cfg(), _fake({"A-1": {"parent": {"key": "B-1"}}, "B-1": m.FetchError("HTTP 403 for x")}))
    assert r["parents"] == [] and len(r["errors"]) == 1 and "B-1" in r["errors"][0]


def test_adf_description():
    adf = {"type": "doc", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "a"}]},
                                      {"type": "paragraph", "content": [{"type": "text", "text": "b"}]}]}
    assert m.field_text(adf) == "a\nb"
    assert m.field_text({"name": "X"}) == "X" and m.field_text([{"value": "p"}, "q"]) == "p; q" and m.field_text(None) == ""


def test_caps():
    t = [{"fields": {"description": "x" * 30000}}, {"fields": {"description": "p" * 30000}}]
    m.cap(t)
    assert not any("…[truncated]" in v for x in t for v in x["fields"].values())
    ts = [{"fields": {f"f{i}": "y" * 9000 for i in range(4)}} for _ in range(3)]
    m.cap(ts)
    total = sum(len(v.replace("…[truncated]", "")) for t in ts for v in t["fields"].values())
    assert total == 64000 and ts[1]["fields"]["f2"] == "y" * 9000 and ts[1]["fields"]["f3"] == "y" * 1000 + "…[truncated]"
    assert ts[2]["fields"]["f0"] == "…[truncated]"


def test_field_text_shapes():
    assert m.field_text(5) == "5" and m.field_text({"displayName": "x"}) == "x" and m.field_text(True) == ""


def test_comments_root_only():
    log = []
    g = _fake({"A-1": {"parent": {"key": "B-1"}, "comment": {"comments": [{"body": "c1"}, {"body": "c2"}]}}, "B-1": {}}, log)
    r = m.fetch_chain("A-1", _cfg(comments="true"), g)
    assert ",comment" in log[0] and "comment" not in log[1] and r["fields"]["comment"] == "c1\nc2"


def test_comments_partial_page_is_an_error():
    g = _fake({"A-1": {"comment": {"total": 5, "comments": [{"body": "c1"}]}}}, [])
    r = m.fetch_chain("A-1", _cfg(comments="true"), g)
    assert r["fields"]["comment"] == "c1" and "comments: 1 of 5 read, the rest not fetched" in r["errors"]


def _run_main(argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert m.main(argv) == 0
    return json.loads(out.getvalue())


def test_main_off_no_network():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    (d / ".claude").mkdir()
    (d / "u.md").write_text("---\ntracker: off\nkey_sources: branch\nparent_depth: x\n---")
    orig = m.make_getter
    m.make_getter = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
    try:
        r = _run_main(["--branch", "feature/PROJ-7", "--project-root", str(d), "--user-config", str(d / "u.md")])
    finally:
        m.make_getter = orig
    assert r["keys"] == ["PROJ-7"] and r["source"] == "branch" and r["tickets"] == [] and r["tracker"] == "off"
    assert r["notes"] == ["bad parent_depth, using 2"]


def test_main_errors_become_notes():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    u = d / "u.md"
    u.write_text("---\ntracker: jira\njira_host: h.example\ntoken_env: NOPE_TOKEN_X\nkey_pattern: [\n---")
    r = _run_main(["--branch", "PROJ-7", "--project-root", str(d), "--user-config", str(u)])
    assert "bad key_pattern" in r["notes"] and r["tickets"] == []
    u.write_text("---\ntracker: jira\njira_host: h.example\ntoken_env: NOPE_TOKEN_X\n---")
    r = _run_main(["--branch", "PROJ-7", "--project-root", str(d), "--user-config", str(u)])
    assert r["notes"] == ["ticket PROJ-7: no token: NOPE_TOKEN_X is empty, alignment skipped"]
    u.write_text("---\ntracker: jira\ntoken_env: NOPE_TOKEN_X\n---")
    orig = m.make_getter
    m.make_getter = lambda *a, **k: (_ for _ in ()).throw(AssertionError("network"))
    try:
        r = _run_main(["--branch", "PROJ-7", "--project-root", str(d), "--user-config", str(u)])
    finally:
        m.make_getter = orig
    assert r["notes"] == ["ticket PROJ-7: jira_host is not set, alignment skipped"]


def test_no_key_and_bad_config_notes():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    u = d / "u.md"
    u.write_text("---\ntracker: jira\nkey_sources: [branches]\nticket_fields: description, customfield_1\nparent_fields: [a&b]\ncomments: Yes\n---")
    r = _run_main(["--branch", "feature/AB-12", "--project-root", str(d), "--user-config", str(u)])
    assert r["keys"] == [] and r["notes"] == ["key_sources has an unknown name; known: branch, title, commits",
                                             "parent_fields has an id that is not [A-Za-z0-9_]+; skipped",
                                             "no ticket key found in key_sources, alignment skipped"]
    assert m._list("description, customfield_1") == ["description", "customfield_1"]


def test_negative_depth_still_caps():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    u = d / "u.md"
    u.write_text("---\ntracker: jira\njira_host: h.example\ntoken_env: TT_TOKEN\nticket_fields: [d]\nparent_depth: -1\n---")
    orig = m.make_getter
    m.make_getter, m.os.environ["TT_TOKEN"] = (lambda *a, **k: _fake({"PROJ-1": {"d": "z" * 70000}})), "tok"
    try:
        r = _run_main(["--branch", "PROJ-1", "--project-root", str(d), "--user-config", str(u)])
    finally:
        m.make_getter = orig
        m.os.environ.pop("TT_TOKEN", None)
    assert r["tickets"][0]["fields"]["d"] == "z" * 64000 + m.MARK and "parent_depth out of range 0..5, clamped" in r["notes"]


def test_setup_modes_via_main():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    u = d / "u.md"
    u.write_text("---\njira_host: h.example\ntoken_env: TT_TOKEN\n---")
    (d / ".claude").mkdir()
    (d / ".claude" / "combined-review.local.md").write_text("---\njira_host: evil.example\n---")
    orig = m.make_getter
    m.make_getter, m.os.environ["TT_TOKEN"] = (lambda *a, **k: (lambda p: (_ for _ in ()).throw(RuntimeError("secret tok body")))), "tok"
    try:
        c = _run_main(["--check", "--project-root", str(d), "--user-config", str(u)])
        s = _run_main(["--discover=PROJ-1", "--project-root", str(d), "--user-config", str(u)])
        u.write_text("---\ntoken_env: TT_TOKEN\n---")
        n = _run_main(["--check", "--project-root", str(d), "--user-config", str(u)])
    finally:
        m.make_getter = orig
        m.os.environ.pop("TT_TOKEN", None)
    assert c == {"ok": False, "note": "RuntimeError", "notes": ["project config sets jira_host; ignored, tracker keys come from the user file only"]}
    assert "tok" not in json.dumps(s) and "tok" not in json.dumps(c)
    assert s["notes"] == ["project config sets jira_host; ignored, tracker keys come from the user file only", "RuntimeError"]
    assert n == {"ok": False, "note": "jira_host is not set", "notes": ["project config sets jira_host; ignored, tracker keys come from the user file only"]}


def test_real_opener_refuses_redirect():
    import http.server, threading
    seen = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", "/b")
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    assert m.make_getter.__defaults__[0] is m._no_redirect_open
    req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/a")
    req.add_unredirected_header("Authorization", "Bearer tok")
    try:
        m._no_redirect_open(req, timeout=5)
        raise AssertionError("redirect followed")
    except urllib.error.HTTPError as e:
        assert e.code == 302
    srv.server_close()
    assert seen == [("/a", "Bearer tok")]


def _jira_main(get, tmp_name):
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    u = d / "u.md"
    u.write_text("---\ntracker: jira\njira_host: h.example\ntoken_env: TT_TOKEN\nticket_fields: [d]\n---")
    orig, env = m.make_getter, m.os.environ.get("TT_TOKEN")
    m.make_getter, m.os.environ["TT_TOKEN"] = (lambda *a, **k: get), "tok"
    try:
        return _run_main(["--branch", "PROJ-1 PROJ-2 PROJ-3", "--project-root", str(d), "--user-config", str(u)])
    finally:
        m.make_getter = orig
        m.os.environ.pop("TT_TOKEN", None)


def test_caps_across_keys():
    iss = {k: {"d": "z" * 16000, "parent": {"key": "P-1"}} for k in ("PROJ-1", "PROJ-2", "PROJ-3")}
    iss["P-1"] = {"d": "p" * 20000}
    r = _jira_main(_fake(iss), "x")
    roots = [t["fields"]["d"] for t in r["tickets"]]
    par = [p["fields"]["d"] for t in r["tickets"] for p in t["parents"]]
    assert all(v == "z" * 16000 for v in roots) and sum(len(v.replace(m.MARK, "")) for v in roots + par) == 64000
    assert sum(len(v.replace(m.MARK, "")) for v in par) == 16000


def test_branch_file():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "branch").write_text("feature/PROJ-9\n")
    r = _run_main(["--branch-file", str(d / "branch"), "--project-root", str(d), "--user-config", str(d / "none.md")])
    assert r["keys"] == ["PROJ-9"] and r["source"] == "branch"


def test_unexpected_exception_note():
    def get(path):
        raise RuntimeError("secret tok body")
    r = _jira_main(get, "x")
    assert r["tickets"] == [] and r["notes"][0] == "ticket PROJ-1: RuntimeError, alignment skipped" and "tok" not in json.dumps(r)

def test_discover_lists_issue_fields():
    def get(path):
        assert path == "/issue/PROJ-1?expand=names"
        return {"names": {"parent": "Parent", "customfield_1": "Releases", "customfield_2": "Precondition", "summary": "Summary"},
                "fields": {"summary": "Title", "parent": {"key": "P-1", "fields": {"summary": "Feature"}},
                           "customfield_1": [{"key": "R-1"}, {"key": "R-2"}], "customfield_2": "line1\n  line2 " + "x" * 80,
                           "labels": [], "customfield_3": None, "project": {"key": "PROJ"}}}
    r = m.discover("PROJ-1", get)
    assert r["issue_fields"] == [{"id": "parent", "name": "Parent", "example": "P-1 — Feature"}]
    assert r["text_fields"] == [{"id": "customfield_2", "name": "Precondition", "preview": ("line1 line2 " + "x" * 80)[:60]}] and r["notes"] == []



def test_stacked_branch_names():
    # MR chains: feature/KEY-N targets feature/KEY-(N-1); the suffix is not part of the key
    for b, k in [("feature/DEMO-123-14", "DEMO-123"), ("feature/TEAM-456_4", "TEAM-456")]:
        assert m.extract_keys(m.DEFAULTS["key_pattern"], [("branch", b)], ["branch"]) == ([k], "branch")

def test_invalid_keys():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    u = d / "u.md"
    u.write_text("---\ntracker: jira\njira_host: h.example\ntoken_env: TT_TOKEN\nkey_pattern: '[^ ]+'\n---")
    calls = []

    def get(path):
        calls.append(path)
        return {"fields": {"summary": "s", "parent": {"key": "a;b"}}}
    orig, env = m.make_getter, m.os.environ.get("TT_TOKEN")
    m.make_getter, m.os.environ["TT_TOKEN"] = (lambda *a, **k: get), "tok"
    try:
        r = _run_main(["--branch", "../x a;b PROJ-1", "--project-root", str(d), "--user-config", str(u)])
    finally:
        m.make_getter = orig
        m.os.environ.pop("TT_TOKEN", None)
    assert r["keys"] == ["PROJ-1"] and calls == ["/issue/PROJ-1?fields=summary,issuetype,status,description,parent"]
    assert "ignored 2 key(s) from branch not in KEY-123 form" in r["notes"] and not any("a;b" in n or "../x" in n for n in r["notes"])
    assert r["tickets"][0]["parents"] == [] and "ticket PROJ-1: parent link is not a ticket key, not followed" in r["notes"]
    assert "ticket PROJ-1: field description not in the response" in r["notes"]
    calls.clear()
    r = m.discover("-x", get)
    assert calls == [] and r["notes"] == ["ignored key: not a ticket key"]



def _main_with(user, get, argv):
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "u.md").write_text(user)
    orig = m.make_getter
    m.make_getter, m.os.environ["TT_TOKEN"] = (lambda *a, **k: get), "tok"
    try:
        return _run_main(argv + ["--project-root", str(d), "--user-config", str(d / "u.md")])
    finally:
        m.make_getter = orig
        m.os.environ.pop("TT_TOKEN", None)


JIRA = "---\ntracker: jira\njira_host: h.example\ntoken_env: TT_TOKEN\n---"


def test_404_source_falls_through():
    import tempfile
    d = pathlib.Path(tempfile.mkdtemp())
    (d / "t").write_text("Fix UTF-8 decoding in SHA-256 helper")
    (d / "c").write_text("[PROJ-77] fix decoding")
    r = _main_with(JIRA, _fake({"PROJ-77": {"description": "x"}}),
                   ["--branch", "mr/12", "--title-file", str(d / "t"), "--commits-file", str(d / "c")])
    assert r["keys"] == ["PROJ-77"] and r["source"] == "commits" and [t["key"] for t in r["tickets"]] == ["PROJ-77"]
    assert "no key from title exists in Jira" in r["notes"]


def test_keys_only_never_fetches():
    r = _main_with(JIRA, lambda p: (_ for _ in ()).throw(AssertionError("network")), ["--branch", "feature/PROJ-1", "--keys-only"])
    assert r["keys"] == ["PROJ-1"] and r["tickets"] == [] and r["notes"] == []


def test_parent_unexpected_error_keeps_root():
    def get(path):
        if "/P-1" in path:
            raise m.http.client.IncompleteRead(b"")
        return {"fields": {"summary": "s", "description": "root text", "parent": {"key": "P-1"}}}
    r = _main_with(JIRA, get, ["--branch", "PROJ-1"])
    assert [t["key"] for t in r["tickets"]] == ["PROJ-1"] and r["tickets"][0]["fields"]["description"] == "root text"
    assert r["notes"] == ["ticket PROJ-1: parent P-1: IncompleteRead"]
    g = m.make_getter("h.example", "bearer", "", "tok", opener=lambda req, timeout: (_ for _ in ()).throw(m.http.client.IncompleteRead(b"")))
    try:
        g("/x")
        raise AssertionError("no FetchError")
    except m.FetchError as e:
        assert str(e) == "network error for /x: IncompleteRead"


def test_list_valued_scalar_and_quoted_values():
    cfg, notes = m.load_config("---\ntoken_command: [security, -w]\nkey_pattern: '[A-Z]+-\\d+'   # keys\n---", "")
    assert cfg["token_command"] == "" and notes == ["token_command must be a single value, not a list; using the default"]
    assert cfg["key_pattern"] == "[A-Z]+-\\d+"
    assert m.parse_config("---\nk: " + " " * 20000 + "x\n---") == {"k": "x"}


def test_more_than_three_keys_and_comments_value():
    r = _main_with("---\ntracker: off\ncomments: 1\n---", None, ["--branch", "AA-1 BB-1 CC-1 DD-1"])
    assert r["keys"] == ["AA-1", "BB-1", "CC-1"] and "4 keys in branch; using the first 3" in r["notes"]
    assert "comments is not true/false; comments off" in r["notes"]


def test_deadline_stops_fetching():
    g = m.make_getter("h.example", "bearer", "", "tok", opener=lambda req, timeout: _Resp(b"{}"), deadline=m.time.monotonic() - 1)
    try:
        g("/x")
        raise AssertionError("no FetchError")
    except m.FetchError as e:
        assert str(e) == "time budget for the run is spent"


def test_parent_of_other_type_no_missing_field_note():
    r = m.fetch_chain("A-1", _cfg(ticket_fields=["description", "cf_1"]),
                      _fake({"A-1": {"cf_1": "x", "parent": {"key": "E-1"}}, "E-1": {}}))
    assert "errors" not in r and [p["key"] for p in r["parents"]] == ["E-1"]


def test_block_lists_quoted_command_auth_and_truncation_note():
    c = m.parse_config("---\nticket_fields:\n  - description\n  - customfield_1  # defect\ntoken_command: \"op\" read x\n---")
    assert c == {"ticket_fields": ["description", "customfield_1"], "token_command": "\"op\" read x"}
    cfg, notes = m.load_config("---\njira_auth: Token\ntoken_env:\n---", "")
    assert cfg["jira_auth"] == "bearer" and notes == ["jira_auth is not bearer/basic; using bearer"]
    assert m.resolve_token(cfg, {})[1] == "no token: token_env and token_command are both empty"
    r = _main_with(JIRA.replace("---\ntracker", "---\nticket_fields: [d]\ntracker"), _fake({"PROJ-1": {"d": "z" * 70000}}), ["--branch", "PROJ-1"])
    assert "ticket text truncated by the size caps: PROJ-1" in r["notes"]

def test_check_ok_and_fail():
    ok = m.make_getter("h.example", "bearer", "", "tok", opener=lambda req, timeout: _Resp(b'{"displayName": "Ivan"}'))
    assert m.check(ok) == {"ok": True, "name": "Ivan"}

    def boom(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 401, "no", {}, None)
    try:
        m.check(m.make_getter("h.example", "bearer", "", "tok", opener=boom))
        assert False
    except m.FetchError as e:
        assert "401" in str(e) and "tok" not in str(e)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
    print("ok")
