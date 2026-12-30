#!/usr/bin/env python3
"""Validate crash report against mandatory field checklist.

Replaces the crash-report-reviewer Haiku agent with a deterministic script.
Structural checks (11/14) are definitive. Semantic checks (3/14: Root cause,
Trigger, Why now) use word-count heuristics — flagged as NEEDS_REVIEW when
content is too short or contains placeholder markers.

Section header policy: forensics-agents always emit English headers (Basic info,
Stack trace, Root cause, Proposed fix, Assignee, ...) — body content is in the
configured language. SECTION_ALIASES below is a safety-net for cases when the
LLM translates a header anyway. Add new languages by extending the dict — no
logic change required.

Usage:
    python3 validate-report.py < report.txt
    python3 validate-report.py --console-url "https://..." < report.txt
    python3 validate-report.py --format jira_only < report.txt

--format is the plugin's output_format: only the parts it asks for are checked
(both: 14 checks, detailed_only: 13, jira_only: 2 - the brief and its Assignee).

Output (stdout): YAML block with pass/score/missing/needs_review
Exit code: 0 when the report was checked (validation result in stdout), other
than 0 on bad arguments or empty input (error in stderr)
"""
import argparse
import re
import sys

PLACEHOLDER_RE = re.compile(
    r'\b(TBD|TODO|N/?A|UNKNOWN|PLACEHOLDER|FILL\s+IN|TO\s+BE\s+DETERMINED)\b',
    re.IGNORECASE,
)

VALID_COMPONENTS = {'ui', 'network', 'database', 'services', 'background', 'business'}

CRITICAL_FIELDS = {'Root cause', 'Assignee', 'Fix before', 'Fix after', 'Executed commands', 'JIRA Brief'}

# ---------------------------------------------------------------------------
# Multi-language section aliases (en + ru + es + de + fr + pt + it)
#
# Section headers are normatively English (see Language Policy in
# forensics-android.md / forensics-ios.md). This dict is a safety-net for
# reports where LLM translated a header. Substring match, lowercase.
# Add a new language: append its translations to each list. No code change.
# ---------------------------------------------------------------------------

SECTION_ALIASES = {
    'basic': [
        'basic info', 'basic information', 'basic',
        'базовая информация', 'базовая',
        'información básica', 'básico',
        'grundinformationen',
        'informations de base',
        'informações básicas',
        'informazioni di base',
    ],
    'stack_trace': [
        'stack trace', 'stack-trace',
        'анализ stack trace', 'анализ стека', 'стек',
        'análisis de stack', 'pila',
        'stack-analyse', 'stapel',
        'analyse de pile',
        'rastreio de pilha',
        'analisi stack',
    ],
    'checked_files': [
        'checked file', 'analyzed file', 'files checked',
        'проверенные файлы', 'проанализированные файлы',
        'archivos revisados', 'archivos analizados',
        'überprüfte dateien', 'analysierte dateien',
        'fichiers vérifiés', 'fichiers analysés',
        'arquivos verificados',
        'file controllati',
    ],
    'executed_commands': [
        'executed command', 'commands executed', 'git command',
        'выполненные команды', 'выполненные git команды',
        'comandos ejecutados',
        'ausgeführte befehle',
        'commandes exécutées',
        'comandos executados',
        'comandi eseguiti',
    ],
    'root_cause': [
        'root cause',
        'корневая причина', 'причина',
        'causa raíz',
        'grundursache',
        'cause racine',
        'causa raiz',
        'causa principale',
    ],
    'proposed_fix': [
        'proposed fix', 'solution',
        'предлагаемый fix', 'предлагаемое решение',
        'corrección propuesta', 'solución',
        'lösungsvorschlag', 'behebung',
        'correctif proposé', 'solution proposée',
        'correção proposta',
        'correzione proposta',
    ],
    'assignee': [
        'assignee',
        'ответственный', 'исполнитель',
        'asignado', 'responsable',
        'verantwortlich', 'zuständig',
        'assigné',
        'responsável',
        'assegnatario',
    ],
    'context_prev': [
        'context', 'контекст', 'contexto', 'kontext', 'contexte', 'contesto',
    ],
    'trigger': [
        'trigger',
        'триггер',
        'desencadenante', 'disparador',
        'auslöser',
        'déclencheur',
        'gatilho',
        'innesco',
    ],
    'why_now': [
        'why now',
        'почему сейчас',
        'por qué ahora',
        'warum jetzt',
        'pourquoi maintenant',
        'por que agora',
        'perché ora',
    ],
    'prevention': [
        'prevention',
        'предотвращение', 'профилактика',
        'prevención',
        'prävention',
        'prévention',
        'prevenção',
        'prevenzione',
    ],
}

