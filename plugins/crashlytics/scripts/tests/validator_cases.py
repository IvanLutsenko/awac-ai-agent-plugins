"""Reports the validator must fail, flag or accept: sample-en-report.md with one change each.

Run by run-tests.sh. Every change is asserted to have happened, so a renamed
heading in the sample cannot turn a case into a check of the untouched report.
"""
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
PLUGIN = HERE.parents[1]
VALIDATOR = HERE.parent / 'validate-report.py'
SAMPLE = (HERE / 'sample-en-report.md').read_text(encoding='utf-8')
RU = (HERE / 'sample-ru-report.md').read_text(encoding='utf-8')
BOLD = (HERE / 'sample-inline-headers.md').read_text(encoding='utf-8')  # the layout of the agents' template

ASSIGNEE = r'(?ms)^### Assignee\n.*?(?=^### )'
JIRA_AT = SAMPLE.index('## JIRA Brief')


def change(pattern, replacement, text=SAMPLE):
    out, n = re.subn(pattern, lambda _: replacement, text)
    assert n, f'the sample no longer matches {pattern!r}'
    return out


def assignee(body):
    return change(ASSIGNEE, f'### Assignee\n\n{body}\n\n')


def titled(name):
    return change(r'(?m)^### Crash: .*$', f'### Crash: NullPointerException in {name}')


def fix(body, text=SAMPLE):
    return change(r'(?ms)^### Proposed fix\n.*?(?=^### )', f'### Proposed fix\n\n{body}\n\n', text)


def run(text, *args):
    r = subprocess.run([sys.executable, str(VALIDATOR), *args], input=text, capture_output=True, text=True, encoding='utf-8')
    out = r.stdout
    field = lambda key: re.search(rf'(?m)^  {key}: "?([^"\n]*)', out)
    names = lambda key: re.findall(r'- field: "([^"]*)"', (re.search(rf'(?ms)^  {key}:(.*?)(?=^  \w|\Z)', out) or [''])[0])
    return {
        'pass': field('pass') and field('pass')[1], 'score': field('score') and field('score')[1],
        'missing': names('missing'), 'needs_review': names('needs_review'),
    }


def bold(label, body):
    return change(rf'(?ms)^\*\*{label}\*\*:.*?(?=^\*\*(?:Proposed fix|Assignee)\*\*)', body + '\n\n', BOLD)


BEFORE = '**Before:**\n\n```java\n{}\n```\n\n'
AFTER = '**After:**\n\n```java\n{}\n```'
CODE = 'card.getNumber();'
PLAIN_BEFORE = 'Before:\n```java\n' + CODE + '\n```\n\n'
PLAIN_AFTER = 'After:\n```java\n' + CODE + '\n```'
CARD = 'The card is null while validation runs. The click handler reads it without a check and the app crashes.\n\n'
CONTEXT = r'(?ms)^### Context & Prevention\n.*?(?=^## )'
POINTS = ('Trigger', 'User taps Pay before validation ends.'), ('Why now', 'Validation became async in v2.3.0.'), ('Prevention', 'Disable the button until validated.')

