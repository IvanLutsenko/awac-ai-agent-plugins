import type { EngineInterface, Register } from 'claude-code'

const PUSH = 'Пушить'
const MAX_SHOWN = 2000

// git, its global options (-C <path>, -c <k=v>, --git-dir=…, -P), then push as
// the subcommand: `push` as a path segment (core/push/…) or a word in a grep
// pattern or a commit message is not a push. The shape stays wide: bash -c,
// subshells, /usr/bin/git, env prefixes, git subtree push, a push on a later
// line, after a backslash-newline or right before a redirect. An option's value
// is one shell word: quotes, $(…), `…` and "\ " in it may hold spaces.
// GIT_PUSH group 1: global options, group 2: the push's own arguments up to the
// end of its command.
// shortcut: $(…) in a value nests one level deep; go deeper if one shows up.
// Mirror: ~/.claude/hooks/bash-footgun-guard.sh (PreToolUse deny); keep in step.
const VALUE = /(?:\$?"[^"]*"|\$?'[^']*'|`[^`]*`|\$\((?:[^()]|\([^()]*\))*\)|\\.|(?!\$[("'])[^\s"'`\\])+/.source
// Each option must match in one way only: two ways double the work per option, and a
// long command would hang the session.
const OPTIONS = `(?:\\s+(?:-C|-c|-P|--prefix|--git-dir|--work-tree|--namespace)\\s+(?!-)${VALUE}|\\s+-[\\w-]+(?:=(?:${VALUE})?)?)*`
const GIT_PUSH = new RegExp(
  `(?:^|[^\\w.-])git(${OPTIONS})\\s+(?:subtree${OPTIONS}\\s+)?` +
    /["']?push(?=$|[\s;&|)"'<>`])((?:[<>]&|&>|[^;&|\n])*)/.source,
)
const EVERY_GIT_PUSH = new RegExp(GIT_PUSH, 'g')
const INLINE_ALIAS = /(?:^|[^\w.-])git\s(?:[^;&|\n]*\s)?-c\s*["']?alias\./

const FORCE = /(?:^|\s)["']?(?:--force|--force-with-lease|--mirror|-[a-zA-Z]*f[a-zA-Z]*)(?=$|[\s=;)"'<>`])|\s["']?\+\S/
const DELETE = /(?:^|\s)["']?(?:--delete|--mirror|--prune|-[a-zA-Z]*d[a-zA-Z]*)(?=$|[\s=;)"'<>`])|\s["']?\+?:[^\s:]/
// The whole branch name, not a word in it: feature/main-screen is not main.
const PROTECTED =
  /(?:^|[\s:+"'`])(?:refs\/heads\/)?(?:main|master|release(?:\/[^\s:;)"'<>`]*)?)(?=$|[\s:;)"'<>`])/

const unfold = (command: string) => command.replace(/\\(?:\n|$)/g, ' ')

// Also a push hidden in an alias (`git -c alias.p=push p`), the tools that push
// on their own, and child agents started with their guards off.
export function needsConfirm(command: string): boolean {
  const c = unfold(command)
  return (
    GIT_PUSH.test(c) ||
    INLINE_ALIAS.test(c) ||
    /\bglab\b[^\n]*--push\b/.test(c) ||
    /\bgh\s+pr\s+(create|new)\b/.test(c) ||
    /\bgh\s+repo\s+(create|new)\b[^\n]*--push\b/.test(c) ||
    /\b(claude|codex|pi)\b[^\n]*--(safe-mode|bare|yolo|dangerously-[\w-]+)/.test(c)
  )
}

// Only the arguments of the pushes themselves: `merge-base origin/release` or
// `rm -rf` in a neighbouring command is neither a protected branch nor a force,
// and gh and glab push the current branch, whatever their own flags say. An
// alias can hide anything, so there the whole command is read.
export function warnings(command: string, branch?: string): string[] {
  const c = unfold(command)
  const args = INLINE_ALIAS.test(c) ? [c] : [...c.matchAll(EVERY_GIT_PUSH)].map(m => m[2] ?? '')
  const marks: string[] = []
  if (args.some(a => FORCE.test(a))) marks.push('FORCE')
  if (args.some(a => DELETE.test(a))) marks.push('удаление веток')
  if ([...args, branch ?? ''].some(a => PROTECTED.test(a))) marks.push('защищённая ветка')
  return marks
}

// Where the push runs: the -C path of the push itself, with $VAR / ${VAR} taken
// from a VAR=value earlier in the same command; else the session's directory.
// shortcut: an exported VAR, $(…) or ~ stays as written and the branch line shows "?".
export function repoDir(command: string): string | undefined {
  const c = unfold(command)
  const word = c.match(GIT_PUSH)?.[1].match(new RegExp(`-C\\s+(${VALUE})`))?.[1]
  const dir = word?.replace(/["']/g, '').replace(/\\(.)/g, '$1')
  return dir?.replace(/\$\{?(\w+)\}?/g, (raw, name: string) => {
    const a = c.match(new RegExp(`(?:^|[\\s;&(])${name}=(?:"([^"]*)"|'([^']*)'|([^\\s;&|]*))`))
    return a === null ? raw : (a[1] ?? a[2] ?? a[3])
  })
}