JIRA_FIELD_ALIASES = {
    'Crash':        ['crash', 'краш', 'ошибка', 'fallo', 'absturz', 'plantage', 'queda', 'arresto'],
    'Component':    ['component', 'компонент', 'componente', 'komponente', 'composant'],
    'Assignee':     ['assignee', 'ответственный', 'исполнитель', 'asignado', 'responsable',
                     'verantwortlich', 'assigné', 'responsável', 'assegnatario'],
    'Problem':      ['problem', 'проблема', 'problema', 'problème'],
    'Stack trace':  ['stack trace', 'stack-trace', 'стек', 'pila', 'stapel', 'pile',
                     'rastreio de pilha', 'stack'],
    'Fix':          ['fix', 'исправление', 'решение', 'corrección', 'solución',
                     'behebung', 'lösung', 'correctif', 'solution',
                     'correção', 'correzione'],
    'Reproduction': ['reproduction', 'воспроизведение', 'шаги воспроизведения',
                     'reproducción', 'reproduktion', 'reprodução', 'riproduzione'],
    'Firebase':     ['firebase'],
}

BEFORE_TOKENS = ['before', 'до', 'antes', 'vorher', 'avant', 'prima']
AFTER_TOKENS  = ['after',  'после', 'después', 'nachher', 'après', 'depois', 'dopo']


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

_HEADER_RE = re.compile(r'^(#{2,3})\s+(.+)$')
# bold-only header: line is entirely **Text** or **Text:**  (no other content)
_BOLD_HEADER_RE = re.compile(r'^\*\*([^*]+?)\*\*\s*:?\s*$')
_INLINE_HEADER_RE = re.compile(r'^\*\*([^*]+?):?\*\*\s*:?\s*(\S.*)$')
_SECTION_LABELS = {a for aliases in SECTION_ALIASES.values() for a in aliases}


def split_sections(text):
    """Split markdown text into {lowercase_header: content} by ## / ### headers
    AND bold-only header lines (`**Basic info:**` / `**Базовая информация:**`).

    Forensics agents use `**Bold:**` lines as subheaders inside a `### Crash:`
    parent section — those need to be addressable too.
    """
    sections = {}
    current = None
    lines = []

    def flush(name, body_lines):
        if name is None:
            return
        # first-write-wins: the JIRA Brief repeats labels (`**Assignee**: ...`)
        # and must not overwrite the detailed section.
        sections.setdefault(name, '\n'.join(body_lines))

    for line in text.split('\n'):
        m = _HEADER_RE.match(line)
        if m:
            flush(current, lines)
            current = m.group(2).strip().lower()
            lines = []
            continue
        bm = _BOLD_HEADER_RE.match(line.strip())
        if bm:
            flush(current, lines)
            current = bm.group(1).strip().lower()
            lines = []
            continue
        # `**Assignee**: Jane Doe` — label and value on one line (live agent format).
        # Only known section labels, so bold emphasis inside prose stays body text.
        im = _INLINE_HEADER_RE.match(line.strip())
        if im and im.group(1).strip().lower() in _SECTION_LABELS:
            flush(current, lines)
            current = im.group(1).strip().lower()
            lines = [im.group(2)]
            continue
        lines.append(line)
    flush(current, lines)
    return sections


