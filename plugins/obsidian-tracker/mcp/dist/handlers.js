/**
 * Tool handlers for the Obsidian Tracker MCP server.
 * Extracted from index.ts so each handler is directly testable:
 * every handler takes an explicit vaultPath instead of reading global config.
 */
import fs from "fs/promises";
import path from "path";
import { BOARD_COLUMNS, validateVaultPath, parseMarkdown, parseMarkdownContent, parseBoard, writeBoard, getNextTaskId, getNextDecisionId, updateTaskFrontmatter, oneLine, readNote, getProjectPath, sanitizeTitle, walkMarkdownFiles, formatTaskId, taskFileRegex, taskLinkRegex, withVaultLock, readIfExists, writeFileAtomic, renderSessionEntry, } from "./helpers.js";
/** Join a caller-supplied name onto base. Refuses base itself ("", ".") and anything above it ("../x"). */
function resolveInside(base, name) {
    // resolve drops a slash at the end: "link/" would mean the folder behind the symlink, not the link
    const target = path.resolve(path.join(base, name));
    if (!target.startsWith(path.resolve(base) + path.sep)) {
        throw new Error(`"${name}" points outside "${base}"`);
    }
    return target;
}
async function resolveProjectPath(vaultPath, name) {
    // 1. Exact path (handles "project" and "parent/subproject")
    const exactPath = resolveInside(vaultPath, name);
    if (await validateVaultPath(exactPath))
        return exactPath;
    // 2. Recursive search by short name
    const matches = [];
    await findProjectByName(vaultPath, name, matches);
    if (matches.length === 1)
        return matches[0];
    if (matches.length > 1) {
        const names = matches.map(p => path.relative(vaultPath, p));
        throw new Error(`Ambiguous project name "${name}". Matches: ${names.join(", ")}`);
    }
    throw new Error(`Project "${name}" not found`);
}
/**
 * Tool that writes into the vault: runs alone among all servers. It must not call another such tool.
 * The existing project named in args[nameArg] is resolved before the wait and compared after it:
 * if it was moved meanwhile, the short name can lead to another project.
 */
