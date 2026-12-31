/**
 * Shared helpers for Obsidian Tracker MCP server.
 * Extracted for testability — used by index.ts and tests.
 */
import fs from "fs/promises";
import path from "path";
import os from "os";
import { execFile } from "child_process";
import { createHash, randomUUID } from "crypto";
import { promisify } from "util";
const execFileAsync = promisify(execFile);
export const BOARD_COLUMNS = ["Backlog", "In Progress", "Review", "Done"];
export const CONFIG_DIR = path.join(os.homedir(), ".config", "obsidian-tracker");
export const CONFIG_FILE = path.join(CONFIG_DIR, "config.json");
export const DEFAULT_CONFIG = { initialized: false };
export async function loadConfig() {
    try {
        const data = await fs.readFile(CONFIG_FILE, "utf-8");
        return { ...DEFAULT_CONFIG, ...JSON.parse(data) };
    }
    catch {
        return DEFAULT_CONFIG;
    }
}
export async function saveConfig(config) {
    await fs.mkdir(CONFIG_DIR, { recursive: true });
    await fs.writeFile(CONFIG_FILE, JSON.stringify(config, null, 2));
}
/** The shell does this for a command line, nobody does it for a path in a tool call or a config. */
export function expandHome(p) {
    return p.replace(/^~(?=\/|$)/, () => os.homedir()).replace(/\$HOME/g, () => os.homedir());
}
/** A relative path would be a folder of the server process, inside the installed plugin. */
export function fullVaultPath(given) {
    const vaultPath = expandHome(typeof given === "string" ? given : "");
    if (!path.isAbsolute(vaultPath))
        throw new Error(`vaultPath must be a full path or start with "~/", nothing was changed: "${given ?? ""}"`);
    return path.resolve(vaultPath);
}
export async function getVaultPath() {
    const vaultPath = (await loadConfig()).vaultPath || process.env.OBSIDIAN_VAULT;
    return vaultPath ? expandHome(vaultPath) : null;
}
export async function validateVaultPath(vaultPath) {
    try {
        const stat = await fs.stat(vaultPath);
        return stat.isDirectory();
    }
    catch {
        return false;
    }
}
// --- Filename helpers ---
/**
 * Make a title safe for use as an Obsidian note name and inside [[wiki-links]].
 * Obsidian forbids * " \ / < > : | ? in note names (mobile/Sync reject them);
 * # ^ [ ] | break wiki-links. Forbidden chars become spaces, whitespace is
 * collapsed, trailing dots/spaces are stripped (Windows/Sync), length capped.
 */