# `### Crash: NPE in BasicAuthInterceptor` is a title: a class name in it is not a section.
_TITLE_RE = re.compile(r'(?:{})\s*:\s*\S'.format('|'.join(JIRA_FIELD_ALIASES['Crash'])))


def find_section(sections, key):
    """Return content of the section for `key`: a header that starts with an alias as
    whole words (plural allowed) wins over one that only contains it."""
    aliases = SECTION_ALIASES[key]
    starts = re.compile(r'(?:{})s?(?!\w)'.format('|'.join(map(re.escape, aliases))))
    headers = [h for h in sections if not _TITLE_RE.match(h)]
    for matches in (starts.match, lambda h: any(a in h for a in aliases)):
        for header in headers:
            if matches(header):
                return sections[header]
    return None


def word_count(text):
    t = re.sub(r'```[\s\S]*?```', '', text)
    t = re.sub(r'`[^`]*`', '', t)
    t = re.sub(r'[#*_\[\]()]', ' ', t)
    return len(t.split())


def sentence_count(text):
    t = re.sub(r'```[\s\S]*?```', '', text)
    t = re.sub(r'`[^`]*`', '', t)
    parts = re.split(r'[.!?]+', t)
    return sum(1 for p in parts if len(p.strip().split()) >= 3)


def is_placeholder_only(text):
    stripped = text.strip()
    return bool(PLACEHOLDER_RE.search(stripped)) and len(stripped.split()) <= 5


def extract_subfield_any(text, aliases):
    """Find subfield labelled by any of `aliases`. Returns content until next bold-label or section break."""
    for alias in aliases:
        pattern = r'(?:\*\*)?{}(?:\*\*)?[:\s]*(.+?)(?=\n\s*\*\*[A-Za-zА-Яа-я]|\n\s*#{{2,}}|\Z)'.format(
            re.escape(alias)
        )
        m = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
        if m:
            return m.group(1).strip()
    return None


def get_semantic_field(sections, alias_key):
    """Get text for Trigger/Why now/Prevention — from dedicated section or parent context section."""
    context = find_section(sections, 'context_prev')
    s = find_section(sections, alias_key)
    # "Context & Prevention" also contains "prevention": the parent section is not the point itself.
    if s and s.strip() and s != context:
        return s.strip()
    if context:
        return extract_subfield_any(context, SECTION_ALIASES[alias_key])
    return None


# ---------------------------------------------------------------------------
# Field checks — each returns 'OK', 'MISSING', or 'NEEDS_REVIEW'
# ---------------------------------------------------------------------------

def chk_exception(sections):
    s = find_section(sections, 'basic')
    if not s:
        return 'MISSING'
    m = re.search(r'(?:exception|error|crash\s*type|исключение|ошибка|тип\s*краша)[:\s]+(\S.+)',
                  s, re.IGNORECASE)
    return 'OK' if m and not is_placeholder_only(m.group(1)) else 'MISSING'


def chk_version(sections):
    s = find_section(sections, 'basic')
    if not s:
        return 'MISSING'
    # Match en/de/fr/it/pt 'vers...' and ru 'верс...' prefixes (handles plural/case forms)
    if re.search(r'(?i)\b(?:vers|верс)', s):
        return 'OK'
    if 'DATA UNAVAILABLE' in s.upper():
        return 'OK'
    return 'MISSING'


def chk_component(sections):
    s = find_section(sections, 'basic')
    if not s:
        return 'MISSING'
    words = set(re.findall(r'\b\w+\b', s.lower()))
    return 'OK' if words & VALID_COMPONENTS else 'MISSING'


