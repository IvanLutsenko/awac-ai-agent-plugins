import { expect, test } from 'claude-code/testing'

import { needsConfirm, repoDir, warnings } from '../hooks/register'

test('needsConfirm errs toward asking', async () => {
  for (const command of [
    'git push',
    'git -C /a/b push origin feature/PROJ-1',
    'bash -c "git push"',
    '( git push )',
    '/usr/bin/git push',
    'command git push',
    'env git push',
    'git -C "/a b" push',
    'git status\ngit push',
    'git -C /a \\\n  push',
    'git "push"',
    'git -P -c http.x=y --no-pager push',
    'git --git-dir=/a/.git push',
    'git -c alias.p=push p',
    'git status; git push origin x',
    'glab mr create --fill --push',
    'gh pr create --fill',
    'claude --safe-mode -p "do it"',
    'codex exec --dangerously-bypass-approvals-and-sandbox "x"',
    'git push>/dev/null',
    'git push>log 2>&1',
    'git push 2>&1',
    'git push</dev/null',
    'echo `git push`',
    'git -C $(git rev-parse --show-toplevel) push',
    'git -C "$(git rev-parse --show-toplevel)" push',
    'git -C $(git rev-parse --show-toplevel)/sub push',
    'git --git-dir=$(git rev-parse --git-dir) push',
    'git subtree push --prefix x origin b',
    'git -C /a subtree --prefix x push origin b',
    'gh repo create x --source=. --push',
    'gh repo create x --source=. "--push"',
    'gh repo new x --source=. --push',
    'gh pr new --fill',
    'codex --yolo exec x',
    // An option value is a whole shell word, quotes and spaces inside it included.
    'git -c user.name="A B" push',
    'git -C "$(dirname "$0")" push',
    'git -C "$(cd "$D" && pwd)" push',
    'git -C `git rev-parse --show-toplevel` push',
    'git -C /a\\ b push',
    'git -C "$R"/sub push',
    'git subtree --prefix="a b" push origin b',
    'git -c "alias.p=push" p',
    'git push\\',
  ]) {
    expect({ command, asks: needsConfirm(command) }).toEqual({ command, asks: true })
  }
  for (const command of [
    'git status',
    'git pushx',
    'npm push',
    'glab mr list',
    'gh pr view 1',
    'claude -p "hi"',
    'git log --grep push',
    'git commit -m "push fix"',
    'git -C /a log -- core/push/push-impl',
    'git-push-helper',
    'git log | grep -c push',
    'git stash list',
    'git subtree pull --prefix x origin b',
    'git subtree pull --prefix x origin b -m "fix push"',
    'git subtree split --prefix x -b push',
    'git -c user.name="A B" log --grep push',
    'gh repo create x --private',
    'gh repo view x',
    'git -C $(git rev-parse --show-toplevel) status',
    'git -C $(git rev-parse --show-toplevel) log -- core/push/x',
    SCREENSHOT,
  ]) {
    expect({ command, asks: needsConfirm(command) }).toEqual({ command, asks: false })
  }
})

// A read-only probe that the old words-anywhere rule took for a protected push.
const SCREENSHOT =
  'R=/tmp/review-XXXXXX.abc; P=core/push/push-impl/src/main/java/com/example/push; ' +
  'git -C $R merge-base --is-ancestor origin/feature/PROJ-1 origin/release; echo anc=$?; ' +
  "grep -n 'PushServiceImpl(' $R/$P/di/PushModule.kt; " +
  "grep -rn 'PushServiceImpl(' $R/core/push --include=*.kt | grep -v 'class '"

test('a long command does not hang the check', async () => {
  for (const option of [' --git-dir=x', ' --no-pager', ' -c a=b', ' -c -c', ' -P x', ' -C "$(a "$b")"', ' -C $(a)$(b)', ' -c "']) {
    const start = Date.now()
    expect(needsConfirm('git' + option.repeat(100) + ' log')).toBe(false)
    expect(Date.now() - start).toBeLessThan(1000)
  }
})