export function sanitizeTitle(title, maxLength = 180) {
    const cleaned = title
        .replace(/[*"\\/<>:|?#^\[\]]/g, " ")
        .replace(/\s+/g, " ")
        .trim()
        .replace(/[. ]+$/, "")
        .slice(0, maxLength)
        .trim();
    return cleaned || "untitled";
}
// --- File helpers ---
/** Content of a file, or null if there is none. Any other error propagates: unreadable is not empty. */
// A note saved on Windows ends its first line with \r\n. The tools see \n only: readNote takes \r away,
// writeFileAtomic puts it back.
// shortcut: the first line decides for the whole note; go line by line if notes with mixed endings turn up.
const hasWindowsLines = (text) => /^[^\n]*\r\n/.test(text);
export async function readNote(filePath) {
    const text = await fs.readFile(filePath, "utf-8");
    return hasWindowsLines(text) ? text.replace(/\r\n/g, "\n") : text;
}
export async function readIfExists(filePath) {
    try {
        return await readNote(filePath);
    }
    catch (err) {
        if (err?.code === "ENOENT")
            return null;
        throw err;
    }
}
async function readdirIfExists(dir) {
    try {
        return await fs.readdir(dir);
    }
    catch (err) {
        if (err?.code === "ENOENT")
            return [];
        throw err;
    }
}
/**
 * Replace a note in one step: readers see the old text or the new one, never half of it.
 * The temporary file sits next to the note (rename is atomic only within one filesystem);
 * the leading dot hides it from Obsidian.
 * shortcut: the new file keeps the mode, but not Finder tags, access lists or the creation date;
 * copy them from the old file if someone starts to use them on notes.
 */
export async function writeFileAtomic(filePath, content) {
    let target;
    try {
        target = await fs.realpath(filePath); // write through a symlink, do not replace it
    }
    catch (err) {
        if (err?.code !== "ENOENT")
            throw err;
        // Nothing to replace. "wx" also refuses a symlink whose target is missing (unmounted disk).
        return fs.writeFile(filePath, content, { flag: "wx" });
    }
    await fs.access(target, fs.constants.W_OK); // rename would replace a read-only note
    const { mode } = await fs.stat(target);
    if (hasWindowsLines(await fs.readFile(target, "utf-8")))
        content = content.replace(/\r?\n/g, "\r\n");
    const tmp = path.join(path.dirname(target), `.obsidian-tracker-${randomUUID()}.tmp`);
    try {
        await fs.writeFile(tmp, content, { flag: "wx", mode });
        await fs.chmod(tmp, mode); // the mode above is cut by umask
        await fs.rename(tmp, target);
    }
    catch (err) {
        await fs.rm(tmp, { force: true });
        throw err;
    }
}
// --- Markdown helpers ---
export async function parseMarkdown(filePath) {
    return parseMarkdownContent(await readNote(filePath));
}
/**
 * Parse frontmatter from raw string content (no file I/O).
 * Useful for testing without filesystem.
 */
export function parseMarkdownContent(content) {
    const frontmatterMatch = content.match(/^---\n([\s\S]*?)\n---(?:\n|$)/);
    let frontmatter = {};
    let body = content;
    if (frontmatterMatch) {
        const fm = frontmatterMatch[1];
        body = content.slice(frontmatterMatch[0].length);
        for (const line of fm.split("\n")) {
            const match = line.match(/^([\w-]+):\s*(.+)$/);
            if (match) {
                const [, key, value] = match;
                frontmatter[key] = value.replace(/^["']|["']$/g, "");
            }
        }
    }
    return { frontmatter, body };
}
// --- Session helpers ---
/**
 * Render one session entry appended to `Sessions/Session - <date>.md`.
 * CONTRACT: hooks/session-clear.sh writes the same structure in bash
 * (tested by tests/hooks/session_clear.bats "format contract" test) —
 * change both together or the vault gets mixed session formats.
 */
export function renderSessionEntry(opts) {
    const actionsText = opts.actions && opts.actions.length > 0
        ? opts.actions.map(a => `- ${a}`).join("\n")
        : "- No actions recorded";
    const heading = `## Session - ${opts.time} UTC${opts.duration ? ` (${opts.duration})` : ""}`;
    return `

${heading}

### Goal
${opts.goal || "No goal specified"}

### Actions
${actionsText}

### Results
${opts.results || "In progress..."}

### Next Time
${opts.nextSteps || "TBD"}

---
`;
}
// --- Board (kanban) helpers ---
export async function parseBoard(boardPath) {
    return parseBoardContent((await readIfExists(boardPath)) ?? "");
}
/**
 * Parse board content from raw string (no file I/O).
 */
export function parseBoardContent(content) {
    const columns = new Map();
    for (const col of BOARD_COLUMNS)
        columns.set(col, []);
    let currentColumn = null;
    for (const line of content.split("\n")) {
        const headerMatch = line.match(/^## (.+)$/);
        if (headerMatch) {
            const colName = headerMatch[1].trim();
            // Unknown headers end the current column — their items belong to the
            // custom section and are preserved verbatim by renderBoardContent.
            currentColumn = BOARD_COLUMNS.includes(colName) ? colName : null;
            continue;
        }
        if (currentColumn && line.match(/^- \[[ x]\] /)) {
            columns.get(currentColumn).push(line);
        }
    }
    return columns;
}
export async function writeBoard(boardPath, columns) {
    const original = (await readIfExists(boardPath)) ?? "";
    await writeFileAtomic(boardPath, renderBoardContent(original, columns));
}
/**
 * Re-render known kanban columns into an existing board, preserving everything
 * else verbatim: frontmatter, unknown columns, notes, and the
 * `%% kanban:settings %%` block written by the Obsidian Kanban plugin.
 */
export function renderBoardContent(original, columns) {
    if (!original.trim())
        return renderBoard(columns);
    const out = [];
    const seen = new Set();
    let currentColumn = null;
    let extras = [];
    const flushColumn = () => {
        if (!currentColumn)
            return;
        out.push(`## ${currentColumn}`);
        for (const item of columns.get(currentColumn) || [])
            out.push(item);
        out.push(...extras);
        out.push("");
        currentColumn = null;
        extras = [];
    };
    for (const line of original.split("\n")) {
        const header = line.match(/^## (.+)$/);
        if (header && BOARD_COLUMNS.includes(header[1].trim())) {
            flushColumn();
            currentColumn = header[1].trim();
            seen.add(currentColumn);
            continue;
        }
        if (header || line.startsWith("%% kanban:")) {
            flushColumn();
            out.push(line);
            continue;
        }
        if (currentColumn) {
            // Checkbox items are replaced by the Map; keep any other non-blank lines
            if (/^- \[[ x]\] /.test(line) || line.trim() === "")
                continue;
            extras.push(line);
            continue;
        }
        out.push(line);
    }
    flushColumn();
    for (const col of BOARD_COLUMNS) {
        if (seen.has(col))
            continue;
        out.push(`## ${col}`);
        for (const item of columns.get(col) || [])
            out.push(item);
        out.push("");
    }
    return out.join("\n");
}
export function renderBoard(columns) {
    let content = "---\nkanban-plugin: basic\n---\n";
    for (const col of BOARD_COLUMNS) {
        content += `\n## ${col}\n`;
        for (const item of columns.get(col) || []) {
            content += `${item}\n`;
        }
    }
    return content;
}
// --- Concurrency ---
const vaultLocks = new Map();
/** Operations take milliseconds; this is for a queue of many sessions or a slow disk. */
const LOCK_WAIT_MS = 30_000;
/**
 * Lock file of a vault. It lives outside the vault, where Obsidian and sync tools would see it.
 * Keyed by the real path: on macOS "Vault" and "vault" are one folder.
 */
export async function vaultLockPath(vaultPath) {
    return path.join(CONFIG_DIR, "locks", `${shortHash(await fs.realpath(vaultPath))}.lock`);
}
function shortHash(text) {
    return createHash("sha256").update(text).digest("hex").slice(0, 32);
}
/**
 * Run fn as the only writer of a vault among all MCP servers on this machine.
 * Every tool that writes goes through here. Not reentrant: fn must not call it again.
 * One lock for the vault, not one per project: a move touches two places, and moving a project
 * takes its subprojects along. Calls take milliseconds, so waiting costs little.
 * shortcut: only this server takes the lock — edits by hand in Obsidian, other programs and
 * hooks/session-clear.sh (it only appends) do not; revisit if their edits start to get lost.
 */
export async function withVaultLock(vaultPath, fn, waitMs = LOCK_WAIT_MS) {
    const lockPath = await vaultLockPath(vaultPath);
    const run = async () => {
        const token = await acquireLock(lockPath, waitMs);
        try {
            return await fn();
        }
        finally {
            await releaseLock(lockPath, token);
        }
    };
    // Calls of this process queue in memory; only the first one competes for the file.
    // shortcut: each waits its own time, so with a hung holder n calls fail one after another;
    // give them a common limit if that ever happens.
    const prev = vaultLocks.get(lockPath) ?? Promise.resolve();
    const next = prev.then(run, run);
    vaultLocks.set(lockPath, next.then(() => undefined, () => undefined));
    return next;
}
async function acquireLock(lockPath, waitMs) {
    await fs.mkdir(path.dirname(lockPath), { recursive: true });
    const token = newToken();
    // Pauses are added up instead of reading the clock: a Mac asleep has not waited
    for (let waited = 0, last = false;;) {
        if (await createExclusive(lockPath, token))
            return token;
        if (last) {
            throw new Error(`The vault is locked by another obsidian-tracker process, nothing was changed. Lock file: ${lockPath}`);
        }
        last = waited > waitMs;
        await removeIfAbandoned(lockPath, last);
        const pause = 10 + Math.random() * 20;
        await new Promise(resolve => setTimeout(resolve, pause));
        waited += pause;
    }
}
async function releaseLock(lockPath, token) {
    try {
        // Not ours only if someone deleted the file by hand and another process locked the vault since
        if ((await readIfExists(lockPath)) === token)
            await fs.rm(lockPath, { force: true });
    }
    catch (err) {
        // The work is done; failing the call would make the caller repeat it. Freed when this process ends.
        console.error(`obsidian-tracker: cannot release ${lockPath}:`, err);
    }
}
/** Content of a lock file: who holds it, and a mark that no other lock ever has. */
function newToken() {
    return `${process.pid}\n${randomUUID()}`;
}
/** Create a file that must not exist. It appears with its content at once, never empty. */
async function createExclusive(filePath, content) {
    const tmp = `${filePath}.${randomUUID()}.tmp`;
    try {
        await fs.writeFile(tmp, content);
        await fs.link(tmp, filePath);
        return true;
    }
    catch (err) {
        if (err?.code === "EEXIST")
            return false;
        throw err;
    }
    finally {
        await fs.rm(tmp, { force: true });
    }
}
/**
 * A lock is abandoned when its process is gone. Age alone proves nothing: a Mac that slept
 * in the middle of a call makes every lock look old, and its holder goes on after the wake-up.
 */
async function removeIfAbandoned(lockPath, checkPidReuse) {
    const held = await readIfExists(lockPath);
    if (held === null)
        return;
    const pid = parseInt(held, 10); // NaN: the content was lost in a power failure
    if (pid > 0 && isRunning(pid) && !(checkPidReuse && (await startedAfterLock(pid, lockPath))))
        return;
    await removeLock(lockPath, held, checkPidReuse);
}
function isRunning(pid) {
    try {
        process.kill(pid, 0);
        return true;
    }
    catch (err) {
        return err?.code !== "ESRCH";
    }
}
/** After a restart the pid of a dead holder can belong to another program. */
async function startedAfterLock(pid, lockPath) {
    try {
        const { mtimeMs } = await fs.stat(lockPath);
        const { stdout } = await execFileAsync("ps", ["-o", "lstart=", "-p", String(pid)], { env: { ...process.env, LC_ALL: "C" } });
        return Date.parse(stdout.trim()) > mtimeMs + 2000; // ps gives whole seconds
    }
    catch {
        return false; // unknown: the caller reports the vault as locked and names the file
    }
}
/** Only one process at a time may remove a lock with this content. */
export function takeoverGuard(lockPath, held) {
    return `${lockPath}.${shortHash(held)}`;
}
/**
 * Remove a lock whose content was seen as abandoned. Two waiters can see the same one, and the
 * slower must not remove the lock that the faster has taken since. So the content is compared
 * again under a guard file. The guard is a lock too: left by a dead process, it goes the same way.
 */
export async function removeLock(lockPath, held, checkPidReuse = false) {
    const guard = takeoverGuard(lockPath, held);
    if (!(await createExclusive(guard, newToken())))
        return removeIfAbandoned(guard, checkPidReuse);
    try {
        if ((await readIfExists(lockPath)) === held)
            await fs.rm(lockPath, { force: true });
    }
    finally {
        await fs.rm(guard, { force: true });
    }
}
/** Task ids are zero-padded to 3 digits in filenames/links (like DEC-NNN). */
export function formatTaskId(id) {
    return String(id).padStart(3, "0");
}
/** Matches a task file for the id in both padded and legacy unpadded form. */
export function taskFileRegex(id) {
    return new RegExp(`^TASK-0*${id} `);
}
/** Matches a board wiki-link for the id in both padded and legacy unpadded form. */
export function taskLinkRegex(id) {
    return new RegExp(`\\[\\[TASK-0*${id}\\s*-`);
}
export async function getNextTaskId(projectPath) {
    const ids = (await readdirIfExists(projectPath))
        .map(f => f.match(/^TASK-(\d+)/))
        .filter((m) => m !== null)
        .map(m => parseInt(m[1], 10));
    return ids.length > 0 ? Math.max(...ids) + 1 : 1;
}
export async function getNextDecisionId(projectPath) {
    const ids = (await readdirIfExists(path.join(projectPath, "Decisions")))
        .map(f => f.match(/^DEC-(\d+)/))
        .filter((m) => m !== null)
        .map(m => parseInt(m[1], 10));
    return ids.length > 0 ? Math.max(...ids) + 1 : 1;
}
/** A property is one line: the rest of a longer text would be read as more properties. */
export const oneLine = (value) => String(value ?? "").replace(/\s*\n\s*/g, " ");
/** Returns false, with the note unchanged, when the note has no properties. */
export async function updateTaskFrontmatter(taskPath, updates) {
    let content = await readNote(taskPath);
    const fmMatch = content.match(/^---\n([\s\S]*?)\n---/);
    if (fmMatch) {
        let fm = fmMatch[1];
        for (const [key, text] of Object.entries(updates)) {
            const value = oneLine(text);
            const regex = new RegExp(`^${key}:.*$`, "m");
            if (regex.test(fm)) {
                fm = fm.replace(regex, () => `${key}: ${value}`); // a function: "$&" in the value stays text
            }
            else {
                fm += `\n${key}: ${value}`;
            }
        }
        content = `---\n${fm}\n---` + content.slice(fmMatch[0].length);
        await writeFileAtomic(taskPath, content);
    }
    return fmMatch !== null;
}
/**
 * Recursively list all .md files under root (absolute paths).
 * Skips dot-directories (.obsidian, .trash, …).
 */
export async function walkMarkdownFiles(root) {
    const results = [];
    let entries;
    try {
        entries = await fs.readdir(root, { withFileTypes: true });
    }
    catch {
        return results;
    }
    for (const entry of entries) {
        if (entry.name.startsWith("."))
            continue;
        const entryPath = path.join(root, entry.name);
        if (entry.isDirectory()) {
            results.push(...(await walkMarkdownFiles(entryPath)));
        }
        else if (entry.name.endsWith(".md")) {
            results.push(entryPath);
        }
    }
    return results;
}
// --- Path helpers ---
export function getProjectPath(vaultPath, name) {
    return path.join(vaultPath, name);
}
export async function requireVault() {
    const vaultPath = await getVaultPath();
    if (!vaultPath) {
        throw new Error("Obsidian Tracker not initialized. Please run initVault first.");
    }
    const isValid = await validateVaultPath(vaultPath);
    if (!isValid) {
        throw new Error(`Vault path "${vaultPath}" does not exist or is not a directory.`);
    }
    return vaultPath;
}
