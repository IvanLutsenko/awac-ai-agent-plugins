import { describe, it, expect, vi, beforeEach, afterEach } from "vitest";
import fs from "fs/promises";
import path from "path";
import os from "os";

import {
  handlers,
  createProject,
  listProjects,
  getProject,
  addTask,
  updateTask,
  listTasks,
  deleteTask,
  addBug,
  closeBug,
  addSession,
  addSessionSummary,
  getResumeContext,
  addDecision,
  getDecision,
  closeDecision,
  supersedeDecision,
  listDecisions,
  linkEntity,
  search,
  archiveProject,
  restoreProject,
  deleteProject,
  updateProject,
  findProjectByLocalPath,
  type ToolResult,
} from "./handlers.js";

let vault: string;

function parse(res: ToolResult): any {
  return JSON.parse(res.content[0].text);
}

async function exists(p: string): Promise<boolean> {
  try {
    await fs.stat(p);
    return true;
  } catch {
    return false;
  }
}

/** Every file under dir with its content — to prove that a refused call changed nothing. */
async function snapshot(dir: string): Promise<Record<string, string>> {
  const files: Record<string, string> = {};
  for (const entry of await fs.readdir(dir, { withFileTypes: true, recursive: true })) {
    const p = path.join(entry.parentPath, entry.name);
    files[path.relative(dir, p)] = entry.isDirectory() ? "<dir>" : await fs.readFile(p, "utf-8");
  }
  return files;
}

// The vault sits inside a directory of its own, so an escape from it hits test files only.
let sandbox: string;

beforeEach(async () => {
  sandbox = await fs.mkdtemp(path.join(os.tmpdir(), "handlers-vault-"));
  vault = path.join(sandbox, "vault");
  await fs.mkdir(vault);
  await createProject(vault, { name: "alpha", description: "Test project" });
});

afterEach(async () => {
  await fs.rm(sandbox, { recursive: true, force: true });
});

// --- Projects ---

describe("createProject / listProjects / getProject", () => {
  it("creates dashboard, README and board", async () => {
    expect(await exists(path.join(vault, "alpha", "!Project Dashboard.md"))).toBe(true);
    expect(await exists(path.join(vault, "alpha", "README.md"))).toBe(true);
    expect(await exists(path.join(vault, "alpha", "Board.md"))).toBe(true);
  });

  it("sanitizes project names", async () => {
    const res = parse(await createProject(vault, { name: "bad: name?", description: "x" }));
    expect(res.success).toBe(true);
    expect(await exists(path.join(vault, "bad name"))).toBe(true);
  });

  it("creates subprojects under a parent", async () => {
    await createProject(vault, { name: "child", description: "x", parent: "alpha" });
    expect(await exists(path.join(vault, "alpha", "child", "Board.md"))).toBe(true);
  });

  it("lists projects with status from dashboard", async () => {
    const res = parse(await listProjects(vault, {}));
    expect(res.projects).toHaveLength(1);
    expect(res.projects[0].name).toBe("alpha");
    expect(res.projects[0].status).toBe("Active");
  });

  it("surfaces a project whose dashboard cannot be read", async () => {
    const dashboard = path.join(vault, "alpha", "!Project Dashboard.md");
    await fs.chmod(dashboard, 0o000);
    try {
      const res = parse(await listProjects(vault, {}));
      expect(res.projects).toHaveLength(1);
      expect(res.projects[0].name).toBe("alpha");
      expect(res.projects[0].status).toBe("Unreadable");
      expect(res.projects[0].error).toBe("EACCES");
    } finally {
      await fs.chmod(dashboard, 0o644);
    }
  });

  it("getProject aggregates bugs, sessions and task summary", async () => {
    await addBug(vault, { project: "alpha", title: "Broken", description: "d", priority: "high" });
    await addTask(vault, { project: "alpha", title: "Do it" });
    const res = parse(await getProject(vault, { name: "alpha" }));
    expect(res.bugs).toHaveLength(1);
    expect(res.bugs[0].status).toBe("Open");
    expect(res.tasks.backlog).toBe(1);
  });

  it("createProject refuses to overwrite an existing project", async () => {
    await addTask(vault, { project: "alpha", title: "Keep me" });
    const before = await snapshot(sandbox);
    await expect(createProject(vault, { name: "alpha", description: "new" })).rejects.toThrow(/already exists/);
    expect(await snapshot(sandbox)).toEqual(before);
  });

  it.each(["!Project Dashboard.md", "README.md", "Board.md"])(
    "createProject refuses a folder that already has %s",
    async (file) => {
      await fs.mkdir(path.join(vault, "beta"));
      await fs.writeFile(path.join(vault, "beta", file), "mine");
      const before = await snapshot(sandbox);
      await expect(createProject(vault, { name: "beta", description: "x" })).rejects.toThrow(/already exists/);
      expect(await snapshot(sandbox)).toEqual(before);
    },
  );

  it("createProject accepts a folder without project files", async () => {
    await fs.mkdir(path.join(vault, "beta"));
    await fs.writeFile(path.join(vault, "beta", "notes.md"), "mine");
    await createProject(vault, { name: "beta", description: "x" });
    expect(await fs.readFile(path.join(vault, "beta", "notes.md"), "utf-8")).toBe("mine");
    expect(await exists(path.join(vault, "beta", "Board.md"))).toBe(true);
  });

  it("createProject refuses the same name in another case where the filesystem ignores case", async (ctx) => {
    if (!(await exists(path.join(vault, "ALPHA")))) ctx.skip();
    const before = await snapshot(sandbox);
    await expect(createProject(vault, { name: "Alpha", description: "new" })).rejects.toThrow(/already exists/);
    expect(await snapshot(sandbox)).toEqual(before);
  });

  it("rejects project names escaping the vault", async () => {
    await expect(addTask(vault, { project: "../../etc", title: "x" })).rejects.toThrow(/outside/);
  });
});

describe("updateProject", () => {
  it("updates dashboard frontmatter and appends context to README", async () => {
    await updateProject(vault, { project: "alpha", status: "Paused", context: "Extra notes" });
    const dashboard = await fs.readFile(path.join(vault, "alpha", "!Project Dashboard.md"), "utf-8");
    expect(dashboard).toContain("status: Paused");
    const readme = await fs.readFile(path.join(vault, "alpha", "README.md"), "utf-8");
    expect(readme).toContain("Extra notes");
  });

  describe("without a dashboard to write to", () => {
    const dashboard = () => path.join(vault, "alpha", "!Project Dashboard.md");

    it.each([
      ["is missing", () => fs.rm(dashboard())],
      ["has no properties", () => fs.writeFile(dashboard(), "# alpha\n")],
    ])("refuses the fields that have no place and changes nothing when it %s", async (_, breakIt) => {
      await breakIt();
      const before = await snapshot(vault);
      await expect(updateProject(vault, {
        project: "alpha", description: "New", status: "Paused", repository: "r", localPath: "/l", context: "Extra notes",
      })).rejects.toThrow(/no place for status, repository, localPath/);
      expect(await snapshot(vault)).toEqual(before);
    });

    it("saves the description and context in README", async () => {
      await fs.rm(dashboard());
      await updateProject(vault, { project: "alpha", description: "New words", context: "Extra notes" });
      const readme = await fs.readFile(path.join(vault, "alpha", "README.md"), "utf-8");
      expect(readme).toContain("New words");
      expect(readme).toContain("Extra notes");
    });

    it("refuses a description when README has no place for it either", async () => {
      await fs.rm(dashboard());
      await fs.rm(path.join(vault, "alpha", "README.md"));
      await expect(updateProject(vault, { project: "alpha", description: "New" })).rejects.toThrow(/no place for description/);
    });
  });
});