def chk_stack_trace(sections):
    s = find_section(sections, 'stack_trace')
    if not s:
        return 'MISSING'
    # `File.kt:77` (any trailing char, e.g. a backtick) or `(77)` / `:77:`
    line_num_hits = len(re.findall(r'\.\w+:\d+\b|[:(]\d+[):]', s))
    if line_num_hits >= 3:
        return 'OK'
    # Fallback: stack-frame "at <symbol>" lines (Java/Kotlin/iOS) — accept >=4 even
    # without explicit line numbers (system frames often omit them).
    frame_hits = len(re.findall(r'(?im)^\s*at\s+\S', s))
    if frame_hits >= 4:
        return 'OK'
    if line_num_hits >= 2 and frame_hits >= 2:
        return 'OK'
    return 'MISSING'


def chk_checked_files(sections):
    s = find_section(sections, 'checked_files')
    if not s or not s.strip():
        return 'MISSING'
    if re.search(r'(?:author|commit|blame|автор|коммит)', s, re.IGNORECASE):
        return 'OK'
    if re.search(r'`[^`]+\.\w+`', s):
        return 'OK'
    return 'MISSING'


def chk_executed_commands(sections):
    """Evidence check: the report must name a command that actually inspected code.

    `git fetch` is deliberately NOT accepted — forensics agents run it as a
    mandatory pre-flight before any blame, so it is present in every run and
    proves nothing about the agent having looked at the code.
    """
    s = find_section(sections, 'executed_commands')
    # Anchored to the start of a line (optionally a list bullet or a code fence),
    # so prose that merely mentions a command - "no inspection yet, git blame later" -
    # is not evidence that one ran.
    cmd = r'(?m)^[ \t]*(?:[-*+][ \t]+|\d+[.)][ \t]+)?`{0,3}[ \t]*git\s+(?:blame|log|ls-tree)\b'
    return 'OK' if s and re.search(cmd, s) else 'MISSING'


def chk_root_cause(sections):
    """Semantic check: >=2 sentences of technical explanation, >=15 words."""
    s = find_section(sections, 'root_cause')
    if not s or not s.strip():
        return 'MISSING'
    if is_placeholder_only(s):
        return 'NEEDS_REVIEW'
    if word_count(s) < 15:
        return 'NEEDS_REVIEW'
    if sentence_count(s) >= 2:
        return 'OK'
    return 'NEEDS_REVIEW'


# A fence opens a line: ``` inside a string of the code is not one.
_FENCE_RE = re.compile(r'(?m)^[ \t]*```')
_BLOCK_RE = re.compile(r'(?ms)^[ \t]*```[^\n]*\n(.*?)^[ \t]*```')


def _label_re(tokens):
    """A label line: `Before:`, `**Before:**`, `1. Before:`, `Current code (before):`,
    `// Before: x`, `<!-- Before: x -->`. Group `tail`: what follows the word."""
    return re.compile(r'(?im)^(?:[^\w\n`]|\d+[.)])*(?:{0})\b(?P<tail>.*)$|^[^\n`]*\b(?:{0})\)?\**:\**[ \t]*$'
                      .format('|'.join(tokens)))


def _has_code_under(body, tokens, other_tokens):
    """Is there a non-empty code block under the label, or, when the label is a comment
    inside a block, code from it to the next label or the end of that block?"""
    for label in _label_re(tokens).finditer(body):
        rest = body[label.end():]
        if len(_FENCE_RE.findall(body[:label.start()])) % 2 == 0:  # the label stands outside a block
            block = _BLOCK_RE.search(rest)
            other = _label_re(other_tokens).search(rest)
            code = block.group(1) if block and not (other and other.start() < block.start()) else ''
        else:
            following = _FENCE_RE.split(rest)[0]
            other = _label_re(tokens + other_tokens).search(following)
            code = re.sub(r'^\W+$', '', label['tail'] or '') + following[:other.start() if other else None]
        if code.strip():
            return True
    return False