const FORCE = 'FORCE'
const DELETE = 'удаление веток'
const PROTECTED = 'защищённая ветка'

test('warnings mark force, deletion and protected branches', async () => {
  for (const [command, branch, marks] of [
    ['git push --force origin x', undefined, [FORCE]],
    ['git push -f origin x', undefined, [FORCE]],
    ['git push origin +x', undefined, [FORCE]],
    ['git push --force-with-lease=x origin x', undefined, [FORCE]],
    ['git push origin release', undefined, [PROTECTED]],
    ['git push', 'main', [PROTECTED]],
    ['git push --follow-tags origin feature/x', 'feature/x', []],
    ['git merge-base HEAD origin/release; rm -rf /tmp/x; git push origin feature/x', 'feature/x', []],
    // Every push of the line counts, not only the first.
    ['git push origin a; git push --force origin b', 'feature/x', [FORCE]],
    ['git push origin a && git push origin main', 'feature/x', [PROTECTED]],
    ['git push 2>&1 --force origin a', 'feature/x', [FORCE]],
    ['git push "--force" origin a', 'feature/x', [FORCE]],
    ["git push origin a; git push '-f' origin b", 'feature/x', [FORCE]],
    ['git push origin "--delete" old', 'feature/x', [DELETE]],
    ['bash -c "git push --force"', 'feature/x', [FORCE]],
    ['git push --mirror', 'feature/x', [FORCE, DELETE]],
    ['git push origin --delete old', 'feature/x', [DELETE]],
    ['git push -d origin old', 'feature/x', [DELETE]],
    ['git push --prune origin', 'feature/x', [DELETE]],
    ['git push origin :old', 'feature/x', [DELETE]],
    ['git push origin :main', 'feature/x', [DELETE, PROTECTED]],
    // A protected name is the whole branch name.
    ['git push origin feature/main-screen', 'feature/main-screen', []],
    ['git push origin feature/main', 'feature/main', []],
    ['git push', 'release-notes', []],
    ['git push origin HEAD:main', 'feature/x', [PROTECTED]],
    ['git push origin HEAD:refs/heads/master', 'feature/x', [PROTECTED]],
    ['git push origin "main"', 'feature/x', [PROTECTED]],
    ['git push origin main>/dev/null', 'feature/x', [PROTECTED]],
    ['git push origin release/1.2', 'feature/x', [PROTECTED]],
    ['git push', 'release/1.2', [PROTECTED]],
    // -f is --fill here; only the current branch is pushed.
    ['gh pr create -f', 'feature/x', []],
    ['gh pr create --base main --fill', 'feature/x', []],
    ['gh repo create x --source=. --push', 'main', [PROTECTED]],
    ['codex --yolo exec "fix -f main"', 'feature/x', []],
    // The push hides in the alias: the whole command is all there is to read.
    ['git -c alias.p=push p --force', 'feature/x', [FORCE]],
  ] as [string, string | undefined, string[]][]) {
    expect({ command, marks: warnings(command, branch) }).toEqual({ command, marks })
  }
})

test('repoDir reads git -C in every quoting', async () => {
  expect(repoDir('git -C /a/b push')).toBe('/a/b')
  expect(repoDir('git -C "/a b" push')).toBe('/a b')
  expect(repoDir("git -C '/a b' push")).toBe('/a b')
  expect(repoDir('git push')).toBeUndefined()
  expect(repoDir('git -C /x log; git -C /a/b push')).toBe('/a/b')
  expect(repoDir('R=/a/b; git -C "$R" push')).toBe('/a/b')
  expect(repoDir("R='/a b' && git -C \"${R}\" push")).toBe('/a b')
  expect(repoDir('git -C $UNSET push')).toBe('$UNSET')
  expect(repoDir('git -C /a\\ b push')).toBe('/a b')
  expect(repoDir('R=/a; git -C "$R"/sub push')).toBe('/a/sub')
  // Shown as written, never run: the branch line then says "?".
  expect(repoDir('git -C $(git rev-parse --show-toplevel) push')).toBe('$(git rev-parse --show-toplevel)')
})