async function git($: EngineInterface, cwd: string, ...args: string[]): Promise<string | undefined> {
  try {
    const run = await $.process.run(['git', ...args], { cwd, timeoutMs: 3000 })
    return run.exitCode === 0 ? run.stdout.trim() : undefined
  } catch {
    return undefined
  }
}

async function question($: EngineInterface, command: string): Promise<string> {
  const cwd = repoDir(command) ?? (await $.session.cwd())
  const branch = await git($, cwd, 'rev-parse', '--abbrev-ref', 'HEAD')
  const upstream = await git($, cwd, 'rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}')
  const ahead = upstream === undefined ? undefined : await git($, cwd, 'rev-list', '--count', '@{u}..HEAD')
  const marks = warnings(command, branch)

  return [
    'Пушу?',
    command,
    '',
    `Репо: ${cwd}`,
    `Ветка: ${branch ?? '?'} → ${upstream ?? 'нет upstream'}${ahead === undefined ? '' : ` (коммитов впереди: ${ahead})`}`,
    ...(marks.length > 0 ? [`ВНИМАНИЕ: ${marks.join(' · ')}`] : []),
  ].join('\n')
}

// Where a confirmed call's id is left for the PreToolUse guard, one file per call,
// under the person's home: a shared /tmp lets another local user plant or block marks.
// Mirror: CONFIRMED_DIR in ~/.claude/hooks/bash-footgun-guard.sh; keep in step.
async function confirmedDir($: EngineInterface): Promise<string> {
  const home = (await $.process.run(['printenv', 'HOME'], { timeoutMs: 3000 })).stdout.trim()
  if (home === '') throw new Error('HOME is not set')
  return `${home}/.claude/push-gate`
}

// The mod asks in tool.call and, on the click, leaves the call's tool_use_id in
// confirmedDir and lets the call go on as the Bash tool's own. The PreToolUse
// guard that denies every push lets one through only if its id is there, and
// removes it. The mark is not a secret: a sibling call can read an id from the
// transcript and plant it, but that call still meets this dialog while the mod is
// loaded. A mod cannot lift a settings hook's deny itself: in Claude Code 2.1.340
// the managed tier passes tool.check and classic.PreToolUse past user mods, and
// $.process.run refuses to repeat a Bash call that is not allowed.
export const register: Register = on => {
  on('tool.call', { tool: 'Bash' }, async ($, e, next) => {
    if (!needsConfirm(e.command)) return next(e)
    if (e.command.length > MAX_SHOWN) {
      return { deny: `push-gate: the command is longer than ${MAX_SHOWN} characters and cannot be shown whole; split it.` }
    }
    const id = e.tool_use_id
    if (id === undefined || !/^[\w-]+$/.test(id)) return { deny: 'push-gate: this call has no id to confirm it by; push refused.' }

    const answer = await $.ui.ask(await question($, e.command), { options: [PUSH, 'Отмена'], header: 'push-gate' })
    if (answer !== PUSH) return { deny: 'The person declined this push in the push-gate dialog.' }

    const mark = `${await confirmedDir($)}/${id}`
    await $.fs.write(mark, '')
    try {
      return await next(e)
    } finally {
      // The guard removes it as it lets the call through; this covers a call refused before that.
      await $.fs.remove(mark).catch(() => undefined)
    }
  }).catch(($, e, next) => ({
    // Never next(e) again: a push that ran, then failed, must not run twice.
    deny: next.called
      ? `push-gate: the confirmed push failed; it may have run (${next.error.kind}: ${next.error.message ?? 'no message'}).`
      : `push-gate could not ask the person; push refused (${next.error.kind}: ${next.error.message ?? 'no message'}).`,
  }))
}