def _chk_fix(sections, tokens, other_tokens):
    # Bold-only split may peel `**Before:**`/`**After:**` into their own sections.
    for header, body in sections.items():
        if header.strip(': ') in tokens and any(code.strip() for code in _BLOCK_RE.findall(body)):
            return 'OK'
    s = find_section(sections, 'proposed_fix')
    return 'OK' if s and _has_code_under(s, tokens, other_tokens) else 'MISSING'


def chk_fix_before(sections):
    return _chk_fix(sections, BEFORE_TOKENS, AFTER_TOKENS)


def chk_fix_after(sections):
    return _chk_fix(sections, AFTER_TOKENS, BEFORE_TOKENS)


def chk_assignee(sections):
    s = find_section(sections, 'assignee')
    if not s or not s.strip():
        return 'MISSING'
    # Before the git blame test: "TBD (git blame was not run)" names no one. A TBD
    # with a reason may be right, which is for the command to judge.
    placeholder = PLACEHOLDER_RE.search(s)
    # Only punctuation and labels ("Primary:") stand before it.
    if placeholder and re.fullmatch(r'(?:\W|\w+(?: \w+)?\**:)*', s[:placeholder.start()]):
        # In a brief the next field (`**Problem**: ...`) follows and is not the reason.
        reason = re.split(r'\n\s*\*\*', s[placeholder.start():])[0]
        return 'NEEDS_REVIEW' if word_count(reason) >= 10 else 'MISSING'
    if re.search(r'git\s*blame|git\s*log', s, re.IGNORECASE):
        return 'OK'
    if word_count(s) >= 3:
        return 'OK'
    return 'MISSING'


def chk_trigger(sections):
    """Semantic check: specific action/event."""
    text = get_semantic_field(sections, 'trigger')
    if not text:
        return 'MISSING'
    if is_placeholder_only(text):
        return 'NEEDS_REVIEW'
    if word_count(text) < 3:
        return 'NEEDS_REVIEW'
    return 'OK'


def chk_why_now(sections):
    """Semantic check: explanation of what changed."""
    text = get_semantic_field(sections, 'why_now')
    if not text:
        return 'MISSING'
    if is_placeholder_only(text):
        return 'NEEDS_REVIEW'
    if word_count(text) < 5:
        return 'NEEDS_REVIEW'
    return 'OK'


def chk_prevention(sections):
    text = get_semantic_field(sections, 'prevention')
    if not text:
        return 'MISSING'
    if is_placeholder_only(text):
        return 'MISSING'
    return 'OK' if word_count(text) >= 3 else 'MISSING'


def chk_jira_brief(text, console_url=None):
    """Check JIRA Brief section. Returns (status, missing_sub_fields)."""
    m = re.search(r'#{2,3}\s*JIRA\s*Brief(.*?)(?=\n#{2,3}\s[^#]|\Z)',
                  text, re.IGNORECASE | re.DOTALL)
    if not m:
        return 'MISSING', []
    jira = m.group(1)
    missing = []
    for canonical, aliases in JIRA_FIELD_ALIASES.items():
        found = False
        for alias in aliases:
            if re.search(r'(?:\*\*)?{}(?:\*\*)?[:\s]'.format(re.escape(alias)),
                         jira, re.IGNORECASE):
                found = True
                break
        if not found:
            missing.append(canonical)
    if console_url and console_url not in jira:
        missing.append('Firebase URL (expected: {})'.format(console_url))
    return ('OK', []) if not missing else ('PARTIAL', missing)


# ---------------------------------------------------------------------------
# Main validation
# ---------------------------------------------------------------------------

