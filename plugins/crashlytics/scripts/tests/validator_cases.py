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


BEFORE = '**Before:**\n\n```java\n{}\n```\n\n'
AFTER = '**After:**\n\n```java\n{}\n```'
CODE = 'card.getNumber();'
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
    ('empty Before and After', fix(BEFORE.format('') + AFTER.format('  ')), [], 'false', '12/14', ['Fix before', 'Fix after'], []),
    ('empty Before only', fix(BEFORE.format('') + AFTER.format(CODE)), [], 'false', '13/14', ['Fix before'], []),
    ('empty Before, prose after the block', fix(BEFORE.format('') + 'The card is read here.\n\n' + AFTER.format(CODE)),
     [], 'false', '13/14', ['Fix before'], []),
    ('plain labels, empty After', fix('Before:\n```java\n' + CODE + '\n```\n\nAfter:\n```java\n```'), [], 'false', '13/14', ['Fix after'], []),
    ('plain labels', fix('Before:\n```java\n' + CODE + '\n```\n\nAfter:\n```java\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('one block, comment labels', fix('```java\n// Before:\n' + CODE + '\n\n// After:\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('one block, nothing under Before', fix('```java\n// Before:\n\n// After:\n' + CODE + '\n```'), [], 'false', '13/14', ['Fix before'], []),
    ('labels at the line end', fix('Current code (before):\n```java\n' + CODE + '\n```\n\nFixed code (after):\n```java\n' + CODE + '\n```'),
     [], 'true', '14/14', [], []),
    ('numbered labels', fix('1. Before:\n```java\n' + CODE + '\n```\n\n2. After:\n```java\n' + CODE + '\n```'), [], 'true', '14/14', [], []),
    ('code on the comment label line', fix('```kotlin\n// Before: card.number\n// After: card?.number\n```'), [], 'true', '14/14', [], []),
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

# Read-only means exact commands: a trailing mask on these lets a flag write a file,
# run a program or delete a branch (git log --output=, git fetch --upload-pack=, git branch -D).
# git ls-tree has no such option.
MASK = re.compile(r'Bash\((?:git (?!ls-tree)[\w-]+(?: --\w+)?|python3|curl|firebase \*|mkdir|touch)(?::| )\*\)')
for path in sorted((PLUGIN / 'commands').glob('*.md')):
    text = path.read_text(encoding='utf-8')
    granted = re.findall(r'(?m)^allowed-tools:.*$', text) + re.findall(r'(?ms)^SAFE_SET = \[.*?^\]', text)
    found = [m for part in granted for m in MASK.findall(part)]
    report(f'{path.stem}: no wide masks', ', '.join(found))
    if path.stem.startswith('crash-report') or path.stem == 'install-permissions':
        fetch = any('Bash(git fetch origin --quiet)' in part for part in granted)
        report(f'{path.stem}: the exact fetch is allowed', '' if fetch else 'no Bash(git fetch origin --quiet)')

sys.exit(1 if failed else 0)