function writer(handler, nameArg) {
    return async (vaultPath, args) => {
        const name = nameArg && args?.[nameArg];
        const find = async () => (name ? resolveProjectPath(vaultPath, name) : null);
        const asked = await find();
        return withVaultLock(vaultPath, async () => {
            if ((await find()) !== asked) {
                throw new Error(`Project "${name}" was moved by another call, nothing was changed`);
            }
            return handler(vaultPath, args);
        });
    };
}
const projectWriter = (handler) => writer(handler, "project");
const PROJECT_FILES = ["!Project Dashboard.md", "README.md", "Board.md"];
// Lookups by name skip these folders, so a project must not be put there
const SKIPPED_FOLDER = /^(\..*|_archive|Sessions)$/;
const RESERVED_NAME = new RegExp(SKIPPED_FOLDER, "i"); // "_Archive" is the same folder on macOS
const inArchive = (relative) => /^_archive([\\/]|$)/i.test(relative);
/** An existing folder of the vault, not reached through a symlink that leads out of it. */
async function isInsideVault(vaultPath, dir) {
    if (!(await validateVaultPath(dir)))
        return false;
    const [root, real] = await Promise.all([fs.realpath(vaultPath), fs.realpath(dir)]);
    return real === root || real.startsWith(root + path.sep);
}
/** The caller can spell a name in another letter case or Unicode form than the disk has it. */
async function nameOnDisk(dir) {
    return path.basename((await fs.lstat(dir)).isSymbolicLink() ? dir : await fs.realpath(dir));
}
async function hasProjectFile(dir) {
    for (const file of PROJECT_FILES) {
        try {
            await fs.lstat(path.join(dir, file));
            return true;
        }
        catch (err) {
            if (err?.code !== "ENOENT")
                throw err;
        }
    }
    return false;
}
/** A project is a folder with a dashboard, README or board. Moving and deleting are for projects of the vault only. */
async function requireProject(vaultPath, dir) {
    if (!(await isInsideVault(vaultPath, path.dirname(dir))))
        throw new Error(`"${dir}" is outside the vault. Nothing was changed.`);
    if (await hasProjectFile(dir))
        return;
    throw new Error(`"${dir}" is not a project: it has no ${PROJECT_FILES.join(", ")}. Nothing was changed.`);
}
/** Subprojects of two parents can share a name, and the archive is flat: the second one gets this name. */
const archivedName = (from) => `${path.basename(from)} (${path.dirname(from).split(/[\\/]/).join(" - ")})`;
async function findProjectByName(dir, name, matches) {
    try {
        const entries = await fs.readdir(dir, { withFileTypes: true });
        for (const entry of entries) {
            if (!entry.isDirectory() || SKIPPED_FOLDER.test(entry.name))
                continue;
            const entryPath = path.join(dir, entry.name);
            if (entry.name === name) {
                // Verify it's a project (has Board.md, Dashboard, or README)
                for (const marker of PROJECT_FILES) {
                    try {
                        await fs.stat(path.join(entryPath, marker));
                        matches.push(entryPath);
                        break;
                    }
                    catch { }
                }
            }
            await findProjectByName(entryPath, name, matches);
        }
    }
    catch { }
}
// addBug writes this line. Only a note without it, changed by hand, is searched for the label anywhere.
const BUG_STATUS = /^- \*\*Status:\*\* (.*)$/m;
const isClosedBug = (content) => content.match(BUG_STATUS)?.[1].startsWith("Closed") ?? content.includes("**Status:** Closed");
// In the properties only: the text can hold the same line
const ACTIVE_DECISION = /^(---\n(?:(?!---\n).*\n)*?status:[ \t]*)(["']?)Active\2[ \t]*\n/;
/** Put a section before a heading, or at the end of a note that has no such heading. */
function addSection(content, section, before) {
    const at = content.search(new RegExp(`^${before}\\b`, "m"));
    return at === -1 ? `${content.trimEnd()}\n\n${section}\n` : `${content.slice(0, at)}${section}\n\n${content.slice(at)}`;
}
// Проект, который не удалось прочитать. Возвращаем заглушку вместо того чтобы
// молча выкинуть его из списка: пустой список неотличим от «проектов нет».
function unreadableProject(name, projectPath, archived, err) {
    return {
        name,
        status: "Unreadable",
        description: "",
        bugs: 0,
        tasks: 0,
        archived,
        path: projectPath,
        error: err?.code ? String(err.code) : String(err?.message ?? err),
    };
}
async function scanProject(projectPath, name, archived) {
    const dashboardPath = path.join(projectPath, "!Project Dashboard.md");
    let frontmatter = {};
    try {
        const parsed = await parseMarkdown(dashboardPath);
        frontmatter = parsed.frontmatter;
    }
    catch (err) {
        // Отсутствие дашборда — штатная ситуация. Любая другая ошибка (нет прав,
        // файл выгружен в облако и лежит dataless) означает, что о проекте ничего
        // не известно, а не что его нет. Пробрасываем наверх.
        if (err?.code !== "ENOENT")
            throw err;
        // A README in .trash or Sessions does not make a project of it
        if (SKIPPED_FOLDER.test(name) || !(await hasProjectFile(projectPath)))
            return null;
    }
    const files = await fs.readdir(projectPath);
    const bugFiles = files.filter(f => f.startsWith("BUG -") && f.endsWith(".md"));
    const taskCount = files.filter(f => /^TASK-\d+/.test(f)).length;
    let openBugs = 0;
    for (const bf of bugFiles) {
        try {
            const bugContent = await readNote(path.join(projectPath, bf));
            if (!isClosedBug(bugContent))
                openBugs++;
        }
        catch {
            openBugs++;
        }
    }
    // Scan subdirectories for subprojects
    const subprojects = [];
    const entries = await fs.readdir(projectPath, { withFileTypes: true });
    for (const sub of entries) {
        if (sub.isDirectory() && !SKIPPED_FOLDER.test(sub.name)) {
            const subPath = path.join(projectPath, sub.name);
            try {
                const subProject = await scanProject(subPath, sub.name, archived);
                if (subProject)
                    subprojects.push(subProject);
            }
            catch (err) {
                subprojects.push(unreadableProject(sub.name, subPath, archived, err));
            }
        }
    }
    return {
        name,
        status: frontmatter.status || (archived ? "Archived" : "Unknown"),
        description: frontmatter.description || "",
        bugs: openBugs,
        tasks: taskCount,
        archived,
        path: projectPath,
        ...(frontmatter.localPath ? { localPath: frontmatter.localPath } : {}),
        ...(subprojects.length > 0 ? { subprojects } : {}),
    };
}
// --- Handlers ---
export async function listProjects(vaultPath, args) {
    const includeArchived = args?.includeArchived ?? false;
    const entries = await fs.readdir(vaultPath, { withFileTypes: true });
    const projects = [];
    for (const entry of entries) {
        if (entry.isDirectory() && !inArchive(entry.name)) {
            const projectPath = path.join(vaultPath, entry.name);
            try {
                const project = await scanProject(projectPath, entry.name, false);
                if (project)
                    projects.push(project);
            }
            catch (err) {
                projects.push(unreadableProject(entry.name, projectPath, false, err));
            }
        }
    }
    if (includeArchived) {
        const archivePath = path.join(vaultPath, "_archive");
        try {
            const archiveEntries = await fs.readdir(archivePath, { withFileTypes: true });
            for (const entry of archiveEntries) {
                if (entry.isDirectory()) {
                    const archivedPath = path.join(archivePath, entry.name);
                    try {
                        const project = await scanProject(archivedPath, entry.name, true);
                        if (project)
                            projects.push(project);
                    }
                    catch (err) {
                        projects.push(unreadableProject(entry.name, archivedPath, true, err));
                    }
                }
            }
        }
        catch {
            // No _archive directory
        }
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({ projects }, null, 2),
            }],
    };
}
export async function getProject(vaultPath, args) {
    if (!args)
        throw new Error("Missing arguments");
    const projectName = args.name;
    const projectPath = await resolveProjectPath(vaultPath, projectName);
    const dashboardPath = path.join(projectPath, "!Project Dashboard.md");
    let frontmatter = {};
    let body = "";
    try {
        const parsed = await parseMarkdown(dashboardPath);
        frontmatter = parsed.frontmatter;
        body = parsed.body;
    }
    catch {
        body = "No dashboard found";
    }
    let bugs = [];
    try {
        const allFiles = (await fs.readdir(projectPath)).filter(f => f.startsWith("BUG -") && f.endsWith(".md"));
        for (const bf of allFiles) {
            const title = bf.replace("BUG - ", "").replace(/\.md$/, "");
            try {
                const bugContent = await readNote(path.join(projectPath, bf));
                const isClosed = isClosedBug(bugContent);
                const priorityMatch = bugContent.match(/\*\*Priority:\*\* (\w+)/);
                bugs.push({
                    title,
                    status: isClosed ? "Closed" : "Open",
                    priority: priorityMatch?.[1] ?? "medium",
                });
            }
            catch {
                bugs.push({ title, status: "Unknown", priority: "medium" });
            }
        }
    }
    catch { }
    const sessionsPath = path.join(projectPath, "Sessions");
    let sessions = [];
    try {
        sessions = (await fs.readdir(sessionsPath)).filter(f => f.endsWith(".md"));
    }
    catch { }
    // Task summary from board
    const boardPath = path.join(projectPath, "Board.md");
    const columns = await parseBoard(boardPath);
    const taskSummary = {
        backlog: columns.get("Backlog")?.length ?? 0,
        inProgress: columns.get("In Progress")?.length ?? 0,
        review: columns.get("Review")?.length ?? 0,
        done: columns.get("Done")?.length ?? 0,
    };
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    name: projectName,
                    path: projectPath,
                    frontmatter,
                    dashboard: body,
                    bugs,
                    sessions,
                    tasks: taskSummary,
                }, null, 2),
            }],
    };
}
export const createProject = writer(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectName = sanitizeTitle(args.name);
    const parentName = args.parent;
    let projectPath;
    if (parentName) {
        const parentPath = await resolveProjectPath(vaultPath, parentName);
        projectPath = path.join(parentPath, projectName);
    }
    else {
        projectPath = getProjectPath(vaultPath, projectName);
    }
    if (RESERVED_NAME.test(projectName))
        throw new Error(`"${projectName}" is a reserved name`);
    if (inArchive(path.relative(vaultPath, projectPath)))
        throw new Error(`"${parentName}" is in the archive. Restore it first.`);
    for (const file of PROJECT_FILES) {
        const found = await fs.lstat(path.join(projectPath, file)).catch((err) => {
            if (err?.code !== "ENOENT")
                throw err;
            return null;
        });
        if (found) {
            throw new Error(`Project "${projectName}" already exists: ${file} found in "${projectPath}". Nothing was changed.`);
        }
    }
    await fs.mkdir(projectPath, { recursive: true });
    const createdDate = new Date().toISOString().split("T")[0];
    const projectTag = projectName.toLowerCase().replace(/\s+/g, "-");
    const dashboard = `---
status: Active
description: ${oneLine(args.description)}
repository: ${oneLine(args.repository)}
localPath: ${oneLine(args.localPath)}
created: ${createdDate}
tags: [project, ${projectTag}]
---

# ${projectName} - Dashboard

## Status
- **Description:** ${args.description ?? "N/A"}
- **Repository:** ${args.repository ?? "N/A"}
- **Local path:** ${args.localPath ?? "N/A"}
- **Status:** Active
- **Created:** ${createdDate}

## Plugins/Subprojects

## Known Issues

## Quick Commands

---
#project #${projectTag}
`;
    await fs.writeFile(path.join(projectPath, "!Project Dashboard.md"), dashboard, { flag: "wx" });
    await fs.writeFile(path.join(projectPath, "README.md"), `# ${projectName}\n\n${args.description ?? "N/A"}\n`, { flag: "wx" });
    // Kanban board
    const boardContent = "---\nkanban-plugin: basic\n---\n\n## Backlog\n\n## In Progress\n\n## Review\n\n## Done\n";
    await fs.writeFile(path.join(projectPath, "Board.md"), boardContent, { flag: "wx" });
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    path: projectPath,
                    message: `Project "${projectName}" created successfully`,
                }, null, 2),
            }],
    };
}, "parent");
export const addBug = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const title = sanitizeTitle(args.title);
    const priority = args.priority ?? "medium";
    const description = args.description;
    const date = new Date().toISOString().split("T")[0];
    const bugContent = `# ${title}

## Status
- **Priority:** ${priority}
- **Status:** Open
- **Date:** ${date}

## Description
${description}

## Attempted Fixes
| # | Action | Result |
|---|--------|--------|

## Next Steps

---
#bug #${priority}
`;
    const bugPath = path.join(projectPath, `BUG - ${title}.md`);
    try {
        await fs.writeFile(bugPath, bugContent, { flag: "wx" });
    }
    catch (err) {
        if (err?.code !== "EEXIST")
            throw err;
        throw new Error(`Bug "${title}" already exists, nothing was changed: ${bugPath}. Edit that file or choose another title.`);
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    path: bugPath,
                    message: `Bug report created: "${title}"`,
                }, null, 2),
            }],
    };
});
export const addSession = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const sessionsPath = path.join(projectPath, "Sessions");
    await fs.mkdir(sessionsPath, { recursive: true });
    const now = new Date();
    const date = now.toISOString().split("T")[0];
    const time = now.toISOString().split("T")[1].slice(0, 5);
    const sessionPath = path.join(sessionsPath, `Session - ${date}.md`);
    const sessionEntry = renderSessionEntry({
        time,
        goal: args.goal,
        actions: args.actions,
        results: args.results,
        nextSteps: args.nextSteps,
    });
    // Append, not read + rename: hooks/session-clear.sh appends to the same file without the lock
    await fs.appendFile(sessionPath, sessionEntry);
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    path: sessionPath,
                    message: "Session logged",
                }, null, 2),
            }],
    };
});
export async function search(vaultPath, args) {
    if (!args)
        throw new Error("Missing arguments");
    const query = args.query;
    const results = [];
    const isTagSearch = query.startsWith("tag:");
    const searchTerm = isTagSearch ? query.slice(4).trim() : query.toLowerCase();
    const tagRegex = isTagSearch ? new RegExp(`#${searchTerm}(?:\\s|$|\\])`, "i") : null;
    const MAX_RESULTS = 100;
    // Recursive: covers nested projects, Sessions/ and Decisions/ subdirs
    const files = await walkMarkdownFiles(vaultPath);
    for (const filePath of files) {
        if (results.length >= MAX_RESULTS)
            break;
        let content;
        try {
            content = await readNote(filePath);
        }
        catch {
            continue;
        }
        const matched = tagRegex
            ? tagRegex.test(content)
            : content.toLowerCase().includes(searchTerm);
        if (matched) {
            results.push({
                project: path.relative(vaultPath, path.dirname(filePath)) || ".",
                file: path.basename(filePath),
                match: isTagSearch ? `tag:#${searchTerm}` : "content",
            });
        }
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({ query, results, count: results.length, truncated: results.length >= MAX_RESULTS }, null, 2),
            }],
    };
}
export const archiveProject = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectName = args.project;
    const projectPath = await resolveProjectPath(vaultPath, projectName);
    const from = path.join(path.relative(vaultPath, path.dirname(projectPath)), await nameOnDisk(projectPath));
    if (inArchive(from))
        throw new Error(`"${projectName}" is already in the archive`);
    await requireProject(vaultPath, projectPath);
    if ((await fs.lstat(projectPath)).isSymbolicLink() && !path.isAbsolute(await fs.readlink(projectPath))) {
        throw new Error(`"${projectPath}" is a relative symlink: moved to the archive it would lead nowhere. Nothing was changed.`);
    }
    const archivePath = path.join(vaultPath, "_archive");
    await fs.mkdir(archivePath, { recursive: true });
    const parent = path.dirname(from);
    let archivedPath = path.join(archivePath, path.basename(from));
    if (parent !== "." && await validateVaultPath(archivedPath))
        archivedPath = path.join(archivePath, archivedName(from));
    if (await validateVaultPath(archivedPath)) {
        throw new Error(`"${archivedPath}" already exists, nothing was changed. Restore, delete or rename it first.`);
    }
    // Move first: a refused rename must leave the status alone
    await fs.rename(projectPath, archivedPath);
    let saved = false;
    try {
        saved = await updateTaskFrontmatter(path.join(archivedPath, "!Project Dashboard.md"), {
            status: "Archived",
            "archived-from": JSON.stringify(from.split(path.sep).join("/")), // a name can hold quotes, ":" or "#"
        });
    }
    catch (err) {
        if (err?.code !== "ENOENT")
            throw new Error(`Moved to "${archivedPath}", but its status was not updated: ${err?.message}`);
        // Dashboard may not exist, proceed anyway
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    message: `Project "${projectName}" archived`
                        + (saved || parent === "." ? "" : `. Its dashboard is missing or has no properties to keep its parent "${parent}": restoring puts it at the top of the vault`),
                    archivedPath,
                }, null, 2),
            }],
    };
});
/** Where archiveProject took the project from; undefined for archives made before 4.5.11. */
async function archivedFrom(archivedPath) {
    const dashboard = (await readIfExists(path.join(archivedPath, "!Project Dashboard.md"))) ?? "";
    const stored = parseMarkdownContent(dashboard).frontmatter["archived-from"];
    try {
        return stored && JSON.parse(`"${stored}"`); // the parser took the outer quotes off
    }
    catch {
        return stored; // edited by hand
    }
}
export const restoreProject = writer(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectName = args.project;
    const archivedPath = resolveInside(path.join(vaultPath, "_archive"), projectName);
    let restoredPath = resolveInside(vaultPath, projectName);
    const exists = await validateVaultPath(archivedPath);
    if (!exists)
        throw new Error(`Archived project "${projectName}" not found in _archive`);
    const name = await nameOnDisk(archivedPath);
    let note = "";
    if (path.dirname(archivedPath) === path.resolve(vaultPath, "_archive")) {
        const from = await archivedFrom(archivedPath);
        if (!from) {
            note = ". It is at the top of the vault: its dashboard does not say where it was";
        }
        else {
            const home = path.join(vaultPath, from);
            const parent = path.dirname(home);
            const skipped = path.dirname(from).split("/").some(folder => folder !== "." && RESERVED_NAME.test(folder));
            if (!skipped && await isInsideVault(vaultPath, parent)) {
                // A folder renamed in the archive keeps its new name
                restoredPath = name === archivedName(from) ? home : path.join(parent, name);
            }
            else {
                note = `. It is at the top of the vault: its parent "${path.dirname(from)}" is not in the vault or is a folder that lookups skip`;
            }
        }
    }
    else {
        await requireProject(vaultPath, archivedPath);
        if (!(await isInsideVault(vaultPath, path.dirname(restoredPath)))) {
            const outer = path.relative(vaultPath, path.dirname(restoredPath));
            throw new Error(`"${projectName}" was archived inside "${outer}", nothing was changed. Restore "${outer}" first.`);
        }
    }
    // rename would silently replace an empty folder
    if (await validateVaultPath(restoredPath)) {
        throw new Error(`"${restoredPath}" already exists, nothing was changed. Rename "${archivedPath}" to restore it under another name.`);
    }
    await fs.rename(archivedPath, restoredPath);
    try {
        await updateTaskFrontmatter(path.join(restoredPath, "!Project Dashboard.md"), { status: "Active" });
    }
    catch (err) {
        if (err?.code !== "ENOENT")
            throw new Error(`Moved to "${restoredPath}", but its status was not updated: ${err?.message}`);
        // Dashboard may not exist
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    message: `Project "${projectName}" restored${note}`,
                    restoredPath,
                }, null, 2),
            }],
    };
});
export const deleteProject = writer(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectName = args.project;
    const fromArchive = args.fromArchive ?? true;
    const targetPath = resolveInside(fromArchive ? path.join(vaultPath, "_archive") : vaultPath, projectName);
    // Case-insensitive: "_Archive" is the same folder on macOS
    if (path.relative(vaultPath, targetPath).toLowerCase() === "_archive") {
        throw new Error("Refusing to delete the whole archive. Name one project in it.");
    }
    const exists = await validateVaultPath(targetPath);
    if (!exists) {
        const location = fromArchive ? "_archive" : "vault";
        throw new Error(`Project "${projectName}" not found in ${location}`);
    }
    await requireProject(vaultPath, targetPath);
    await fs.rm(targetPath, { recursive: true, force: true });
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    message: `Project "${projectName}" permanently deleted`,
                    deletedPath: targetPath,
                }, null, 2),
            }],
    };
});
export const closeBug = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    if (!args.title?.trim())
        throw new Error("Bug title is empty");
    const asked = args.title;
    const resolution = args.resolution ?? "";
    const files = await fs.readdir(projectPath);
    const titleOf = (file) => file.replace("BUG - ", "").replace(/\.md$/, "");
    const bugFiles = files.filter(f => f.startsWith("BUG -") && f.endsWith(".md"));
    // File names can hold "й" as one character or as two (NFC, NFD)
    const exact = (title) => title.normalize("NFC").trim();
    const loose = (title) => exact(title).toLowerCase();
    // First the title as given, then in any letter case, then as addBug wrote it to the file name,
    // then as a part of a title. The part is not sanitized: "C#" would become "c" and fit almost anything.
    const steps = [
        title => exact(title) === exact(asked),
        title => loose(title) === loose(asked),
        title => loose(title) === loose(sanitizeTitle(asked)),
        title => loose(title).includes(loose(asked)),
    ];
    const found = steps.map(fits => bugFiles.filter(f => fits(titleOf(f)))).find(list => list.length > 0) ?? [];
    const [bugFile] = found;
    if (!bugFile)
        throw new Error(`Bug matching "${args.title}" not found in project "${args.project}"`);
    if (found.length > 1) {
        throw new Error(`"${args.title}" fits several bugs, none was closed. Give the full title: ${found.map(titleOf).join("; ")}`);
    }
    const bugPath = path.join(projectPath, bugFile);
    let content = await readNote(bugPath);
    const own = content.match(BUG_STATUS);
    const status = own ? own[1].startsWith("Open") && own : content.match(/^.*\*\*Status:\*\* Open.*$/m);
    if (!status || status.index === undefined) {
        throw new Error(`Bug "${titleOf(bugFile)}" has no open status, nothing was changed: ${bugPath}`);
    }
    const resolvedDate = new Date().toISOString().split("T")[0];
    content = content.slice(0, status.index)
        + `${status[0].replace("**Status:** Open", "**Status:** Closed")}\n- **Resolved:** ${resolvedDate}`
        + content.slice(status.index + status[0].length);
    if (resolution)
        content = addSection(content, `## Resolution\n${resolution}`, "## Next Steps");
    await writeFileAtomic(bugPath, content);
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    path: bugPath,
                    message: `Bug closed: "${titleOf(bugFile)}"`,
                    resolvedDate,
                }, null, 2),
            }],
    };
});
export const addTask = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const title = sanitizeTitle(args.title);
    const priority = args.priority ?? "medium";
    const effort = args.effort ?? "";
    const assignee = args.assignee ?? "";
    const extra = args.extra ?? {};
    const createdDate = new Date().toISOString().split("T")[0];
    let yaml = `---\npriority: ${priority}\n`;
    if (effort)
        yaml += `effort: ${effort}\n`;
    if (assignee)
        yaml += `assignee: ${assignee}\n`;
    yaml += `created: ${createdDate}\n`;
    for (const [key, value] of Object.entries(extra)) {
        yaml += `${key}: ${value}\n`;
    }
    yaml += `---\n`;
    // Id allocation + create + board update run under the vault lock, so parallel
    // addTask calls get distinct ids and neither board write is lost.
    // wx flag additionally refuses to overwrite an existing file.
    // Read the board first: if it cannot be read, no task file is left without a card
    const boardPath = path.join(projectPath, "Board.md");
    const columns = await parseBoard(boardPath);
    const taskId = await getNextTaskId(projectPath);
    const idStr = formatTaskId(taskId);
    const taskPath = path.join(projectPath, `TASK-${idStr} - ${title}.md`);
    const taskContent = `${yaml}
# TASK-${idStr}: ${title}

## Description

## Notes

---
#task #${priority}
`;
    await fs.writeFile(taskPath, taskContent, { flag: "wx" });
    // Add to board
    columns.get("Backlog").push(`- [ ] [[TASK-${idStr} - ${title}]]`);
    try {
        await writeBoard(boardPath, columns);
    }
    catch (err) {
        await fs.rm(taskPath, { force: true }); // no task without a card
        throw err;
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    taskId,
                    path: taskPath,
                    message: `Task TASK-${idStr} created: "${title}"`,
                }, null, 2),
            }],
    };
});
export const updateTask = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const taskId = args.taskId;
    const targetStatus = args.status;
    if (!BOARD_COLUMNS.includes(targetStatus)) {
        throw new Error(`Invalid status "${targetStatus}". Must be one of: ${BOARD_COLUMNS.join(", ")}`);
    }
    const actual = args.actual;
    const boardPath = path.join(projectPath, "Board.md");
    const columns = await parseBoard(boardPath);
    // Find and remove task from current column
    let taskLine = null;
    let sourceColumn = null;
    const taskPattern = taskLinkRegex(taskId);
    for (const [col, items] of columns) {
        const idx = items.findIndex(line => taskPattern.test(line));
        if (idx !== -1) {
            taskLine = items[idx];
            sourceColumn = col;
            items.splice(idx, 1);
            break;
        }
    }
    if (!taskLine)
        throw new Error(`Task TASK-${taskId} not found on board`);
    // Update checkbox
    if (targetStatus === "Done") {
        taskLine = taskLine.replace("- [ ]", "- [x]");
    }
    else {
        taskLine = taskLine.replace("- [x]", "- [ ]");
    }
    columns.get(targetStatus).push(taskLine);
    await writeBoard(boardPath, columns);
    // Update task file frontmatter
    const needsNote = Boolean(actual) || targetStatus === "Done";
    let noteSaved = false;
    if (needsNote) {
        const files = await fs.readdir(projectPath);
        const taskFile = files.find(f => taskFileRegex(taskId).test(f));
        if (taskFile) {
            const updates = {};
            if (actual)
                updates.actual = actual;
            if (targetStatus === "Done") {
                updates.completed = new Date().toISOString().split("T")[0];
            }
            noteSaved = await updateTaskFrontmatter(path.join(projectPath, taskFile), updates);
        }
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    taskId,
                    from: sourceColumn,
                    to: targetStatus,
                    actual: noteSaved ? actual ?? null : null,
                    message: `Task TASK-${taskId}: ${sourceColumn} → ${targetStatus}`
                        + (needsNote && !noteSaved ? ". Completion date and time spent were not saved: its note is missing or has no properties" : ""),
                }, null, 2),
            }],
    };
});
export async function listTasks(vaultPath, args) {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const statusFilter = args.status;
    const boardPath = path.join(projectPath, "Board.md");
    const columns = await parseBoard(boardPath);
    const tasks = [];
    for (const [col, items] of columns) {
        if (statusFilter && col !== statusFilter)
            continue;
        for (const item of items) {
            const match = item.match(/\[\[TASK-(\d+)\s*-\s*(.+?)\]\]/);
            if (match) {
                tasks.push({
                    id: parseInt(match[1], 10),
                    title: match[2].trim(),
                    status: col,
                });
            }
        }
    }
    tasks.sort((a, b) => a.id - b.id);
    const summary = {
        backlog: columns.get("Backlog")?.length ?? 0,
        inProgress: columns.get("In Progress")?.length ?? 0,
        review: columns.get("Review")?.length ?? 0,
        done: columns.get("Done")?.length ?? 0,
    };
    return {
        content: [{
                type: "text",
                text: JSON.stringify({ project: args.project, tasks, summary }, null, 2),
            }],
    };
}
export const deleteTask = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const taskId = args.taskId;
    // Find task file
    const boardPath = path.join(projectPath, "Board.md");
    const columns = await parseBoard(boardPath);
    const files = await fs.readdir(projectPath);
    const taskFile = files.find(f => taskFileRegex(taskId).test(f));
    if (!taskFile)
        throw new Error(`Task TASK-${taskId} not found`);
    // Remove from board first: if that fails, the task is still whole and the call can be repeated
    const taskPattern = taskLinkRegex(taskId);
    for (const [, items] of columns) {
        const idx = items.findIndex(line => taskPattern.test(line));
        if (idx !== -1) {
            items.splice(idx, 1);
            break;
        }
    }
    await writeBoard(boardPath, columns);
    await fs.rm(path.join(projectPath, taskFile));
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    message: `Task TASK-${taskId} deleted`,
                }, null, 2),
            }],
    };
});
export const updateProject = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    // Read before the dashboard is changed: if this fails, nothing is
    const readmePath = path.join(projectPath, "README.md");
    const oldReadme = args.description || args.context ? await readIfExists(readmePath) : null;
    let readme = oldReadme;
    // Update README description
    let descriptionInReadme = false;
    if (args.description && readme !== null) {
        // Replace first paragraph after the heading
        const lines = readme.split("\n");
        const headingIdx = lines.findIndex(l => l.startsWith("# "));
        if (headingIdx !== -1 && headingIdx + 2 < lines.length) {
            lines[headingIdx + 2] = args.description;
            readme = lines.join("\n");
            descriptionInReadme = true;
        }
    }
    // Update dashboard frontmatter
    const dashboardPath = path.join(projectPath, "!Project Dashboard.md");
    const updates = {};
    if (args.description)
        updates.description = args.description;
    if (args.status)
        updates.status = args.status;
    if (args.repository)
        updates.repository = args.repository;
    if (args.localPath)
        updates.localPath = args.localPath;
    let dashboardSaved = false;
    if (Object.keys(updates).length > 0) {
        try {
            dashboardSaved = await updateTaskFrontmatter(dashboardPath, updates);
        }
        catch (err) {
            if (err?.code !== "ENOENT")
                throw err;
        }
    }
    // Without a dashboard only the description has another place, README
    const homeless = dashboardSaved ? [] : Object.keys(updates).filter(key => key !== "description" || !descriptionInReadme);
    if (homeless.length > 0) {
        throw new Error(`"${args.project}" has no "!Project Dashboard.md" with properties, so there is no place for ${homeless.join(", ")}. Nothing was changed: create it or leave these fields out.`);
    }
    // Append context to README, create it if missing
    if (args.context) {
        readme = readme === null
            ? `# ${path.basename(projectPath)}\n\n${args.context}\n`
            : `${readme}\n${args.context}\n`;
    }
    if (readme !== null && readme !== oldReadme)
        await writeFileAtomic(readmePath, readme);
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    message: `Project "${args.project}" updated`,
                    updated: {
                        ...updates,
                        ...(args.context ? { contextAppended: true } : {}),
                    },
                }, null, 2),
            }],
    };
});
export const addSessionSummary = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const sessionsPath = path.join(projectPath, "Sessions");
    await fs.mkdir(sessionsPath, { recursive: true });
    const now = new Date();
    const date = now.toISOString().split("T")[0];
    const time = now.toISOString().split("T")[1].slice(0, 5);
    // A name that is taken moves on by a second: nothing is overwritten and names still sort by time
    const taken = new Set(await fs.readdir(sessionsPath));
    let sessionId;
    let at = now.getTime();
    do {
        sessionId = new Date(at).toISOString().slice(0, 19).replace(/:/g, "-");
        at += 1000;
    } while (taken.has(`Summary-${sessionId}.md`));
    const summaryPath = path.join(sessionsPath, `Summary-${sessionId}.md`);
    const completed = args.completed || [];
    const decisions = args.decisions || [];
    const blockers = args.blockers || [];
    const nextSteps = args.nextSteps || [];
    const duration = args.duration || "unknown";
    const linkedTasks = args.linkedTasks || [];
    const linkedBugs = args.linkedBugs || [];
    const linkedDecisions = args.linkedDecisions || [];
    const linkedCommits = args.linkedCommits || [];
    const frontmatter = [
        "---",
        "type: session-summary",
        `date: "${date}"`,
        `time: "${time}"`,
        `project: ${args.project}`,
        `session-id: "${sessionId}"`,
        `duration: ${duration}`,
        `linked-tasks: [${linkedTasks.map(t => `"${t}"`).join(", ")}]`,
        `linked-bugs: [${linkedBugs.map(b => `"${b}"`).join(", ")}]`,
        `linked-decisions: [${linkedDecisions.map(d => `"${d}"`).join(", ")}]`,
        `linked-commits: [${linkedCommits.map(c => `"${c}"`).join(", ")}]`,
        "---",
    ].join("\n");
    const body = [
        "",
        "# Session Summary",
        "",
        "## Completed",
        ...(completed.length > 0 ? completed.map(c => `- ${c}`) : ["- None"]),
        "",
        "## Decisions",
        ...(decisions.length > 0 ? decisions.map(d => `- ${d}`) : ["- None"]),
        "",
        "## Blockers",
        ...(blockers.length > 0 ? blockers.map(b => `- ${b}`) : ["- None"]),
        "",
        "## Next Steps",
        ...(nextSteps.length > 0 ? nextSteps.map(n => `- ${n}`) : ["- TBD"]),
        "",
    ].join("\n");
    await fs.writeFile(summaryPath, frontmatter + body, { flag: "wx" });
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    path: summaryPath,
                    sessionId,
                }, null, 2),
            }],
    };
});
export async function getResumeContext(vaultPath, args) {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    // 1. Latest session summary
    const sessionsPath = path.join(projectPath, "Sessions");
    let latestSummary = null;
    try {
        const sessionFiles = await fs.readdir(sessionsPath);
        const summaryFiles = sessionFiles.filter(f => f.startsWith("Summary-")).sort().reverse();
        if (summaryFiles.length > 0) {
            const parsed = await parseMarkdown(path.join(sessionsPath, summaryFiles[0]));
            const content = await readNote(path.join(sessionsPath, summaryFiles[0]));
            const extractSection = (section) => {
                const regex = new RegExp(`## ${section}\\n([\\s\\S]*?)(?=\\n## |$)`);
                const match = content.match(regex);
                if (!match)
                    return [];
                return match[1].trim().split("\n").filter(l => l.startsWith("- ")).map(l => l.slice(2));
            };
            latestSummary = {
                date: parsed.frontmatter.date || summaryFiles[0].replace("Summary-", "").replace(/\.md$/, ""),
                completed: extractSection("Completed"),
                decisions: extractSection("Decisions"),
                blockers: extractSection("Blockers"),
                nextSteps: extractSection("Next Steps"),
            };
        }
    }
    catch { }
    // 2. All non-Done tasks (Backlog + In Progress + Review)
    const boardPath = path.join(projectPath, "Board.md");
    const columns = await parseBoard(boardPath);
    const taskRegex = /\[\[TASK-(\d+)\s*-\s*(.+?)\]\]/;
    const activeTasks = [];
    for (const status of ["In Progress", "Review", "Backlog"]) {
        for (const line of columns.get(status) || []) {
            const match = line.match(taskRegex);
            if (match)
                activeTasks.push({ id: parseInt(match[1]), title: match[2], status });
        }
    }
    // 3. Open bugs (sorted by priority)
    const files = await fs.readdir(projectPath);
    const bugFiles = files.filter(f => f.startsWith("BUG -") && f.endsWith(".md"));
    const priorityOrder = { critical: 0, high: 1, medium: 2, low: 3 };
    const openBugs = [];
    for (const bf of bugFiles) {
        try {
            const bugContent = await readNote(path.join(projectPath, bf));
            if (!isClosedBug(bugContent)) {
                const priorityMatch = bugContent.match(/\*\*Priority:\*\*\s*(\w+)/);
                openBugs.push({
                    title: bf.replace("BUG - ", "").replace(/\.md$/, ""),
                    priority: priorityMatch ? priorityMatch[1] : "medium",
                });
            }
        }
        catch { }
    }
    openBugs.sort((a, b) => (priorityOrder[a.priority] ?? 3) - (priorityOrder[b.priority] ?? 3));
    // 4. Active decisions (last 5)
    const activeDecisions = [];
    const decisionsPath = path.join(projectPath, "Decisions");
    try {
        const decFiles = await fs.readdir(decisionsPath);
        for (const df of decFiles.filter(f => f.startsWith("DEC-") && f.endsWith(".md")).sort().reverse().slice(0, 5)) {
            try {
                const parsed = await parseMarkdown(path.join(decisionsPath, df));
                if (parsed.frontmatter.status === "Active") {
                    const idMatch = df.match(/^(DEC-\d+)/);
                    activeDecisions.push({
                        id: idMatch ? idMatch[1] : df,
                        title: df.replace(/^DEC-\d+\s*-\s*/, "").replace(/\.md$/, ""),
                        date: parsed.frontmatter.date || "",
                    });
                }
            }
            catch { }
        }
    }
    catch { }
    // 5. Suggested action
    let suggestedAction = "Review backlog";
    const summaryBlockers = latestSummary?.blockers?.filter((b) => b !== "None") || [];
    const summaryNextSteps = latestSummary?.nextSteps?.filter((n) => n !== "TBD") || [];
    if (summaryBlockers.length > 0) {
        suggestedAction = `Resolve blocker: ${summaryBlockers[0]}`;
    }
    else if (activeTasks.length > 0) {
        const inProgress = activeTasks.find(t => t.status === "In Progress");
        const inReview = activeTasks.find(t => t.status === "Review");
        if (inProgress) {
            suggestedAction = `Continue: ${inProgress.title}`;
        }
        else if (inReview) {
            suggestedAction = `Review: ${inReview.title}`;
        }
        else {
            suggestedAction = `Pick from backlog (${activeTasks.length} tasks)`;
        }
    }
    else if (summaryNextSteps.length > 0) {
        suggestedAction = `Next: ${summaryNextSteps[0]}`;
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    project: args.project,
                    latestSummary,
                    activeTasks,
                    openBugs,
                    activeDecisions,
                    suggestedAction,
                }, null, 2),
            }],
    };
}
export const addDecision = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const decisionsPath = path.join(projectPath, "Decisions");
    await fs.mkdir(decisionsPath, { recursive: true });
    const date = new Date().toISOString().split("T")[0];
    const title = sanitizeTitle(args.title);
    const linkedTasks = args.linkedTasks || [];
    const linkedBugs = args.linkedBugs || [];
    // Id allocation + create under the vault lock — see addTask.
    const id = await getNextDecisionId(projectPath);
    const idStr = String(id).padStart(3, "0");
    const filePath = path.join(decisionsPath, `DEC-${idStr} - ${title}.md`);
    const content = `---
type: decision
id: DEC-${idStr}
status: Active
date: "${date}"
project: ${args.project}
linked-tasks: [${linkedTasks.map(t => `"${t}"`).join(", ")}]
linked-bugs: [${linkedBugs.map(b => `"${b}"`).join(", ")}]
superseded-by:
supersedes:
tags: [decision]
---

# DEC-${idStr}: ${title}

## Context
${args.context}

## Decision
${args.decision}

## Consequences
${args.consequences}
`;
    await fs.writeFile(filePath, content, { flag: "wx" });
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    id: `DEC-${idStr}`,
                    path: filePath,
                    message: `Decision DEC-${idStr} created: "${title}"`,
                }, null, 2),
            }],
    };
});
export async function getDecision(vaultPath, args) {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const decisionsPath = path.join(projectPath, "Decisions");
    const idStr = String(args.id).padStart(3, "0");
    const decFiles = await fs.readdir(decisionsPath);
    const decFile = decFiles.find(f => f.startsWith(`DEC-${idStr}`));
    if (!decFile)
        throw new Error(`Decision DEC-${idStr} not found`);
    const filePath = path.join(decisionsPath, decFile);
    const fileContent = await readNote(filePath);
    const parsed = await parseMarkdown(filePath);
    const extractSection = (section) => {
        const regex = new RegExp(`## ${section}\\n([\\s\\S]*?)(?=\\n## |$)`);
        const match = fileContent.match(regex);
        return match ? match[1].trim() : "";
    };
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    id: `DEC-${idStr}`,
                    title: decFile.replace(/^DEC-\d+\s*-\s*/, "").replace(/\.md$/, ""),
                    status: parsed.frontmatter.status || "Unknown",
                    date: parsed.frontmatter.date || "",
                    context: extractSection("Context"),
                    decision: extractSection("Decision"),
                    consequences: extractSection("Consequences"),
                    links: {
                        tasks: parsed.frontmatter["linked-tasks"] || "",
                        bugs: parsed.frontmatter["linked-bugs"] || "",
                        supersededBy: parsed.frontmatter["superseded-by"] || "",
                        supersedes: parsed.frontmatter["supersedes"] || "",
                    },
                }, null, 2),
            }],
    };
}
export const closeDecision = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const decisionsPath = path.join(projectPath, "Decisions");
    const idStr = String(args.id).padStart(3, "0");
    const decFiles = await fs.readdir(decisionsPath);
    const decFile = decFiles.find(f => f.startsWith(`DEC-${idStr}`));
    if (!decFile)
        throw new Error(`Decision DEC-${idStr} not found`);
    const filePath = path.join(decisionsPath, decFile);
    let content = await readNote(filePath);
    if (!ACTIVE_DECISION.test(content))
        throw new Error(`Decision DEC-${idStr} is not active, nothing was changed: ${filePath}`);
    content = content.replace(ACTIVE_DECISION, "$1Closed\n");
    if (args.reason)
        content = addSection(content, `## Close Reason\n${args.reason}`, "## Consequences");
    await writeFileAtomic(filePath, content);
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    message: `Decision DEC-${idStr} closed`,
                }, null, 2),
            }],
    };
});
export const supersedeDecision = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const decisionsPath = path.join(projectPath, "Decisions");
    const oldIdStr = String(args.id).padStart(3, "0");
    const decFiles = await fs.readdir(decisionsPath);
    const oldDecFile = decFiles.find(f => f.startsWith(`DEC-${oldIdStr}`));
    if (!oldDecFile)
        throw new Error(`Decision DEC-${oldIdStr} not found`);
    // Read before creating the new one: if this fails, no half-made pair is left
    const oldFilePath = path.join(decisionsPath, oldDecFile);
    let oldContent = await readNote(oldFilePath);
    // Create new decision
    const newId = await getNextDecisionId(projectPath);
    const newIdStr = String(newId).padStart(3, "0");
    const date = new Date().toISOString().split("T")[0];
    const newContent = `---
type: decision
id: DEC-${newIdStr}
status: Active
date: "${date}"
project: ${args.project}
linked-tasks: []
linked-bugs: []
superseded-by:
supersedes: DEC-${oldIdStr}
tags: [decision]
---

# DEC-${newIdStr}: ${args.newTitle}

## Context
${args.newContext}

## Decision
${args.newDecision}

## Consequences
${args.newConsequences}
`;
    const newFilePath = path.join(decisionsPath, `DEC-${newIdStr} - ${sanitizeTitle(args.newTitle)}.md`);
    await fs.writeFile(newFilePath, newContent, { flag: "wx" });
    // Update old decision
    oldContent = oldContent.replace(ACTIVE_DECISION, "$1Superseded\n");
    oldContent = oldContent.replace(/^superseded-by:\s*$/m, `superseded-by: DEC-${newIdStr}`);
    try {
        await writeFileAtomic(oldFilePath, oldContent);
    }
    catch (err) {
        await fs.rm(newFilePath, { force: true }); // no second active decision
        throw err;
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    oldId: `DEC-${oldIdStr}`,
                    newId: `DEC-${newIdStr}`,
                    newPath: newFilePath,
                    message: `DEC-${oldIdStr} superseded by DEC-${newIdStr}`,
                }, null, 2),
            }],
    };
});
export async function listDecisions(vaultPath, args) {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const decisionsPath = path.join(projectPath, "Decisions");
    const filterStatus = args.status;
    const decisions = [];
    try {
        const decFiles = (await fs.readdir(decisionsPath)).filter(f => f.startsWith("DEC-") && f.endsWith(".md")).sort();
        for (const df of decFiles) {
            try {
                const parsed = await parseMarkdown(path.join(decisionsPath, df));
                const status = parsed.frontmatter.status || "Unknown";
                if (filterStatus && status !== filterStatus)
                    continue;
                const idMatch = df.match(/^(DEC-\d+)/);
                decisions.push({
                    id: idMatch ? idMatch[1] : df,
                    title: df.replace(/^DEC-\d+\s*-\s*/, "").replace(/\.md$/, ""),
                    status,
                    date: parsed.frontmatter.date || "",
                });
            }
            catch { }
        }
    }
    catch { }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({ project: args.project, decisions }, null, 2),
            }],
    };
}
export const linkEntity = projectWriter(async (vaultPath, args) => {
    if (!args)
        throw new Error("Missing arguments");
    const projectPath = await resolveProjectPath(vaultPath, args.project);
    const entity = args.entity;
    // Find entity file
    let filePath;
    if (entity.startsWith("TASK-")) {
        const files = await fs.readdir(projectPath);
        const idMatch = entity.match(/^TASK-(\d+)$/);
        const taskFile = idMatch
            ? files.find(f => taskFileRegex(parseInt(idMatch[1], 10)).test(f))
            : files.find(f => f.startsWith(entity));
        if (!taskFile)
            throw new Error(`Entity ${entity} not found`);
        filePath = path.join(projectPath, taskFile);
    }
    else if (entity.startsWith("BUG -") || entity.startsWith("BUG -")) {
        if (path.basename(entity) !== entity)
            throw new Error(`"${entity}" is not a bug name`);
        filePath = path.join(projectPath, `${entity}.md`);
    }
    else if (entity.startsWith("DEC-")) {
        const decisionsPath = path.join(projectPath, "Decisions");
        const files = await fs.readdir(decisionsPath);
        const decFile = files.find(f => f.startsWith(entity));
        if (!decFile)
            throw new Error(`Entity ${entity} not found`);
        filePath = path.join(decisionsPath, decFile);
    }
    else {
        throw new Error(`Unknown entity format: ${entity}. Use TASK-N, BUG - Title, or DEC-NNN`);
    }
    let content = await readNote(filePath);
    const fmMatch = content.match(/^---\n([\s\S]*?)\n---/);
    if (fmMatch) {
        let fm = fmMatch[1];
        const linkFields = {
            commits: args.commits,
            prs: args.prs,
            "linked-decisions": args.decisions,
            "linked-sessions": args.sessions,
        };
        for (const [key, values] of Object.entries(linkFields)) {
            if (!values || values.length === 0)
                continue;
            const regex = new RegExp(`^${key}:\\s*\\[(.*)\\]\\s*$`, "m");
            const match = fm.match(regex);
            if (match) {
                // Merge with existing values
                const existing = match[1] ? match[1].split(",").map(s => s.trim().replace(/"/g, "")).filter(Boolean) : [];
                const merged = [...new Set([...existing, ...values])];
                fm = fm.replace(regex, () => `${key}: [${merged.map(v => `"${v}"`).join(", ")}]`);
            }
            else {
                // Add new field
                fm += `\n${key}: [${values.map(v => `"${v}"`).join(", ")}]`;
            }
        }
        content = `---\n${fm}\n---` + content.slice(fmMatch[0].length);
        await writeFileAtomic(filePath, content);
    }
    else {
        // No frontmatter — prepend it
        const linkLines = ["---"];
        if (args.commits)
            linkLines.push(`commits: [${args.commits.map(v => `"${v}"`).join(", ")}]`);
        if (args.prs)
            linkLines.push(`prs: [${args.prs.map(v => `"${v}"`).join(", ")}]`);
        if (args.decisions)
            linkLines.push(`linked-decisions: [${args.decisions.map(v => `"${v}"`).join(", ")}]`);
        if (args.sessions)
            linkLines.push(`linked-sessions: [${args.sessions.map(v => `"${v}"`).join(", ")}]`);
        linkLines.push("---\n");
        content = linkLines.join("\n") + content;
        await writeFileAtomic(filePath, content);
    }
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    success: true,
                    entity,
                    message: `Links updated for ${entity}`,
                }, null, 2),
            }],
    };
});
export async function findProjectByLocalPath(vaultPath, args) {
    if (!args)
        throw new Error("Missing arguments");
    const targetPath = path.resolve(args.localPath.replace(/\/+$/, ""));
    const matches = [];
    async function scanForLocalPath(dir, parentName) {
        const entries = await fs.readdir(dir, { withFileTypes: true });
        for (const entry of entries) {
            if (!entry.isDirectory() || entry.name === "Sessions" || entry.name === "_archive")
                continue;
            const entryPath = path.join(dir, entry.name);
            const dashboardPath = path.join(entryPath, "!Project Dashboard.md");
            try {
                const parsed = await parseMarkdown(dashboardPath);
                const lp = parsed.frontmatter.localPath;
                if (lp && path.resolve(lp.replace(/\/+$/, "")) === targetPath) {
                    matches.push({
                        name: entry.name,
                        vaultPath: entryPath,
                        localPath: lp,
                        isSubproject: !!parentName,
                        ...(parentName ? { parent: parentName } : {}),
                    });
                }
                // Recurse into subdirectories for subprojects
                await scanForLocalPath(entryPath, entry.name);
            }
            catch {
                // No dashboard, try subdirectories anyway
                await scanForLocalPath(entryPath, parentName);
            }
        }
    }
    await scanForLocalPath(vaultPath);
    return {
        content: [{
                type: "text",
                text: JSON.stringify({
                    found: matches.length > 0,
                    matches,
                }, null, 2),
            }],
    };
}
export const handlers = {
    listProjects,
    getProject,
    createProject,
    addBug,
    addSession,
    search,
    archiveProject,
    restoreProject,
    deleteProject,
    closeBug,
    addTask,
    updateTask,
    listTasks,
    deleteTask,
    updateProject,
    addSessionSummary,
    getResumeContext,
    addDecision,
    getDecision,
    closeDecision,
    supersedeDecision,
    listDecisions,
    linkEntity,
    findProjectByLocalPath,
};