# name, report, validator arguments, pass, score, missing, needs_review
CASES = [
    ('no Root cause', change(r'(?ms)^### Root cause\n.*?(?=^### )', ''), [], 'false', '13/14', ['Root cause'], []),
    ('Assignee: TBD, blame not run', assignee('TBD (git blame was not run)'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: bold TBD', assignee('**TBD** - see git log'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: TBD with a reason', assignee('TBD - git blame shows only a build bot for these lines and the previous owner left the team'),
     [], 'null', '14/14', [], ['Assignee']),
    ('Assignee: named, alternative N/A', assignee('**John Smith** (git blame: PaymentProcessor.java:45)\n- Alternative: N/A'),
     [], 'true', '14/14', [], []),
    ('Assignee: labelled TBD', assignee('- Primary: TBD (git blame was not run)'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: a word before TBD', assignee('Still TBD (git blame was not run)'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: _TBD_', assignee('_TBD_ (git blame was not run)'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: not determined', assignee('Not determined (git blame was not run)'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: ru, not determined', assignee('Не определён (git blame не запускался)'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: TBD after a label with a remark', assignee('- **Primary Owner (git blame):** TBD (git blame was not run)'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: TBD after a long label', assignee('Developer from git blame: TBD (not run)'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: TBD, then where blame points', assignee('TBD\n- Source: git blame line 45 shows a build bot'), [], 'null', '14/14', [], ['Assignee']),
    ('Assignee: no team, a name', assignee('- Team: N/A\n- Name: John Smith (git blame: A.java:45)'), [], 'true', '14/14', [], []),
    ('Assignee: no team, a login', assignee('- Team: N/A\n- Name: jsmith (git blame: A.java:45)'), [], 'true', '14/14', [], []),
    ('Assignee: name and N/A on one line', assignee('John Smith (git blame: A.java:45), alternative: N/A'), [], 'true', '14/14', [], []),
    ('Assignee: login, alternative N/A', assignee('jsmith - git blame line 45\n- Alternative: N/A'), [], 'true', '14/14', [], []),
    ('Assignee: name alone in bold', assignee('**John Smith**\n- Source: git blame line 45'), [], 'true', '14/14', [], []),
    ('Assignee: no team, a name without blame', assignee('- Team: N/A\n- Name: John Smith'), [], 'true', '14/14', [], []),
    ('Assignee: no team, login and blame apart', assignee('- Team: N/A\n- Name: jsmith\n- Source: git blame: A.java:45'), [], 'true', '14/14', [], []),
    ('Assignee: name, dash, blame', assignee('John Smith - git blame: A.java:45\n- Alternative: N/A'), [], 'true', '14/14', [], []),
    ('Assignee: no name either', assignee('- Team: N/A\n- Name: N/A'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: a sentence, then TBD', assignee('Could not run git blame for line 45, so TBD'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: "Git Blame" is not a name', assignee('Git Blame was not run, so TBD'), [], 'false', '13/14', ['Assignee'], []),
    *((f'Assignee: {body[:32]!r}, no alternative', assignee(body + '\n- Alternative: N/A'), [], 'true', '14/14', [], []) for body in (
        'jsmith\n- Source: blame of line 21', 'jsmith\n- Source: git log shows jsmith owns the file',
        'jsmith (blame: ShareUriFactory.kt:21)', 'Jane\n- Source: blame')),
    *((f'Assignee: {name}, "unknown" elsewhere', assignee(name + '\n- Source: git blame line 45. Previous author unknown'), [], 'true', '14/14', [], []) for name in (
        'jsmith', '**jsmith**', '`jsmith`', 'jsmith <j@example.com>', '[John Smith](mailto:j@example.com)', '**John Smith**')),
    *((f'Assignee: {body}', assignee(body), [], 'true', '14/14', [], []) for body in (
        'John Smith. Ticket: TBD', 'Jane Doe. Login unknown.', 'John Smith / backup TBD', '**John Smith**. Slack: N/A', 'jsmith. Ticket: TBD')),
    ('Assignee: a remark in the label, a login', change(r'(?ms)^### Assignee\n.*?(?=^### )', '**Assignee** (git blame):\njsmith\n\n'), [], 'true', '14/14', [], []),
    ('Assignee: the value in the remark', change(r'(?ms)^### Assignee\n.*?(?=^### )', '**Assignee** (John Smith, git blame line 45)\n\n'), [], 'true', '14/14', [], []),
    ('Assignee: a label with a remark and no name', assignee('Primary (git blame):'), [], 'false', '13/14', ['Assignee'], []),
    ('Assignee: a login, no co-authors', assignee('**jsmith** (git blame: A.kt:45)\n- Co-authors: N/A'), [], 'true', '14/14', [], []),
    ('Assignee: "not available" is about the token', assignee('jsmith, last change of the line where the token is not available (git blame: A.kt:45)'), [], 'true', '14/14', [], []),
    ('Assignee: a login, no previous owner', assignee('jsmith\n- Source: blame of line 21\n- Previous owner: unknown'), [], 'true', '14/14', [], []),
    ('Assignee: TBD and no alternative', assignee('- Primary: TBD\n- Alternative: N/A'), [], 'false', '13/14', ['Assignee'], []),
    *((f'Assignee: {body}', assignee(body), [], 'false', '13/14', ['Assignee'], []) for body in (
        'Could not determine (git blame was not run)', "Couldn't determine (git blame was not run)", 'No assignee (git blame was not run)', 'Cannot be determined - git blame failed', 'Undetermined (git blame was not run)',
        'None (git blame was not run)', 'Not available (git blame was not run)', 'No owner identified',
        'Не удалось определить (git blame не запускался)', '?? (git blame not executed)')),
    ('Root cause under a bold subheading', change(r'(?m)^### Root cause\n', '### Root cause\n\n**Technical explanation:**\n'), [], 'true', '14/14', [], []),
    ('Root cause under a subheading with "context"', change(r'(?m)^### Root cause\n', '### Root cause\n\n**Technical context:**\n'), [], 'true', '14/14', [], []),
    ('Root cause heading, next section in bold', change(r'(?ms)^### Root cause\n.*?(?=^### )', '### Root cause\n\n**Proposed fix:**\n' + CARD), [], 'false', '13/14', ['Root cause'], []),
    ('bold Root cause, bold subheading', bold('Root cause', '**Root cause**:\n\n**Technical explanation:**\n' + CARD), [], 'true', '14/14', [], []),
    ('Root cause, a subheading and no text', change(r'(?ms)^### Root cause\n.*?(?=^### )', '### Root cause\n\n**Technical explanation:**\n\n'), [], 'false', '13/14', ['Root cause'], []),
    ('Root cause unknown, text under a subheading', change(r'(?ms)^### Root cause\n.*?(?=^### )', '### Root cause\nUnknown.\n\n**Evidence:**\n' + CARD), [], 'null', '14/14', [], ['Root cause']),
    ('Trigger, Why now, Prevention in brackets', change(CONTEXT, ''.join(f'**{k}** ({v})\n' for k, v in POINTS) + '\n'), [], 'true', '14/14', [], []),
    ('bold Root cause with a remark', bold('Root cause', '**Root cause (technical)**: ' + CARD), [], 'true', '14/14', [], []),
    ('bold Root cause, nothing under it', bold('Root cause', '**Root cause**:'), [], 'false', '13/14', ['Root cause'], []),
    *((f'bold fix, {b}', bold('Proposed fix', f'**Proposed fix**:\n\n**{b}**\n```java\n{CODE}\n```\n\n**{a}**\n```java\n{CODE}\n```'), [], 'true', '14/14', [], [])
      for b, a in (('Current code (before):', 'Fixed code (after):'), ('Before (A.kt:21):', 'After (A.kt:21):'), ('Before - current code:', 'After - fixed code:'))),
    ('bold fix, After has no code, a test has', bold('Proposed fix', f'**Proposed fix**:\n\n{PLAIN_BEFORE}After:\nsee the ticket.\n\n**Unit test to add:**\n```java\n{CODE}\n```'), [], 'false', '13/14', ['Fix after'], []),
    ('a bold file name before the block', fix('Before:\n**Card.java:45**\n```java\n' + CODE + '\n```\n\n' + PLAIN_AFTER), [], 'true', '14/14', [], []),
    ('the template heading as it stands', change(r'(?m)^\*\*Context & Prevention\*\*:', '**Context & Prevention** (MANDATORY — all 3 points!):', BOLD), [], 'true', '14/14', [], []),
    ('a name in bold with its blame', assignee('**John Smith** (git blame: A.java:45)'), [], 'true', '14/14', [], []),
    ('empty Before and After', fix(BEFORE.format('') + AFTER.format('  ')), [], 'false', '12/14', ['Fix before', 'Fix after'], []),
    ('empty Before only', fix(BEFORE.format('') + AFTER.format(CODE)), [], 'false', '13/14', ['Fix before'], []),
    ('empty Before, prose after the block', fix(BEFORE.format('') + 'The card is read here.\n\n' + AFTER.format(CODE)),
     [], 'false', '13/14', ['Fix before'], []),
    ('empty Before, another block before After', fix(BEFORE.format('') + 'Test to add:\n```java\ntest();\n```\n\n' + AFTER.format(CODE)),
     [], 'false', '13/14', ['Fix before'], []),
    ('Before without a block', fix('Before:\nsame as in the stack trace.\n\n' + PLAIN_AFTER), [], 'false', '13/14', ['Fix before'], []),
    ('bold Before without a block', fix('**Before:**\nsame as in the stack trace.\n\n' + PLAIN_AFTER), [], 'false', '13/14', ['Fix before'], []),
    ('prose that starts with "After"', fix('Before:\nAfter login the card is read without a check:\n```java\n' + CODE + '\n```\n\n' + PLAIN_AFTER),
     [], 'true', '14/14', [], []),
    ('prose that starts with "Before"', fix(PLAIN_BEFORE + 'After:\nBefore the read the card is checked:\n```java\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('labels in a sentence', fix('Before the fix:\n```java\n' + CODE + '\n```\n\nAfter the fix:\n```java\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('plain labels, empty After', fix('Before:\n```java\n' + CODE + '\n```\n\nAfter:\n```java\n```'), [], 'false', '13/14', ['Fix after'], []),
    ('plain labels', fix('Before:\n```java\n' + CODE + '\n```\n\nAfter:\n```java\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('one block, comment labels', fix('```java\n// Before:\n' + CODE + '\n\n// After:\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('one block, nothing under Before', fix('```java\n// Before:\n\n// After:\n' + CODE + '\n```'), [], 'false', '13/14', ['Fix before'], []),
    ('labels at the line end', fix('Current code (before):\n```java\n' + CODE + '\n```\n\nFixed code (after):\n```java\n' + CODE + '\n```'),
     [], 'true', '14/14', [], []),
    ('numbered labels', fix('1. Before:\n```java\n' + CODE + '\n```\n\n2. After:\n```java\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('code on the comment label line', fix('```kotlin\n// Before: card.number\n// After: card?.number\n```'), [], 'true', '14/14', [], []),
    ('statements on the comment label line', fix('```kotlin\n// Before: return card\n// After: return null\n```'), [], 'true', '14/14', [], []),
    ('operators on the comment label line', fix('```kotlin\n// Before: card!!\n// After: card ?: other\n```'), [], 'true', '14/14', [], []),
    ('comment labels with a remark, no code', fix('```java\n// Before (crashes here)\n\n// After (fixed)\n```'), [], 'false', '12/14', ['Fix before', 'Fix after'], []),
    ('comment labels with prose, no code', fix('```java\n// Before: crashes in Card.java:45\n// After: fixed\n```'), [], 'false', '12/14', ['Fix before', 'Fix after'], []),
    ('comment labels with a remark and code', fix('```java\n// Before (crashes here)\n' + CODE + '\n// After (fixed): card.number\n```'), [], 'true', '14/14', [], []),
    ('backticks inside the code', fix('Before:\n```java\nString fence = "```";\n```\n\nAfter:\n```java\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('ru: no label, "до" inside a word', change(r'(?ms)^### Предлагаемый fix\n.*?(?=^### )', '### Предлагаемый fix\n\nДоступ к иконке.\n\n```xml\n<a/>\n```\n\n', RU),
     [], 'false', '12/14', ['Fix before', 'Fix after'], []),
    ('no Prevention', change(r'(?m)^- \*\*Prevention\*\*:.*\n', ''), [], 'true', '13/14', ['Prevention'], []),
    ('Trigger, Why now, Prevention as headings', change(CONTEXT, ''.join(f'### {k}\n\n{v}\n\n' for k, v in POINTS)), [], 'true', '14/14', [], []),
    ('the same as bold labels', change(CONTEXT, ''.join(f'**{k}**: {v}\n' for k, v in POINTS) + '\n'), [], 'true', '14/14', [], []),
    # The crash title is not a section, whatever words the class name holds.
    ('title with "basic"', titled('BasicAuthInterceptor'), [], 'true', '14/14', [], []),
    ('title with "context"', titled('ContextWrapper'), [], 'true', '14/14', [], []),
    ('title with "solution"', titled('SolutionActivity'), [], 'true', '14/14', [], []),
    ('title without "Crash:"', change(r'(?m)^### Crash: .*$', '### BasicAuthInterceptor crashes on startup'), [], 'true', '14/14', [], []),
    ('detailed_only', SAMPLE[:JIRA_AT], ['--format', 'detailed_only'], 'true', '13/13', [], []),
    ('detailed_only, no Root cause', change(r'(?ms)^### Root cause\n.*?(?=^### )', '', SAMPLE[:JIRA_AT]), ['--format', 'detailed_only'],
     'false', '12/13', ['Root cause'], []),
    ('jira_only', SAMPLE[JIRA_AT:], ['--format', 'jira_only'], 'true', '2/2', [], []),
    ('jira_only, Assignee: TBD', change(r'(?m)^\*\*Assignee\*\*: .*$', '**Assignee**: TBD (git blame was not run)', SAMPLE[JIRA_AT:]), ['--format', 'jira_only'],
     'false', '1/2', ['Assignee'], []),
    *((f'jira_only, Assignee:{empty}', change(r'(?m)^\*\*Assignee\*\*: .*$', f'**Assignee**:{empty}', SAMPLE[JIRA_AT:]), ['--format', 'jira_only'],
       'false', '1/2', ['Assignee'], []) for empty in ('', ' -', ' —')),
    ('jira_only without the brief', SAMPLE[:JIRA_AT], ['--format', 'jira_only'], 'false', '1/2', ['JIRA Brief'], []),
    ('both, no JIRA Brief', SAMPLE[:JIRA_AT], [], 'false', '13/14', ['JIRA Brief'], []),
]

failed = 0


def report(name, problem):
    global failed
    failed += bool(problem)
    print(f'  {name:<45} {"FAIL " + problem if problem else "OK"}')


for name, text, args, *want in CASES:
    got = list(run(text, *args).values())
    report(name, '' if got == want else f'want {want}, got {got}')

r = subprocess.run([sys.executable, str(VALIDATOR), '--format', 'short'], input=SAMPLE, capture_output=True, text=True, encoding='utf-8')
report('unknown format is an error', '' if r.returncode == 2 and 'invalid choice' in r.stderr else f'rc {r.returncode}: {r.stdout or r.stderr}')

# The commands must tell the validator which format they asked the agent for.
for name in ('crash-report', 'crash-report-android', 'crash-report-ios'):
    text = (PLUGIN / 'commands' / f'{name}.md').read_text(encoding='utf-8')
    call = re.search(r'validate-report\.py \\\n +--format \{output_format\}', text)
    report(f'{name} passes --format', '' if call else 'the validator call has no --format {output_format}')

# Exact commands only: a trailing mask lets a flag write a file, run a program or delete a
# branch (git log --output=, git fetch --upload-pack=, git branch -D). These masks may stay:
# the commands behind them have no such option.
NARROW = {
    'Bash(git ls-tree:*)', 'Bash(test -f:*)', 'Bash(firebase apps:list --project *)',
    'Bash(${CLAUDE_PLUGIN_ROOT}/scripts/*)', 'Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/*)',
    'Bash(${CLAUDE_PLUGIN_ROOT}/scripts/check-prerequisites.sh:*)',
    'Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/validate-report.py:*)',
    'Bash(python3 ${CLAUDE_PLUGIN_ROOT}/scripts/fetch-crash-data.py:*)',
}


def wide(granted):
    rules = re.findall(r'\bBash\b(?:\([^)]*\))?', granted)
    return [r for r in rules if (r == 'Bash' or '*' in r) and r not in NARROW]


for rule in ('Bash', 'Bash(*)', 'Bash(git:*)', 'Bash(git *)', 'Bash(git log:*)', 'Bash(git fetch origin:*)', 'Bash(python3:*)'):
    report(f'{rule} counts as wide', '' if wide(f'allowed-tools: Read, {rule}, Bash(git ls-tree:*)') == [rule] else 'not found')

for path in sorted((PLUGIN / 'commands').glob('*.md')):
    text = path.read_text(encoding='utf-8')
    granted = '\n'.join(re.findall(r'(?m)^allowed-tools:.*$', text) + re.findall(r'(?ms)^SAFE_SET = \[.*?^\]', text))
    report(f'{path.stem}: no wide masks', ', '.join(wide(granted)))
    if path.stem.startswith('crash-report') or path.stem == 'install-permissions':
        report(f'{path.stem}: the exact fetch is allowed', '' if 'Bash(git fetch origin --quiet)' in granted else 'no Bash(git fetch origin --quiet)')

sys.exit(1 if failed else 0)