CHECKS = [
    ('Exception',           chk_exception,         "Specify exception type in Basic info"),
    ('App version',         chk_version,           "Specify app version or [DATA UNAVAILABLE]"),
    ('Component',           chk_component,         "Specify component: UI/Network/Database/Services/Background"),
    ('Stack trace analysis', chk_stack_trace,       "Include >=3 stack lines with line numbers"),
    ('Checked files',       chk_checked_files,     "Include >=1 file with author and commit info"),
    ('Executed commands',   chk_executed_commands,  "Include >=1 git blame/git log command"),
    ('Root cause',          chk_root_cause,        "Provide >=2 sentences of technical explanation"),
    ('Fix before',          chk_fix_before,        "Add Before code block in Proposed fix"),
    ('Fix after',           chk_fix_after,         "Add After code block in Proposed fix"),
    ('Assignee',            chk_assignee,          "Specify name + source (git blame: file:line)"),
    ('Trigger',             chk_trigger,           "Specify the action/event that triggers the crash"),
    ('Why now',             chk_why_now,           "Explain what changed to cause this now"),
    ('Prevention',          chk_prevention,        "Add recommendation on how to prevent this"),
]


FORMATS = ('both', 'detailed_only', 'jira_only')


def validate(text, console_url=None, report_format='both'):
    sections = split_sections(text)
    # A brief alone has no detailed sections, but `**Assignee**: ...` in it reads as one.
    checks = [c for c in CHECKS if c[0] == 'Assignee'] if report_format == 'jira_only' else CHECKS
    total = len(checks)

    ok = 0
    missing = []
    needs_review = []

    for name, fn, fix_hint in checks:
        result = fn(sections)
        if result == 'OK':
            ok += 1
        elif result == 'MISSING':
            missing.append({'field': name, 'format': 'detailed', 'fix': fix_hint})
        elif result == 'NEEDS_REVIEW':
            needs_review.append({'field': name, 'format': 'detailed', 'fix': fix_hint})
            ok += 1  # counts toward score, but flagged for LLM review

    if report_format != 'detailed_only':  # JIRA Brief — 1 check (14th field)
        total += 1
        jira_status, jira_missing = chk_jira_brief(text, console_url)
        if jira_status == 'OK':
            ok += 1
        elif jira_status == 'MISSING':
            missing.append({'field': 'JIRA Brief', 'format': 'jira_brief',
                            'fix': 'Add complete JIRA Brief section'})
        else:  # PARTIAL
            missing.append({'field': 'JIRA Brief', 'format': 'jira_brief',
                            'fix': 'Missing fields: {}'.format(', '.join(jira_missing))})

    # Determine pass / fail / null
    has_critical = any(m['field'] in CRITICAL_FIELDS for m in missing)
    if has_critical or len(missing) > 2:
        pass_val = False
    elif needs_review:
        pass_val = None  # LLM command decides
    else:
        pass_val = True

    return {
        'pass': pass_val,
        'score': '{}/{}'.format(ok, total),
        'missing': missing,
        'needs_review': needs_review,
    }


# ---------------------------------------------------------------------------
# YAML output
# ---------------------------------------------------------------------------

def to_yaml(result):
    lines = ['review:']
    p = result['pass']
    lines.append('  pass: {}'.format('null' if p is None else str(p).lower()))
    lines.append('  score: "{}"'.format(result['score']))
    for key in ('missing', 'needs_review'):
        items = result[key]
        if not items:
            lines.append('  {}: []'.format(key))
        else:
            lines.append('  {}:'.format(key))
            for item in items:
                lines.append('    - field: "{}"'.format(item['field']))
                lines.append('      format: "{}"'.format(item['format']))
                lines.append('      fix: "{}"'.format(item['fix']))
    return '\n'.join(lines)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description='Validate a crash report from stdin.')
    parser.add_argument('--console-url')
    parser.add_argument('--format', choices=FORMATS, default='both', help="the plugin's output_format")
    args = parser.parse_args()

    text = sys.stdin.read()
    if not text.strip():
        print('ERROR: empty input', file=sys.stderr)
        sys.exit(1)

    print(to_yaml(validate(text, args.console_url, args.format)))


if __name__ == '__main__':
    main()