describe("notes with Windows line endings", () => {
  const toCrlf = async (...file: string[]) => {
    const p = path.join(vault, ...file);
    await fs.writeFile(p, (await fs.readFile(p, "utf-8")).replace(/\n/g, "\r\n"));
    return p;
  };
  const expectCrlfOnly = (text: string) => expect(text.replace(/\r\n/g, "")).not.toMatch(/[\r\n]/);

  it("project status is saved and read", async () => {
    await toCrlf("alpha", "!Project Dashboard.md");
    await archiveProject(vault, { project: "alpha" });
    const text = await fs.readFile(path.join(vault, "_archive", "alpha", "!Project Dashboard.md"), "utf-8");
    expect(text).toContain("\r\nstatus: Archived\r\n");
    expectCrlfOnly(text);
    await restoreProject(vault, { project: "alpha" });
    await updateProject(vault, { project: "alpha", status: "Paused", localPath: "/code/alpha" });
    expect(parse(await getProject(vault, { name: "alpha" })).frontmatter.status).toBe("Paused");
  });

  it("a board keeps its cards and columns", async () => {
    await addTask(vault, { project: "alpha", title: "one" });
    const board = await toCrlf("alpha", "Board.md");
    const note = await toCrlf("alpha", "TASK-001 - one.md");
    await addTask(vault, { project: "alpha", title: "two" });
    await updateTask(vault, { project: "alpha", taskId: 1, status: "Done", actual: "2h" });
    const text = await fs.readFile(board, "utf-8");
    expect(text.match(/^## /gm)).toHaveLength(4);
    expectCrlfOnly(text);
    expect(parse(await listTasks(vault, { project: "alpha" })).tasks.map((t: any) => [t.id, t.status])).toEqual([[1, "Done"], [2, "Backlog"]]);
    expect(await fs.readFile(note, "utf-8")).toMatch(/\r\nactual: 2h\r\ncompleted: [\d-]+\r\n---\r\n/);
  });

  it("README keeps its line endings", async () => {
    const readme = await toCrlf("alpha", "README.md");
    await updateProject(vault, { project: "alpha", description: "New words", context: "Extra\nnotes" });
    const text = await fs.readFile(readme, "utf-8");
    expect(text).toContain("\r\nNew words\r\n");
    expect(text).toContain("\r\nExtra\r\nnotes\r\n");
    expectCrlfOnly(text);
  });

  it("bugs, decisions and summaries are read and closed", async () => {
    await addBug(vault, { project: "alpha", title: "Broken", description: "d" });
    const bug = await toCrlf("alpha", "BUG - Broken.md");
    await closeBug(vault, { project: "alpha", title: "Broken", resolution: "fixed it" });
    const closedBug = await fs.readFile(bug, "utf-8");
    expect(closedBug).toContain("**Status:** Closed\r\n");
    expect(closedBug).toContain("## Resolution\r\nfixed it\r\n");
    expectCrlfOnly(closedBug);

    await addDecision(vault, { project: "alpha", title: "Use X", context: "why", decision: "what", consequences: "then" });
    const [name] = await fs.readdir(path.join(vault, "alpha", "Decisions"));
    const decision = await toCrlf("alpha", "Decisions", name);
    expect(parse(await getDecision(vault, { project: "alpha", id: 1 }))).toMatchObject({ context: "why", decision: "what" });
    await closeDecision(vault, { project: "alpha", id: 1, reason: "costs $& more" });
    const closed = await fs.readFile(decision, "utf-8");
    expect(closed).toContain("## Close Reason\r\ncosts $& more\r\n");
    expectCrlfOnly(closed);

    const id = parse(await addSessionSummary(vault, { project: "alpha", completed: ["work"], nextSteps: ["rest"] })).sessionId;
    await toCrlf("alpha", "Sessions", `Summary-${id}.md`);
    expect(parse(await getResumeContext(vault, { project: "alpha" })).latestSummary).toMatchObject({ completed: ["work"], nextSteps: ["rest"] });
  });

  it("one pasted Windows line does not change the rest of a note", async () => {
    const board = path.join(vault, "alpha", "Board.md");
    await fs.appendFile(board, "\n## Custom\npasted\r\nplain\n");
    await addTask(vault, { project: "alpha", title: "one" });
    const text = await fs.readFile(board, "utf-8");
    expect(text.match(/\r\n/g)).toHaveLength(1);
    expect(text).toContain("## Custom\npasted\r\nplain\n");
  });

  it("linkEntity keeps line endings of a note without properties", async () => {
    await addTask(vault, { project: "alpha", title: "one" });
    const note = path.join(vault, "alpha", "TASK-001 - one.md");
    await fs.writeFile(note, "# plain\r\n");
    await linkEntity(vault, { project: "alpha", entity: "TASK-1", commits: ["abc1234"] });
    expect(await fs.readFile(note, "utf-8")).toBe('---\r\ncommits: ["abc1234"]\r\n---\r\n# plain\r\n');
  });

  it("linkEntity adds to the properties, not a second block", async () => {
    await addTask(vault, { project: "alpha", title: "one" });
    const note = await toCrlf("alpha", "TASK-001 - one.md");
    await linkEntity(vault, { project: "alpha", entity: "TASK-1", commits: ["abc1234"] });
    await linkEntity(vault, { project: "alpha", entity: "TASK-1", commits: ["def5678"] });
    const text = await fs.readFile(note, "utf-8");
    expect(text.match(/^commits:.*$/gm)).toEqual(['commits: ["abc1234", "def5678"]']);
    expect(text.startsWith("---\r\npriority:")).toBe(true);
    expectCrlfOnly(text);
  });
});

it("updateTask does not report the time spent as saved when the note has no properties", async () => {
  await addTask(vault, { project: "alpha", title: "one" });
  await fs.writeFile(path.join(vault, "alpha", "TASK-001 - one.md"), "# plain\n");
  const result = parse(await updateTask(vault, { project: "alpha", taskId: 1, status: "Done", actual: "2h" }));
  expect(result.actual).toBeNull();
  expect(result.message).toMatch(/not saved/);
});

describe("archive / restore / delete", () => {
  it("archiveProject moves project into _archive and marks status", async () => {
    await archiveProject(vault, { project: "alpha" });
    expect(await exists(path.join(vault, "_archive", "alpha"))).toBe(true);
    expect(await exists(path.join(vault, "alpha"))).toBe(false);
    const dashboard = await fs.readFile(path.join(vault, "_archive", "alpha", "!Project Dashboard.md"), "utf-8");
    expect(dashboard).toContain("status: Archived");
  });

  it("restoreProject moves it back and marks status", async () => {
    await archiveProject(vault, { project: "alpha" });
    await restoreProject(vault, { project: "alpha" });
    expect(await exists(path.join(vault, "alpha", "Board.md"))).toBe(true);
    const dashboard = await fs.readFile(path.join(vault, "alpha", "!Project Dashboard.md"), "utf-8");
    expect(dashboard).toContain("status: Active");
  });

  it("archive and restore report a status that could not be saved", async () => {
    await fs.chmod(path.join(vault, "alpha", "!Project Dashboard.md"), 0o000);
    await expect(archiveProject(vault, { project: "alpha" })).rejects.toThrow(/Moved to .*_archive\/alpha".*EACCES/);
    // Restoring reads the dashboard first: it says where the project belongs
    await expect(restoreProject(vault, { project: "alpha" })).rejects.toThrow(/EACCES/);
    expect(await exists(path.join(vault, "alpha"))).toBe(false);
    await fs.chmod(path.join(vault, "_archive", "alpha", "!Project Dashboard.md"), 0o444);
    await expect(restoreProject(vault, { project: "alpha" })).rejects.toThrow(/Moved to .*vault\/alpha".*EACCES/);
  });

  it("archiveProject refuses a relative symlink, which would lead nowhere from the archive", async () => {
    await fs.mkdir(path.join(sandbox, "real"));
    await fs.writeFile(path.join(sandbox, "real", "README.md"), "# keep");
    await fs.symlink("../real", path.join(vault, "plink"));
    await expect(archiveProject(vault, { project: "plink" })).rejects.toThrow(/relative symlink/);
    expect(await exists(path.join(vault, "plink", "README.md"))).toBe(true);
  });

  it("listProjects does not show service folders, whatever they hold", async () => {
    for (const dir of [".trash", ".github", "Sessions", "_Archive", "_Archive/.trash"]) { // on macOS "_Archive" is "_archive"
      await fs.mkdir(path.join(vault, dir), { recursive: true });
      await fs.writeFile(path.join(vault, dir, "README.md"), "# x\n");
    }
    const names = async () => parse(await listProjects(vault, { includeArchived: true })).projects.map((p: any) => p.name);
    expect(await names()).toEqual(["alpha"]);
    for (const dir of [".dotfiles", "_archive/.old"]) { // older versions could create such projects
      await fs.mkdir(path.join(vault, dir), { recursive: true });
      await fs.writeFile(path.join(vault, dir, "!Project Dashboard.md"), "# x\n");
    }
    expect((await names()).sort()).toEqual([".dotfiles", ".old", "alpha"]);
  });

  it("listProjects shows projects that have only a README or a board, archived ones too", async () => {
    for (const [dir, file] of [["readme", "README.md"], ["board", "Board.md"], ["alpha/kid", "Board.md"], ["plain", "note.md"]]) {
      await fs.mkdir(path.join(vault, dir), { recursive: true });
      await fs.writeFile(path.join(vault, dir, file), "# x\n");
    }
    const list = async () => parse(await listProjects(vault, { includeArchived: true })).projects;
    const before = await list();
    expect(before.map((p: any) => p.name).sort()).toEqual(["alpha", "board", "readme"]);
    expect(before.find((p: any) => p.name === "alpha").subprojects.map((p: any) => p.name)).toEqual(["kid"]);
    await archiveProject(vault, { project: "readme" });
    expect((await list()).find((p: any) => p.name === "readme")).toMatchObject({ archived: true, status: "Archived" });
  });

  it("archive and restore work without a dashboard", async () => {
    await fs.rm(path.join(vault, "alpha", "!Project Dashboard.md"));
    await archiveProject(vault, { project: "alpha" });
    await restoreProject(vault, { project: "alpha" });
    expect(await exists(path.join(vault, "alpha", "Board.md"))).toBe(true);
  });

  it("deleteProject removes an archived project", async () => {
    await archiveProject(vault, { project: "alpha" });
    await deleteProject(vault, { project: "alpha" });
    expect(await exists(path.join(vault, "_archive", "alpha"))).toBe(false);
  });

  describe("names that do not point at one project", () => {
    beforeEach(async () => {
      await createProject(vault, { name: "old", description: "x" });
      await archiveProject(vault, { project: "old" });
      await fs.writeFile(path.join(sandbox, "outside.md"), "outside");
    });

    it.each([
      [{ project: "" }],
      [{ project: "." }],
      [{ project: ".." }],
      [{ project: "../alpha" }],
      [{ project: "old/.." }],
      [{ project: "", fromArchive: false }],
      [{ project: ".", fromArchive: false }],
      [{ project: "..", fromArchive: false }],
      [{ project: "alpha/../..", fromArchive: false }],
      [{ project: "_archive", fromArchive: false }],
      [{ project: "alpha/../_archive/", fromArchive: false }],
      [{ project: "_Archive", fromArchive: false }],
    ])("deleteProject refuses %j", async (args) => {
      const before = await snapshot(sandbox);
      await expect(deleteProject(vault, args)).rejects.toThrow(/outside|whole archive/);
      expect(await snapshot(sandbox)).toEqual(before);
    });

    // "../_archive/old" is inside the archive, but the same name joined onto the vault is not
    it.each(["", ".", "..", "../alpha", "old/../../alpha", "../_archive/old"])("restoreProject refuses %j", async (project) => {
      await fs.mkdir(path.join(sandbox, "_archive"));
      const before = await snapshot(sandbox);
      await expect(restoreProject(vault, { project })).rejects.toThrow(/outside/);
      expect(await snapshot(sandbox)).toEqual(before);
    });
  });

  it.each([
    [{ project: "alpha/Sessions", fromArchive: false }],
    [{ project: ".obsidian", fromArchive: false }],
    [{ project: "plain", fromArchive: false }],
    [{ project: "old/Sessions" }],
  ])("deleteProject refuses %j, a folder that is not a project", async (args) => {
    await createProject(vault, { name: "old", description: "x" });
    await archiveProject(vault, { project: "old" });
    for (const dir of [".obsidian", "plain", "alpha/Sessions", "_archive/old/Sessions"]) {
      await fs.mkdir(path.join(vault, dir), { recursive: true });
      await fs.writeFile(path.join(vault, dir, "note.md"), "keep");
    }
    const before = await snapshot(vault);
    await expect(deleteProject(vault, args)).rejects.toThrow(/not a project/);
    expect(await snapshot(vault)).toEqual(before);
  });

  it.each(["alpha/Sessions", "plain", "_archive", "_archive/old", "_Archive/old"])("archiveProject refuses %j", async (project) => {
    await createProject(vault, { name: "old", description: "x" });
    await archiveProject(vault, { project: "old" });
    await fs.mkdir(path.join(vault, "alpha", "Sessions"), { recursive: true });
    await fs.writeFile(path.join(vault, "alpha", "Sessions", "note.md"), "keep");
    await fs.mkdir(path.join(vault, "plain"));
    const before = await snapshot(vault);
    await expect(archiveProject(vault, { project })).rejects.toThrow(/not a project|already in the archive|not found/);
    expect(await snapshot(vault)).toEqual(before);
  });

  it.each(["_archive", "_Archive", "Sessions"])("createProject refuses the name %j, which the tools use themselves", async (name) => {
    await expect(createProject(vault, { name, description: "x" })).rejects.toThrow(/reserved/);
    await expect(createProject(vault, { name, description: "x", parent: "alpha" })).rejects.toThrow(/reserved/);
    expect(await exists(path.join(vault, name))).toBe(false);
  });

  describe("a subproject", () => {
    const archived = (name: string) => path.join(vault, "_archive", name);
    beforeEach(async () => {
      await createProject(vault, { name: "kid", description: "of alpha", parent: "alpha" });
    });

    it("comes back to its parent", async () => {
      await archiveProject(vault, { project: "kid" });
      expect(await exists(path.join(vault, "alpha", "kid"))).toBe(false);
      const { restoredPath } = parse(await restoreProject(vault, { project: "kid" }));
      expect(restoredPath).toBe(path.join(vault, "alpha", "kid"));
      expect(await exists(path.join(vault, "alpha", "kid", "Board.md"))).toBe(true);
      expect(await exists(path.join(vault, "kid"))).toBe(false);
    });

    it("comes back to its parent when the vault path is relative", async () => {
      const relative = path.relative(process.cwd(), vault);
      await archiveProject(relative, { project: "kid" });
      await restoreProject(relative, { project: "kid" });
      expect(await exists(path.join(vault, "alpha", "kid", "Board.md"))).toBe(true);
    });

    it("does not block archiving its parent, and comes back after it", async () => {
      await archiveProject(vault, { project: "alpha/kid" });
      await archiveProject(vault, { project: "alpha" });
      expect((await fs.readdir(path.join(vault, "_archive"))).sort()).toEqual(["alpha", "kid"]);
      await restoreProject(vault, { project: "alpha" });
      expect(await exists(path.join(vault, "alpha", "kid"))).toBe(false);
      await restoreProject(vault, { project: "kid" });
      expect(await fs.readdir(path.join(vault, "_archive"))).toEqual([]);
      expect(await exists(path.join(vault, "alpha", "kid", "Board.md"))).toBe(true);
    });

    it("comes back to the top, and the answer says so, when its parent is gone", async () => {
      await archiveProject(vault, { project: "kid" });
      await deleteProject(vault, { project: "alpha", fromArchive: false });
      const { restoredPath, message } = parse(await restoreProject(vault, { project: "kid" }));
      expect(restoredPath).toBe(path.join(vault, "kid"));
      expect(message).toMatch(/"alpha" is not in the vault/);
      expect(await exists(path.join(vault, "kid", "Board.md"))).toBe(true);
    });

    it("without a dashboard comes back to the top, and archiving says so", async () => {
      await fs.rm(path.join(vault, "alpha", "kid", "!Project Dashboard.md"));
      expect(parse(await archiveProject(vault, { project: "kid" })).message).toMatch(/top of the vault/);
      const restored = parse(await restoreProject(vault, { project: "kid" }));
      expect(restored.restoredPath).toBe(path.join(vault, "kid"));
      expect(restored.message).toMatch(/does not say where it was/);
    });

    it.each(["Dancin'", "'90s \"live\": #1", "Проект"])("keeps the name %j, its own and its parent's", async (name) => {
      await fs.rename(path.join(vault, "alpha"), path.join(vault, name));
      await fs.rename(path.join(vault, name, "kid"), path.join(vault, name, name));
      await archiveProject(vault, { project: `${name}/${name}` });
      expect(parse(await restoreProject(vault, { project: name })).restoredPath).toBe(path.join(vault, name, name));
      await archiveProject(vault, { project: name });
      expect(parse(await restoreProject(vault, { project: name })).restoredPath).toBe(path.join(vault, name));
    });

    it("renamed in the archive comes back to its parent under the new name", async () => {
      await archiveProject(vault, { project: "kid" });
      await createProject(vault, { name: "kid", description: "second", parent: "alpha" });
      await expect(restoreProject(vault, { project: "kid" })).rejects.toThrow(/Rename .*_archive\/kid/);
      await fs.rename(archived("kid"), archived("kid-2025"));
      expect(parse(await restoreProject(vault, { project: "kid-2025" })).restoredPath).toBe(path.join(vault, "alpha", "kid-2025"));
    });

    it("whose parent is gone keeps the name it has in the archive", async () => {
      await createProject(vault, { name: "beta", description: "x" });
      await createProject(vault, { name: "kid", description: "of beta", parent: "beta" });
      await archiveProject(vault, { project: "alpha/kid" });
      await archiveProject(vault, { project: "beta/kid" });
      await deleteProject(vault, { project: "beta", fromArchive: false });
      await createProject(vault, { name: "kid", description: "at the top" });
      expect(parse(await restoreProject(vault, { project: "kid (beta)" })).restoredPath).toBe(path.join(vault, "kid (beta)"));
    });

    it("comes back when the dashboard does not end with a line break", async () => {
      await fs.writeFile(path.join(vault, "alpha", "kid", "!Project Dashboard.md"), "---\nstatus: Active\n---");
      await archiveProject(vault, { project: "kid" });
      expect(parse(await restoreProject(vault, { project: "kid" })).restoredPath).toBe(path.join(vault, "alpha", "kid"));
    });

    it("archived together with its parent is not torn out to the top", async () => {
      await archiveProject(vault, { project: "alpha" });
      await fs.mkdir(path.join(archived("alpha"), "Sessions"), { recursive: true });
      const before = await fs.readdir(archived("alpha"));
      await expect(restoreProject(vault, { project: "alpha/kid" })).rejects.toThrow(/Restore "alpha" first/);
      await expect(restoreProject(vault, { project: "alpha/Sessions" })).rejects.toThrow(/not a project/);
      expect(await fs.readdir(archived("alpha"))).toEqual(before);
      await createProject(vault, { name: "alpha", description: "new" });
      expect(parse(await restoreProject(vault, { project: "alpha/kid" })).restoredPath).toBe(path.join(vault, "alpha", "kid"));
    });

    it("that cannot be read is not called a folder without a dashboard", async () => {
      await fs.chmod(path.join(vault, "alpha", "kid"), 0o000);
      try {
        await expect(deleteProject(vault, { project: "alpha/kid", fromArchive: false })).rejects.toThrow(/EACCES/);
      } finally {
        await fs.chmod(path.join(vault, "alpha", "kid"), 0o755);
      }
    });

    it("shares its name with another one and both survive", async () => {
      await createProject(vault, { name: "beta", description: "x" });
      await createProject(vault, { name: "kid", description: "of beta", parent: "beta" });
      await archiveProject(vault, { project: "alpha/kid" });
      const { archivedPath } = parse(await archiveProject(vault, { project: "beta/kid" }));
      expect(archivedPath).toBe(archived("kid (beta)"));
      await restoreProject(vault, { project: "kid (beta)" });
      await restoreProject(vault, { project: "kid" });
      for (const parent of ["alpha", "beta"]) {
        expect(await fs.readFile(path.join(vault, parent, "kid", "README.md"), "utf-8")).toContain(`of ${parent}`);
      }
    });

    it("does not replace a new project that took its place", async () => {
      await archiveProject(vault, { project: "kid" });
      await fs.mkdir(path.join(vault, "alpha", "kid")); // an empty folder is replaced by rename without an error
      const before = await fs.readdir(path.join(vault, "_archive"));
      await expect(restoreProject(vault, { project: "kid" })).rejects.toThrow(/already exists/);
      expect(await fs.readdir(path.join(vault, "_archive"))).toEqual(before);
    });

    it.each(["../../kid", "../kid", ".", "link/kid", ".trash/kid", "_archive/other/kid", "alpha/Sessions/kid", "/etc/kid"])(
      "goes to the top when archived-from was edited to %j", async (place) => {
        await fs.mkdir(path.join(sandbox, "outside"));
        await fs.symlink(path.join(sandbox, "outside"), path.join(vault, "link"));
        for (const dir of [".trash", "_archive/other", "alpha/Sessions"]) await fs.mkdir(path.join(vault, dir), { recursive: true });
        await archiveProject(vault, { project: "kid" });
        const dashboard = path.join(archived("kid"), "!Project Dashboard.md");
        const text = await fs.readFile(dashboard, "utf-8");
        await fs.writeFile(dashboard, text.replace(/^archived-from:.*$/m, `archived-from: ${place}`));
        const { restoredPath, message } = parse(await restoreProject(vault, { project: "kid" }));
        expect(restoredPath).toBe(path.join(vault, "kid"));
        expect(message).toMatch(/at the top of the vault: its parent .* is not in the vault or is a folder that lookups skip/);
        expect(await fs.readdir(path.join(sandbox, "outside"))).toEqual([]);
      });
  });

  it("names come from the disk, not from the way the caller spells them", async (ctx) => {
    const name = "Край".normalize("NFC");
    await createProject(vault, { name: "beta", description: "x" });
    for (const parent of ["alpha", "beta"]) await createProject(vault, { name, description: "x", parent });
    if (!(await exists(path.join(vault, "ALPHA", name.normalize("NFD"))))) ctx.skip(); // Linux: another folder
    await archiveProject(vault, { project: `alpha/${name.normalize("NFD").toUpperCase()}` });
    await archiveProject(vault, { project: `beta/${name}` });
    expect((await fs.readdir(path.join(vault, "_archive"))).sort()).toEqual([name, `${name} (beta)`]);
    await restoreProject(vault, { project: `${name.normalize("NFD")} (Beta)` });
    const inBeta = (await fs.readdir(path.join(vault, "beta"))).filter(f => !/\./.test(f));
    expect(inBeta).toEqual([name]);
  });

  it("a folder without a dashboard that is already in the archive can be taken back", async () => {
    await fs.mkdir(path.join(vault, "_archive", "plain"), { recursive: true });
    await restoreProject(vault, { project: "plain" });
    expect(await exists(path.join(vault, "plain"))).toBe(true);
  });

  it("restoring what was archived inside a project does not follow a symlink out of the vault", async () => {
    await createProject(vault, { name: "kid", description: "x", parent: "alpha" });
    await archiveProject(vault, { project: "alpha" });
    await fs.mkdir(path.join(sandbox, "outside"));
    await fs.symlink(path.join(sandbox, "outside"), path.join(vault, "alpha"));
    await expect(restoreProject(vault, { project: "alpha/kid" })).rejects.toThrow(/nothing was changed/);
    expect(await fs.readdir(path.join(sandbox, "outside"))).toEqual([]);
  });

  it("the list and the lookup by name agree on hidden folders and on \"sessions\"", async () => {
    for (const dir of [".kid", "sessions"]) {
      await fs.mkdir(path.join(vault, "alpha", dir), { recursive: true });
      await fs.writeFile(path.join(vault, "alpha", dir, "README.md"), "# x");
    }
    const listed = JSON.stringify(parse(await listProjects(vault, {})));
    expect(listed).not.toContain(".kid");
    expect(listed).toContain("sessions");
    await expect(archiveProject(vault, { project: ".kid" })).rejects.toThrow(/not found/);
    await archiveProject(vault, { project: "sessions" });
    expect(await exists(path.join(vault, "_archive", "sessions"))).toBe(true);
  });

  it("deleteProject and archiveProject do not reach outside the vault through a symlink", async () => {
    await fs.mkdir(path.join(sandbox, "outside", "sub"), { recursive: true });
    await fs.writeFile(path.join(sandbox, "outside", "sub", "README.md"), "# keep");
    await fs.symlink(path.join(sandbox, "outside"), path.join(vault, "link"));
    await expect(deleteProject(vault, { project: "link/sub", fromArchive: false })).rejects.toThrow(/outside the vault/);
    await expect(archiveProject(vault, { project: "link/sub" })).rejects.toThrow(/outside the vault/);
    expect(await fs.readFile(path.join(sandbox, "outside", "sub", "README.md"), "utf-8")).toBe("# keep");
  });

  it("a slash at the end of a name does not lead through a symlink to the real folder", async () => {
    const real = path.join(sandbox, "outside", "real");
    await fs.mkdir(real, { recursive: true });
    await fs.writeFile(path.join(real, "README.md"), "# keep");
    const link = path.join(vault, "plink");
    await fs.symlink(real, link);
    await archiveProject(vault, { project: "plink/" });
    await restoreProject(vault, { project: "plink/" });
    expect(await fs.readlink(link)).toBe(real);
    await deleteProject(vault, { project: "plink/", fromArchive: false });
    expect(await exists(link)).toBe(false);
    expect(await fs.readFile(path.join(real, "README.md"), "utf-8")).toBe("# keep");
  });

  it("a short name does not find a project in a hidden folder", async () => {
    await fs.mkdir(path.join(vault, ".trash", "gone"), { recursive: true });
    await fs.writeFile(path.join(vault, ".trash", "gone", "README.md"), "# gone");
    await expect(archiveProject(vault, { project: "gone" })).rejects.toThrow(/not found/);
    await expect(addTask(vault, { project: "gone", title: "x" })).rejects.toThrow(/not found/);
  });

  it("createProject refuses a parent in the archive", async () => {
    await archiveProject(vault, { project: "alpha" });
    for (const parent of ["_archive", "_archive/alpha"]) {
      await expect(createProject(vault, { name: "x", description: "x", parent })).rejects.toThrow(/in the archive/);
      expect(await exists(path.join(vault, parent, "x"))).toBe(false);
    }
  });

  it("a description of several lines does not add properties", async () => {
    const description = "one\nstatus: Fake\r\n  archived-from: .trash/x";
    await createProject(vault, { name: "multi", description });
    const shown = async () => parse(await getProject(vault, { name: "multi" })).frontmatter;
    expect(await shown()).toMatchObject({ status: "Active", description: "one status: Fake archived-from: .trash/x" });
    await updateProject(vault, { project: "multi", description: `new ${description}` });
    expect(await shown()).toMatchObject({ status: "Active", description: "new one status: Fake archived-from: .trash/x" });
    expect(await fs.readFile(path.join(vault, "multi", "README.md"), "utf-8")).toContain("new one\nstatus: Fake");
  });

  it("a refused archive or restore leaves both copies as they were", async () => {
    await archiveProject(vault, { project: "alpha" });
    await createProject(vault, { name: "alpha", description: "second" });
    const before = await snapshot(sandbox);
    await expect(archiveProject(vault, { project: "alpha" })).rejects.toThrow();
    await expect(restoreProject(vault, { project: "alpha" })).rejects.toThrow();
    expect(await snapshot(sandbox)).toEqual(before);
  });

  it("deleteProject with fromArchive: false removes only that project", async () => {
    await createProject(vault, { name: "beta", description: "x" });
    await deleteProject(vault, { project: "beta", fromArchive: false });
    expect(await exists(path.join(vault, "beta"))).toBe(false);
    expect(await exists(path.join(vault, "alpha", "Board.md"))).toBe(true);
  });

  it("listProjects includeArchived shows archived projects", async () => {
    await archiveProject(vault, { project: "alpha" });
    const without = parse(await listProjects(vault, {}));
    expect(without.projects).toHaveLength(0);
    const withArchived = parse(await listProjects(vault, { includeArchived: true }));
    expect(withArchived.projects).toHaveLength(1);
    expect(withArchived.projects[0].archived).toBe(true);
  });
});

// --- Tasks ---

describe("tasks", () => {
  it("addTask creates file, board entry and auto-increments ids", async () => {
    const first = parse(await addTask(vault, { project: "alpha", title: "First" }));
    const second = parse(await addTask(vault, { project: "alpha", title: "Second" }));
    expect(first.taskId).toBe(1);
    expect(second.taskId).toBe(2);
    const board = await fs.readFile(path.join(vault, "alpha", "Board.md"), "utf-8");
    expect(board).toContain("- [ ] [[TASK-001 - First]]");
    expect(board).toContain("- [ ] [[TASK-002 - Second]]");
  });

  it("addTask sanitizes titles for filenames and wiki-links", async () => {
    await addTask(vault, { project: "alpha", title: "Fix: crash | bad [chars]" });
    const files = await fs.readdir(path.join(vault, "alpha"));
    const taskFile = files.find(f => f.startsWith("TASK-001"));
    expect(taskFile).toBe("TASK-001 - Fix crash bad chars.md");
  });

  it("updateTask moves between columns and marks Done", async () => {
    await addTask(vault, { project: "alpha", title: "Move me" });
    const moved = parse(await updateTask(vault, { project: "alpha", taskId: 1, status: "In Progress" }));
    expect(moved.from).toBe("Backlog");
    await updateTask(vault, { project: "alpha", taskId: 1, status: "Done" });
    const board = await fs.readFile(path.join(vault, "alpha", "Board.md"), "utf-8");
    expect(board).toContain("- [x] [[TASK-001 - Move me]]");
    const files = await fs.readdir(path.join(vault, "alpha"));
    const taskContent = await fs.readFile(path.join(vault, "alpha", files.find(f => f.startsWith("TASK-001"))!), "utf-8");
    expect(taskContent).toMatch(/completed: \d{4}-\d{2}-\d{2}/);
  });

  it("updateTask rejects unknown status", async () => {
    await addTask(vault, { project: "alpha", title: "T" });
    await expect(updateTask(vault, { project: "alpha", taskId: 1, status: "Doing" })).rejects.toThrow(/Invalid status/);
  });

  it("updateTask preserves kanban settings block", async () => {
    await addTask(vault, { project: "alpha", title: "T" });
    const boardPath = path.join(vault, "alpha", "Board.md");
    await fs.appendFile(boardPath, '\n%% kanban:settings\n```\n{"kanban-plugin":"basic"}\n```\n%%\n');
    await updateTask(vault, { project: "alpha", taskId: 1, status: "Review" });
    const board = await fs.readFile(boardPath, "utf-8");
    expect(board).toContain("%% kanban:settings");
    expect(board).toContain("- [ ] [[TASK-001 - T]]");
  });

  it("listTasks returns ids, titles, statuses; supports filter", async () => {
    await addTask(vault, { project: "alpha", title: "A" });
    await addTask(vault, { project: "alpha", title: "B" });
    await updateTask(vault, { project: "alpha", taskId: 2, status: "In Progress" });
    const all = parse(await listTasks(vault, { project: "alpha" }));
    expect(all.tasks).toHaveLength(2);
    expect(all.summary.inProgress).toBe(1);
    const filtered = parse(await listTasks(vault, { project: "alpha", status: "In Progress" }));
    expect(filtered.tasks).toHaveLength(1);
    expect(filtered.tasks[0].title).toBe("B");
  });

  it("finds legacy unpadded task files (TASK-7) by id", async () => {
    // Pre-padding vaults have files like "TASK-7 - Legacy.md" and board links
    // "[[TASK-7 - Legacy]]" — lookups must still resolve them.
    await fs.writeFile(path.join(vault, "alpha", "TASK-7 - Legacy.md"), "---\npriority: low\n---\n# TASK-7: Legacy\n");
    const boardPath = path.join(vault, "alpha", "Board.md");
    const board = await fs.readFile(boardPath, "utf-8");
    await fs.writeFile(boardPath, board.replace("## Backlog", "## Backlog\n- [ ] [[TASK-7 - Legacy]]"));

    const moved = parse(await updateTask(vault, { project: "alpha", taskId: 7, status: "Done" }));
    expect(moved.to).toBe("Done");
    const content = await fs.readFile(path.join(vault, "alpha", "TASK-7 - Legacy.md"), "utf-8");
    expect(content).toMatch(/completed: /);
    await deleteTask(vault, { project: "alpha", taskId: 7 });
    const files = await fs.readdir(path.join(vault, "alpha"));
    expect(files.some(f => /^TASK-0*7 /.test(f))).toBe(false);
  });

  it("concurrent addTask calls get distinct ids and both board entries", async () => {
    await Promise.all([
      addTask(vault, { project: "alpha", title: "One" }),
      addTask(vault, { project: "alpha", title: "Two" }),
    ]);
    const files = (await fs.readdir(path.join(vault, "alpha"))).filter(f => f.startsWith("TASK-"));
    expect(files).toHaveLength(2);
    expect(new Set(files.map(f => f.split(" ")[0])).size).toBe(2);
    const board = await fs.readFile(path.join(vault, "alpha", "Board.md"), "utf-8");
    expect(board).toContain("[[TASK-001 -");
    expect(board).toContain("[[TASK-002 -");
  });

  it("concurrent addDecision calls get distinct ids", async () => {
    const dec = { project: "alpha", context: "c", decision: "d", consequences: "q" };
    const [a, b] = await Promise.all([
      addDecision(vault, { ...dec, title: "One" }),
      addDecision(vault, { ...dec, title: "Two" }),
    ]);
    const ids = [JSON.parse(a.content[0].text).id, JSON.parse(b.content[0].text).id];
    expect(new Set(ids).size).toBe(2);
  });

  it("deleteTask removes file and board line", async () => {
    await addTask(vault, { project: "alpha", title: "Gone" });
    await deleteTask(vault, { project: "alpha", taskId: 1 });
    const files = await fs.readdir(path.join(vault, "alpha"));
    expect(files.some(f => /^TASK-0*1 /.test(f))).toBe(false);
    const board = await fs.readFile(path.join(vault, "alpha", "Board.md"), "utf-8");
    expect(board).not.toContain("TASK-001");
  });
});

// --- Bugs ---

describe("bugs", () => {
  it("addBug creates a sanitized bug file", async () => {
    const res = parse(await addBug(vault, { project: "alpha", title: 'Crash: NPE in "foo"', description: "boom" }));
    expect(res.success).toBe(true);
    expect(await exists(path.join(vault, "alpha", "BUG - Crash NPE in foo.md"))).toBe(true);
  });

  it("closeBug matches partial title and records resolution", async () => {
    await addBug(vault, { project: "alpha", title: "Login broken", description: "d" });
    const res = parse(await closeBug(vault, { project: "alpha", title: "login", resolution: "Fixed the token" }));
    expect(res.success).toBe(true);
    const content = await fs.readFile(path.join(vault, "alpha", "BUG - Login broken.md"), "utf-8");
    expect(content).toContain("**Status:** Closed");
    expect(content).toContain("Fixed the token");
  });

  it("addBug refuses a title that is taken and keeps the old report", async () => {
    await addBug(vault, { project: "alpha", title: "Login: broken", description: "first" });
    await closeBug(vault, { project: "alpha", title: "Login broken", resolution: "Fixed the token" });
    const before = await snapshot(vault);
    await expect(addBug(vault, { project: "alpha", title: "Login: broken", description: "second" }))
      .rejects.toThrow(/already exists.*BUG - Login broken\.md/);
    expect(await snapshot(vault)).toEqual(before);
  });

  const isClosed = async (title: string) =>
    (await fs.readFile(path.join(vault, "alpha", `BUG - ${title}.md`), "utf-8")).includes("**Status:** Closed");

  it("closeBug prefers the exact title to a longer one that contains it", async () => {
    for (const title of ["A login crash", "Login", "Login crash"]) await addBug(vault, { project: "alpha", title, description: "d" });
    await closeBug(vault, { project: "alpha", title: "login" });
    expect(await Promise.all(["A login crash", "Login", "Login crash"].map(isClosed))).toEqual([false, true, false]);
  });

  it("closeBug finds a bug by the title it was created with", async () => {
    await addBug(vault, { project: "alpha", title: 'Crash: NPE in "foo"', description: "d" });
    await closeBug(vault, { project: "alpha", title: 'Crash: NPE in "foo"' });
    expect(await isClosed("Crash NPE in foo")).toBe(true);
  });

  it.each(["login", "", " "])("closeBug with %j that fits several bugs closes none of them", async (title) => {
    for (const t of ["Login crash", "Login slow"]) await addBug(vault, { project: "alpha", title: t, description: "d" });
    const before = await snapshot(vault);
    await expect(closeBug(vault, { project: "alpha", title })).rejects.toThrow(title.trim() ? /Login crash.*Login slow/ : /title/i);
    expect(await snapshot(vault)).toEqual(before);
  });

  it("closeBug finds a Cyrillic title whatever Unicode form the file name has", async () => {
    // Finder and some editors store "й" as two characters
    const handMade = "Сбой".normalize("NFD");
    await addBug(vault, { project: "alpha", title: handMade, description: "d" });
    await addBug(vault, { project: "alpha", title: "Сбой входа", description: "d" });
    await closeBug(vault, { project: "alpha", title: "Сбой".normalize("NFC") });
    expect([await isClosed(handMade), await isClosed("Сбой входа")]).toEqual([true, false]);
  });

  it.each([["C#", "Crash on start"], ["???", "Untitled screen crashes"], ["[1]", "Step 1 fails"]])(
    "closeBug with %j does not close a bug that lacks that text", async (asked, title) => {
      await addBug(vault, { project: "alpha", title, description: "d" });
      await expect(closeBug(vault, { project: "alpha", title: asked })).rejects.toThrow(/not found/);
      expect(await isClosed(title)).toBe(false);
    });

  it("closeBug reads the whole file name, .md inside it included", async () => {
    await addBug(vault, { project: "alpha", title: "README.md typo", description: "d" });
    const [shown] = parse(await getProject(vault, { name: "alpha" })).bugs;
    expect(shown.title).toBe("README.md typo");
    await closeBug(vault, { project: "alpha", title: shown.title });
    expect(await isClosed("README.md typo")).toBe(true);
  });

  it("closeBug tells hand-made twins apart by the full name", async () => {
    await addBug(vault, { project: "alpha", title: "Login", description: "d" });
    await fs.copyFile(path.join(vault, "alpha", "BUG - Login.md"), path.join(vault, "alpha", "BUG - Login..md"));
    await closeBug(vault, { project: "alpha", title: "Login" });
    expect([await isClosed("Login"), await isClosed("Login.")]).toEqual([true, false]);
  });

  it("closeBug tells titles apart by letter case where the disk does", async (ctx) => {
    await addBug(vault, { project: "alpha", title: "Login", description: "d" });
    if (await exists(path.join(vault, "alpha", "BUG - login.md"))) ctx.skip(); // macOS: one file
    await addBug(vault, { project: "alpha", title: "login", description: "d" });
    await closeBug(vault, { project: "alpha", title: "login" });
    expect([await isClosed("Login"), await isClosed("login")]).toEqual([false, true]);
  });

  it("closeBug does not report a bug closed when there is no open status to change", async () => {
    await addBug(vault, { project: "alpha", title: "Twice", description: "d" });
    await closeBug(vault, { project: "alpha", title: "Twice", resolution: "Use $' and $& here" });
    const file = path.join(vault, "alpha", "BUG - Twice.md");
    expect(await fs.readFile(file, "utf-8")).toContain("## Resolution\nUse $' and $& here\n");
    const before = await snapshot(vault);
    await expect(closeBug(vault, { project: "alpha", title: "Twice", resolution: "again" })).rejects.toThrow(/no open status/);
    expect(await snapshot(vault)).toEqual(before);
  });

  it("the status of a bug is its status line, not a line quoted in the text", async () => {
    await addBug(vault, { project: "alpha", title: "Shut", description: "quote: **Status:** Open" });
    await addBug(vault, { project: "alpha", title: "Live", description: "quote: **Status:** Closed" });
    await closeBug(vault, { project: "alpha", title: "Shut" });
    await expect(closeBug(vault, { project: "alpha", title: "Shut" })).rejects.toThrow(/no open status/);
    const note = await fs.readFile(path.join(vault, "alpha", "BUG - Shut.md"), "utf-8");
    expect(note).toMatch(/^- \*\*Status:\*\* Closed\n- \*\*Resolved:\*\* [\d-]+$/m);
    expect(note).toContain("quote: **Status:** Open");

    const { bugs } = parse(await getProject(vault, { name: "alpha" }));
    expect(bugs.map((b: any) => [b.title, b.status]).sort()).toEqual([["Live", "Open"], ["Shut", "Closed"]]);
    expect(parse(await listProjects(vault, {})).projects[0].bugs).toBe(1);
    expect(JSON.stringify(parse(await getResumeContext(vault, { project: "alpha" })))).toContain("Live");
  });

  it.each([
    ["a quote in a sentence above it", "Parent says **Status:** Open since May.\n- **Status:** Closed", "Closed"],
    ["the old status in the same line", "- **Status:** Closed (was **Status:** Open)", "Closed"],
    ["a quoted note above it", "> **Status:** Open\n- **Status:** Closed", "Closed"],
    ["a log line above it", "Status: Closed\n- **Status:** Open", "Open"],
    ["a line changed by hand", "**Priority:** high | **Status:** Closed", "Closed"],
    ["a numbered list", "1. **Status:** Closed", "Closed"],
  ])("bug status: %s", async (_, text, status) => {
    await fs.writeFile(path.join(vault, "alpha", "BUG - X.md"), `# X\n${text}\n`);
    expect(parse(await getProject(vault, { name: "alpha" })).bugs[0].status).toBe(status);
    expect(parse(await listProjects(vault, {})).projects[0].bugs).toBe(status === "Open" ? 1 : 0);
  });

  it("closeBug changes the status line only, and nothing when there is none", async () => {
    const file = path.join(vault, "alpha", "BUG - X.md");
    await fs.writeFile(file, "# X\nupstream - **Status:** Open\n- **Status:** Open (since May)\n");
    await closeBug(vault, { project: "alpha", title: "X" });
    expect(await fs.readFile(file, "utf-8"))
      .toMatch(/^# X\nupstream - \*\*Status:\*\* Open\n- \*\*Status:\*\* Closed \(since May\)\n- \*\*Resolved:\*\* [\d-]+\n$/);
    await fs.writeFile(file, "# X\n**Priority:** high | **Status:** Open | x\n");
    await closeBug(vault, { project: "alpha", title: "X" });
    expect(await fs.readFile(file, "utf-8")).toMatch(/^# X\n\*\*Priority:\*\* high \| \*\*Status:\*\* Closed \| x\n- \*\*Resolved/);
    await fs.writeFile(file, "# X\n- **Status:** Closed (was **Status:** Open)\n");
    await expect(closeBug(vault, { project: "alpha", title: "X" })).rejects.toThrow(/no open status/);
  });

  it("closeBug keeps the resolution when the note has no Next Steps", async () => {
    await fs.writeFile(path.join(vault, "alpha", "BUG - Bare.md"), "# Bare\n**Status:** Open\n");
    await closeBug(vault, { project: "alpha", title: "Bare", resolution: "fixed $& it" });
    expect(await fs.readFile(path.join(vault, "alpha", "BUG - Bare.md"), "utf-8"))
      .toMatch(/^# Bare\n\*\*Status:\*\* Closed\n- \*\*Resolved:\*\* [\d-]+\n\n## Resolution\nfixed \$& it\n$/);
  });

  it("closeBug without a title does not close the only bug", async () => {
    await addBug(vault, { project: "alpha", title: "Only", description: "d" });
    await expect(closeBug(vault, { project: "alpha", title: "" })).rejects.toThrow(/title/i);
    expect(await isClosed("Only")).toBe(false);
  });

  it("closeBug throws for unknown bug", async () => {
    await expect(closeBug(vault, { project: "alpha", title: "nope" })).rejects.toThrow(/not found/);
  });
});

// --- Sessions ---

describe("sessions", () => {
  it("addSession appends entries to a daily file", async () => {
    await addSession(vault, { project: "alpha", goal: "G1", actions: ["did a thing"] });
    await addSession(vault, { project: "alpha", goal: "G2" });
    const files = await fs.readdir(path.join(vault, "alpha", "Sessions"));
    expect(files).toHaveLength(1);
    const content = await fs.readFile(path.join(vault, "alpha", "Sessions", files[0]), "utf-8");
    expect(content).toContain("G1");
    expect(content).toContain("G2");
    expect(content).toContain("- did a thing");
  });

  it("addSessionSummary keeps every summary, the latest one stays the latest", async () => {
    vi.useFakeTimers({ now: new Date("2026-05-01T10:30:27.500Z"), toFake: ["Date"] });
    try {
      const ids = [];
      for (const n of [1, 2, 3]) ids.push(parse(await addSessionSummary(vault, { project: "alpha", completed: [`work ${n}`] })).sessionId);
      expect(ids).toEqual(["2026-05-01T10-30-27", "2026-05-01T10-30-28", "2026-05-01T10-30-29"]);
    } finally {
      vi.useRealTimers();
    }
    expect(await fs.readdir(path.join(vault, "alpha", "Sessions"))).toHaveLength(3);
    expect(parse(await getResumeContext(vault, { project: "alpha" })).latestSummary.completed).toEqual(["work 3"]);
  });

  it("addSessionSummary writes structured summary readable by getResumeContext", async () => {
    await addSessionSummary(vault, {
      project: "alpha",
      completed: ["shipped X"],
      blockers: ["waiting for review"],
      nextSteps: ["do Y"],
      linkedTasks: ["TASK-1"],
    });
    await addTask(vault, { project: "alpha", title: "Active work" });
    await updateTask(vault, { project: "alpha", taskId: 1, status: "In Progress" });

    const ctx = parse(await getResumeContext(vault, { project: "alpha" }));
    expect(ctx.latestSummary.completed).toEqual(["shipped X"]);
    expect(ctx.latestSummary.blockers).toEqual(["waiting for review"]);
    expect(ctx.activeTasks).toHaveLength(1);
    expect(ctx.suggestedAction).toBe("Resolve blocker: waiting for review");
  });

  it("getResumeContext suggests continuing in-progress work when no blockers", async () => {
    await addTask(vault, { project: "alpha", title: "Current" });
    await updateTask(vault, { project: "alpha", taskId: 1, status: "In Progress" });
    const ctx = parse(await getResumeContext(vault, { project: "alpha" }));
    expect(ctx.suggestedAction).toBe("Continue: Current");
  });
});

// --- Decisions ---

describe("decisions", () => {
  const dec = { project: "alpha", title: "Use SQLite", context: "ctx", decision: "dec", consequences: "cons" };

  it("addDecision creates DEC-001 with frontmatter; getDecision reads it back", async () => {
    const created = parse(await addDecision(vault, dec));
    expect(created.id).toBe("DEC-001");
    const got = parse(await getDecision(vault, { project: "alpha", id: 1 }));
    expect(got.title).toBe("Use SQLite");
    expect(got.status).toBe("Active");
    expect(got.context).toBe("ctx");
  });

  it("closeDecision marks status Closed with reason", async () => {
    await addDecision(vault, dec);
    await closeDecision(vault, { project: "alpha", id: 1, reason: "obsolete" });
    const got = parse(await getDecision(vault, { project: "alpha", id: 1 }));
    expect(got.status).toBe("Closed");
  });

  it("closeDecision and supersedeDecision read the status from the properties, not from the text", async () => {
    await addDecision(vault, { project: "alpha", title: "Quoted", context: "it was\nstatus: Active", decision: "d" });
    const dir = path.join(vault, "alpha", "Decisions");
    const name = (await fs.readdir(dir)).find(f => f.includes("Quoted"))!;
    const id = Number(name.match(/^DEC-(\d+)/)![1]);
    const file = path.join(dir, name);
    await fs.writeFile(file, (await fs.readFile(file, "utf-8")).replace("status: Active", 'status:  "Active"'));
    await closeDecision(vault, { project: "alpha", id });
    expect(parse(await getDecision(vault, { project: "alpha", id })).status).toBe("Closed");
    const closed = await fs.readFile(file, "utf-8");
    expect(closed).toContain("it was\nstatus: Active");
    await expect(closeDecision(vault, { project: "alpha", id })).rejects.toThrow(/not active/);
    await supersedeDecision(vault, { project: "alpha", id, newTitle: "N", newContext: "c", newDecision: "d", newConsequences: "q" });
    expect(await fs.readFile(file, "utf-8")).toContain("it was\nstatus: Active");
  });

  it("closeDecision keeps the reason without a Consequences section and refuses a decision that is not active", async () => {
    await addDecision(vault, { project: "alpha", title: "Bare", context: "c", decision: "d" });
    const dir = path.join(vault, "alpha", "Decisions");
    const file = path.join(dir, (await fs.readdir(dir)).find(f => f.includes("Bare"))!);
    await fs.writeFile(file, "---\nstatus: Active\n---\n\n## Context\nc\n");
    const id = Number(path.basename(file).match(/^DEC-(\d+)/)![1]);
    await closeDecision(vault, { project: "alpha", id, reason: "obsolete" });
    const closed = await fs.readFile(file, "utf-8");
    expect(closed).toBe("---\nstatus: Closed\n---\n\n## Context\nc\n\n## Close Reason\nobsolete\n");
    await expect(closeDecision(vault, { project: "alpha", id, reason: "again" })).rejects.toThrow(/not active/);
    expect(await fs.readFile(file, "utf-8")).toBe(closed);
  });

  it("supersedeDecision closes old and links both ways", async () => {
    await addDecision(vault, dec);
    const res = parse(await supersedeDecision(vault, {
      project: "alpha", id: 1,
      newTitle: "Use Postgres", newContext: "c", newDecision: "d", newConsequences: "q",
    }));
    expect(res.newId).toBe("DEC-002");
    const oldDec = parse(await getDecision(vault, { project: "alpha", id: 1 }));
    expect(oldDec.status).toBe("Superseded");
    expect(oldDec.links.supersededBy).toBe("DEC-002");
    const newDec = parse(await getDecision(vault, { project: "alpha", id: 2 }));
    expect(newDec.links.supersedes).toBe("DEC-001");
  });

  it("listDecisions filters by status", async () => {
    await addDecision(vault, dec);
    await addDecision(vault, { ...dec, title: "Second" });
    await closeDecision(vault, { project: "alpha", id: 1 });
    const active = parse(await listDecisions(vault, { project: "alpha", status: "Active" }));
    expect(active.decisions).toHaveLength(1);
    expect(active.decisions[0].id).toBe("DEC-002");
  });
});

// --- Linking ---

describe("linkEntity", () => {
  it("merges commits into task frontmatter without duplicates", async () => {
    await addTask(vault, { project: "alpha", title: "Linked" });
    await linkEntity(vault, { project: "alpha", entity: "TASK-1", commits: ["abc1234"] });
    await linkEntity(vault, { project: "alpha", entity: "TASK-1", commits: ["abc1234", "def5678"] });
    const files = await fs.readdir(path.join(vault, "alpha"));
    const content = await fs.readFile(path.join(vault, "alpha", files.find(f => f.startsWith("TASK-001"))!), "utf-8");
    const matches = content.match(/abc1234/g) || [];
    expect(matches).toHaveLength(1);
    expect(content).toContain('"def5678"');
  });

  it("links a bug by its full name", async () => {
    await addBug(vault, { project: "alpha", title: "Broken", description: "d" });
    await linkEntity(vault, { project: "alpha", entity: "BUG - Broken", commits: ["abc1234"] });
    const bug = await fs.readFile(path.join(vault, "alpha", "BUG - Broken.md"), "utf-8");
    expect(bug).toContain('commits: ["abc1234"]');
  });

  it("takes a bug name, not a path to another note", async () => {
    await createProject(vault, { name: "sub", description: "x", parent: "alpha" });
    await fs.writeFile(path.join(vault, "note.md"), "not in the project");
    await fs.writeFile(path.join(sandbox, "outside.md"), "outside");
    const before = await snapshot(sandbox);
    for (const entity of ["BUG - x/../../note", "BUG - x/../../../outside", "BUG - x/../README", "BUG - x/../sub/README"]) {
      await expect(linkEntity(vault, { project: "alpha", entity, commits: ["abc1234"] })).rejects.toThrow(/not a bug name/);
    }
    expect(await snapshot(sandbox)).toEqual(before);
  });

  it("rejects unknown entity formats", async () => {
    await expect(linkEntity(vault, { project: "alpha", entity: "WAT-1" })).rejects.toThrow(/Unknown entity format/);
  });
});

// --- Search ---

describe("search", () => {
  it("finds content in nested projects and session files", async () => {
    await createProject(vault, { name: "nested", description: "x", parent: "alpha" });
    await addSession(vault, { project: "nested", goal: "unique-xyzzy-goal" });
    const res = parse(await search(vault, { query: "unique-xyzzy-goal" }));
    expect(res.count).toBe(1);
    expect(res.results[0].project).toBe(path.join("alpha", "nested", "Sessions"));
  });

  it("tag search matches hashtags", async () => {
    await addBug(vault, { project: "alpha", title: "Tagged", description: "d", priority: "critical" });
    const res = parse(await search(vault, { query: "tag:critical" }));
    expect(res.count).toBe(1);
  });
});

// --- Discovery ---

describe("findProjectByLocalPath", () => {
  it("matches a project by dashboard localPath", async () => {
    await createProject(vault, { name: "located", description: "x", localPath: "/tmp/some/repo" });
    const res = parse(await findProjectByLocalPath(vault, { localPath: "/tmp/some/repo/" }));
    expect(res.found).toBe(true);
    expect(res.matches[0].name).toBe("located");
  });

  it("reports not found for unknown paths", async () => {
    const res = parse(await findProjectByLocalPath(vault, { localPath: "/nowhere" }));
    expect(res.found).toBe(false);
  });
});

// --- Registry ---

describe("handlers registry", () => {
  it("exposes all 24 vault-scoped tools", () => {
    expect(Object.keys(handlers)).toHaveLength(24);
    for (const fn of Object.values(handlers)) {
      expect(typeof fn).toBe("function");
    }
  });
});
