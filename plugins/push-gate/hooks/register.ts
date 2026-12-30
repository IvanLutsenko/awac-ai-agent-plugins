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
// end of its command; a separator in quotes or $(…) does not end it.
// shortcut: $(…) in a value nests one level deep; go deeper if one shows up.
// Mirror: ~/.claude/hooks/bash-footgun-guard.sh (PreToolUse deny); keep in step.
const VALUE =
  /(?:\$?"(?:\\[^]|[^"\\])*"|\$'(?:\\[^]|[^'\\])*'|'[^']*'|`[^`]*`|\$\((?:[^()]|\([^()]*\))*\)|\\.|(?!\$[("'])[^\s"'`\\;&|<>()])+/
    .source
// `valued` options take the next word. Each option must match in one way only: two
// ways double the work per option, and a long command would hang the session.
const options = (valued: string) => `(?:\\s+(?:${valued})\\s+(?!-)${VALUE}|\\s+-(?:${VALUE})?)*`
const GLOBAL = options('-C|-c|--git-dir|--work-tree|--namespace|--config-env|--attr-source')
const SUBTREE = options('-P|--prefix|-b|--branch|-m|--message|--annotate|--onto')
const GIT_PUSH = new RegExp(
  `(?:^|[^\\w.-])git(${GLOBAL})\\s+(?:subtree${SUBTREE}\\s+)?` +
    /["']?push(?=$|[\s;&|)"'<>`])/.source +
    // A quote opens a word only at its start, with text after it: in bash -c "git push x "; it closes one.
    /((?:(?<=[\s=:])(?:"(?![\s;&|)<>])(?:\\.|[^"\\\n])*"|'(?![\s;&|)<>])[^'\n]*'|`[^`\n]*`)|\$\((?:[^()\n]|\([^()\n]*\))*\)|[<>]&|&>|[^;&|\n])*)/.source,
)
const EVERY_GIT_PUSH = new RegExp(GIT_PUSH, 'g')
const INLINE_ALIAS = new RegExp(`(?:^|[^\\w.-])git${GLOBAL}\\s+(?:-c\\s+|--config-env[\\s=]+)["']?alias\\.`)

const FORCE = /(?:^|\s)["']?(?:--force|--force-with-lease|--mirror|-[a-zA-Z]*f[a-zA-Z]*)(?=$|[\s=;)"'<>`])|\s["']?\+\S/
const DELETE = /(?:^|\s)["']?(?:--delete|--mirror|--prune|-[a-zA-Z]*d[a-zA-Z]*)(?=$|[\s=;)"'<>`])|\s["']?\+?:[^\s:]/
// The whole branch name, not a word in it: feature/main-screen is not main.
const PROTECTED =
  /(?:^|[\s:+"'`])(?:(?:refs\/)?heads\/)?(?:main|master|release(?:\/[^\s:;)"'<>`]*)?)(?=$|[\s:;)"'<>`])/

const unfold = (command: string) => command.replace(/\\(?:\n|$)/g, ' ')

// Inside bash -c "..." the quotes, $(…) and `…` of the command are escaped once more
// (git -C \"/a b\", git -C \$(pwd)): the command is read both ways.
function readings(c: string): string[] {
  const inner = c.replace(/\\(["$`])/g, '$1')
  return inner === c ? [c] : [c, inner]
}

const pushes = (c: string) => readings(c).flatMap(r => [...r.matchAll(EVERY_GIT_PUSH)])
const hasAlias = (c: string) => readings(c).some(r => INLINE_ALIAS.test(r))

// Also a push hidden in an alias (`git -c alias.p=push p`), the tools that push
// on their own, and child agents started with their guards off.
export function needsConfirm(command: string): boolean {
  const c = unfold(command)
  // Lines do not count here: the flag may follow a description or a prompt of many lines.
  const has = (tool: RegExp, flag: RegExp) => {
    const at = c.search(tool)
    return at >= 0 && flag.test(c.slice(at))
  }
  return (
    pushes(c).length > 0 ||
    hasAlias(c) ||
    has(/\bglab\b/, /--push\b/) ||
    /\bgh\s+pr\s+(create|new)\b/.test(c) ||
    has(/\bgh\s+repo\s+(create|new)\b/, /--push\b/) ||
    has(/\b(claude|codex|pi)\b/, /--(safe-mode|yolo|dangerously-[\w-]+)/) ||
    /\b(claude|codex|pi)\b[^\n]*--bare\b/.test(c) // git has a --bare too
  )
}

// Only the arguments of the pushes themselves: `merge-base origin/release` or
// `rm -rf` in a neighbouring command is neither a protected branch nor a force,
// and gh and glab push the current branch, whatever their own flags say. An
// alias can hide anything, so there the whole command is read.
export function warnings(command: string, branch?: string): string[] {
  const c = unfold(command)
  const args = hasAlias(c) ? [c] : pushes(c).map(m => m[2] ?? '')
  const marks: string[] = []
  if (args.some(a => FORCE.test(a))) marks.push('FORCE')
  if (args.some(a => DELETE.test(a))) marks.push('удаление веток')
  if ([...args, branch ?? ''].some(a => PROTECTED.test(a))) marks.push('защищённая ветка')
  // Whether a cd still holds at the push takes a shell to tell (a subshell, a condition,
  // a word in a commit message), so the dialog keeps the session's repository and says so.
  const first = pushes(c)[0]
  const before = (first?.input ?? c).slice(0, first?.index)
  if (/(?:^|[;&|({\n]|\s-\w*c\s+["']|\b(?:then|else|do)\s)\s*(?:cd|pushd)(?:\s|$)|\bGIT_DIR=/.test(before) && !repoDir(command)?.startsWith('/')) {
    marks.push('перед push есть cd, репо и ветка могут быть другими')
  }
  return marks
}

// Where the push runs: the -C or --git-dir of the push itself, with $VAR / ${VAR}
// taken from a VAR=value earlier in the same command; else the session's directory.
// A cd is not followed, `warnings` tells about it.
// shortcut: an exported VAR, $(…) or ~ stays as written and the branch line says it is unknown.
export function repoDir(command: string): string | undefined {
  const c = unfold(command)
  const word = pushes(c)[0]?.[1]?.match(new RegExp(`(?:-C\\s+|--git-dir[=\\s]\\s*)(${VALUE})`))?.[1]
  const dir = word?.replace(/\\(.)|["']/g, '$1')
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

export function branchLine(branch?: string, upstream?: string, ahead?: string): string {
  if (branch === undefined) return 'Ветка: не удалось определить, проверь сам'
  return `Ветка: ${branch} → ${upstream ?? 'нет upstream'}${ahead === undefined ? '' : ` (коммитов впереди: ${ahead})`}`
}

async function question($: EngineInterface, command: string): Promise<string> {
  const home = await $.session.cwd()
  const dir = repoDir(command) ?? home
  const cwd = /^[\w.-]/.test(dir) ? `${home}/${dir}` : dir
  const branch = await git($, cwd, 'rev-parse', '--abbrev-ref', 'HEAD')
  const upstream = await git($, cwd, 'rev-parse', '--abbrev-ref', '--symbolic-full-name', '@{u}')
  const ahead = upstream === undefined ? undefined : await git($, cwd, 'rev-list', '--count', '@{u}..HEAD')
  const marks = warnings(command, branch)

  return [
    'Пушу?',
    command,
    '',
    `Репо: ${cwd}`,
    branchLine(branch, upstream, ahead),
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
