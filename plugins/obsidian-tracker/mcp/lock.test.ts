import { describe, it, expect, vi, beforeAll, beforeEach, afterAll, afterEach } from "vitest";
import { execFile, execFileSync, spawnSync } from "child_process";
import { promisify } from "util";
import fs from "fs/promises";
import path from "path";
import os from "os";

import { CONFIG_DIR, removeLock, takeoverGuard, vaultLockPath, withVaultLock, writeFileAtomic } from "./helpers.js";
import {
  addBug, addDecision, addSession, addSessionSummary, addTask, archiveProject, closeBug, closeDecision, createProject, deleteProject,
  deleteTask, linkEntity, listTasks, restoreProject, supersedeDecision, updateProject, updateTask,
} from "./handlers.js";

const run = promisify(execFile);
const deadPid = spawnSync(process.execPath, ["-e", ""]).pid;

let vault: string;
let alpha: string;

beforeEach(async () => {
  vault = await fs.mkdtemp(path.join(os.tmpdir(), "lock-vault-"));
  alpha = path.join(vault, "alpha");
  await createProject(vault, { name: "alpha", description: "x" }); // also creates the locks folder
});

afterEach(async () => {
  await fs.rm(vault, { recursive: true, force: true });
});

const board = () => fs.readFile(path.join(alpha, "Board.md"), "utf-8");
const exists = (file: string) => fs.lstat(file).then(() => true, () => false);
const pause = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

/** Every file under the vault with its content. */
async function snapshot(): Promise<Record<string, string>> {
  const files = (await fs.readdir(vault, { recursive: true, withFileTypes: true })).filter(e => e.isFile());
  const entries = files.map(async e => {
    const file = path.join(e.parentPath, e.name);
    return [path.relative(vault, file), await fs.readFile(file, "utf-8")] as const;
  });
  return Object.fromEntries((await Promise.all(entries)).sort());
}

/** Hold the lock until the returned function is called. */
async function hold(): Promise<() => Promise<void>> {
  let release!: () => void;
  const released = new Promise<void>(resolve => { release = resolve; });
  let done!: Promise<void>;
  await new Promise<void>(entered => {
    done = withVaultLock(vault, async () => { entered(); await released; });
  });
  return () => { release(); return done; };
}

it("tests keep their locks out of the real home", () => {
  expect(CONFIG_DIR.startsWith(os.tmpdir())).toBe(true);
});

describe("several processes on one vault", () => {
  let build: string;

  // Children run plain node, so compile the current sources instead of trusting dist/
  beforeAll(async () => {
    build = await fs.mkdtemp(path.join(os.tmpdir(), "lock-build-"));
    execFileSync(process.execPath, ["node_modules/typescript/bin/tsc", "--outDir", build], { cwd: import.meta.dirname });
    await fs.writeFile(path.join(build, "package.json"), '{"type":"module"}');
  }, 60_000);

  afterAll(() => fs.rm(build, { recursive: true, force: true }));

  /** Run the same module code in n processes, released together by a common start time. */
  function inProcesses(n: number, code: string): Promise<unknown> {
    const script = `
      import fs from "node:fs/promises";
      import * as handlers from ${JSON.stringify(path.join(build, "handlers.js"))};
      import * as helpers from ${JSON.stringify(path.join(build, "helpers.js"))};
      const vault = ${JSON.stringify(vault)}, alpha = ${JSON.stringify(alpha)};
      await new Promise(r => setTimeout(r, ${Date.now() + 700} - Date.now()));
      ${code}
    `;
    return Promise.all(Array.from({ length: n }, () => run(process.execPath, ["--input-type=module", "-e", script])));
  }

  it("parallel addTask: every task has its own number and a card on the board", async () => {
    await inProcesses(2, `
      await Promise.all(Array.from({ length: 10 }, (_, i) =>
        handlers.addTask(vault, { project: "alpha", title: "p" + process.pid + " t" + i })));
    `);
    const files = (await fs.readdir(alpha)).filter(f => f.startsWith("TASK-"));
    expect(files).toHaveLength(20);
    expect(new Set(files.map(f => f.slice(0, 8))).size).toBe(20);
    const cards = (await board()).split("\n").filter(l => l.startsWith("- [ ] [["));
    expect(cards.sort()).toEqual(files.map(f => `- [ ] [[${f.slice(0, -3)}]]`).sort());
  }, 60_000);

  it("lets one process in at a time and gets past abandoned locks", async () => {
    const lock = await vaultLockPath(vault);
    await inProcesses(4, `
      const lock = ${JSON.stringify(lock)}, marker = vault + "/inside";
      for (let i = 0; i < 40; i++) {
        await helpers.withVaultLock(vault, async () => {
          await fs.writeFile(marker, "", { flag: "wx" }); // EEXIST = someone else is inside
          await new Promise(r => setTimeout(r, 1));
          await fs.rm(marker);
        });
        // Leave the lock of a process that died
        await fs.writeFile(lock, "${deadPid}\\ncrashed-" + process.pid + "-" + i, { flag: "wx" })
          .catch(err => { if (err.code !== "EEXIST") throw err; });
      }
    `);
    await fs.rm(lock, { force: true });
  }, 60_000);
});

describe("vault lock", () => {
  it("is one lock for one vault, however its path is spelled", async (ctx) => {
    await fs.symlink(vault, path.join(vault, "link"));
    expect(await vaultLockPath(path.join(vault, "link"))).toBe(await vaultLockPath(vault));
    const upper = path.join(path.dirname(vault), path.basename(vault).toUpperCase());
    if (!(await exists(upper))) ctx.skip();
    expect(await vaultLockPath(upper)).toBe(await vaultLockPath(vault));
  });

  it("is released after success and after a failure", async () => {
    const lock = await vaultLockPath(vault);
    await expect(withVaultLock(vault, async () => { throw new Error("boom"); })).rejects.toThrow("boom");
    expect(await withVaultLock(vault, () => fs.readFile(lock, "utf-8"))).toContain(String(process.pid));
    await expect(fs.stat(lock)).rejects.toThrow(/ENOENT/);
  });

  it("held by a live process: gives up with an error and does not run", async () => {
    const lock = await vaultLockPath(vault);
    await fs.writeFile(lock, `${process.pid}\nother`);
    let ran = false;
    await expect(withVaultLock(vault, async () => { ran = true; }, 150)).rejects.toThrow(/locked/);
    expect(ran).toBe(false);
    expect(await fs.readFile(lock, "utf-8")).toBe(`${process.pid}\nother`);
    await fs.rm(lock);
  });

  async function leaveLock(content: string, age: number): Promise<string> {
    const lock = await vaultLockPath(vault);
    await fs.writeFile(lock, content);
    const then = new Date(Date.now() - age);
    await fs.utimes(lock, then, then);
    return lock;
  }

  // A Mac that slept in the middle of a call makes every lock look old
  it("held for long by a live process: age alone does not free it", async () => {
    const lock = await leaveLock("1\nother", 60_000); // pid 1 runs since boot
    await expect(withVaultLock(vault, async () => "done", 150)).rejects.toThrow(/locked/);
    expect(await fs.readFile(lock, "utf-8")).toBe("1\nother");
    await fs.rm(lock);
  });

  it.each([
    ["left by a dead process", `${deadPid}\nother`, 0],
    ["whose pid now belongs to a process started later", `${process.pid}\nother`, 24 * 3600_000],
    ["cut to nothing by a power loss", "", 0],
  ])("%s: is taken over", async (_name, content, age) => {
    const lock = await leaveLock(content, age);
    expect(await withVaultLock(vault, async () => "done", 150)).toBe("done");
    expect(await exists(lock)).toBe(false);
  });

  it("time asleep does not count as waiting", async () => {
    const lock = await leaveLock("1\nother", 0);
    const waiting = withVaultLock(vault, async () => "done", 10_000).catch(err => err);
    await pause(50);
    const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 3600_000); // woke up an hour later
    const soon = await Promise.race([waiting, pause(1000).then(() => "still waiting")]);
    clock.mockRestore();
    await fs.rm(lock);
    expect(soon).toBe("still waiting");
    expect(await waiting).toBe("done");
  });

  it("is not released by a process that no longer owns it", async () => {
    const lock = await vaultLockPath(vault);
    await withVaultLock(vault, () => fs.writeFile(lock, "1\nnext owner"));
    expect(await fs.readFile(lock, "utf-8")).toBe("1\nnext owner");
    await fs.rm(lock);
  });
});

// Two waiters see one abandoned lock. The race itself is too short to hit by chance,
// so these replay its steps from the slower waiter's side.
describe("taking over an abandoned lock", () => {
  let lock: string;

  beforeEach(async () => {
    lock = await vaultLockPath(vault);
  });

  const abandoned = `${deadPid}\nabandoned`;
  const leftovers = async () => (await fs.readdir(path.dirname(lock))).filter(f => f.startsWith(path.basename(lock)));

  afterEach(async () => {
    for (const f of await leftovers()) await fs.rm(path.join(path.dirname(lock), f));
  });

  it("does not remove a lock that the faster waiter has taken since", async () => {
    await fs.writeFile(lock, `${process.pid}\nfaster`);
    await removeLock(lock, abandoned);
    expect(await fs.readFile(lock, "utf-8")).toBe(`${process.pid}\nfaster`);
  });

  it("does not remove anything while another waiter is doing it", async () => {
    await fs.writeFile(lock, abandoned);
    await fs.writeFile(takeoverGuard(lock, abandoned), `${process.pid}\nother waiter`);
    await removeLock(lock, abandoned);
    expect(await fs.readFile(lock, "utf-8")).toBe(abandoned);
  });

  it("recovers when that other waiter died halfway", async () => {
    await fs.writeFile(lock, abandoned);
    await fs.writeFile(takeoverGuard(lock, abandoned), `${deadPid}\nother waiter`);
    expect(await withVaultLock(vault, async () => "done", 500)).toBe("done");
    expect(await leftovers()).toEqual([]);
  });

  // The guard is a lock too, so the same two rules hold for it
  it("does not remove the guard of a dead waiter while another one is doing it", async () => {
    const guard = takeoverGuard(lock, abandoned);
    const dead = `${deadPid}\nother waiter`;
    await fs.writeFile(lock, abandoned);
    await fs.writeFile(guard, dead);
    await fs.writeFile(takeoverGuard(guard, dead), `${process.pid}\nthird waiter`);
    await removeLock(lock, abandoned);
    expect(await fs.readFile(guard, "utf-8")).toBe(dead);
  });

  it("recovers when the pid of the dead waiter belongs to another process now", async () => {
    const guard = takeoverGuard(lock, abandoned);
    await fs.writeFile(lock, abandoned);
    await fs.writeFile(guard, `${process.pid}\nother waiter`);
    const longAgo = new Date(Date.now() - 24 * 3600_000);
    await fs.utimes(guard, longAgo, longAgo);
    await withVaultLock(vault, async () => "done", 50).catch(() => {}); // may spend its wait on the guard
    expect(await withVaultLock(vault, async () => "done", 50)).toBe("done");
    expect(await leftovers()).toEqual([]);
  });
});

describe("every tool that writes waits for the lock", () => {
  const project = "alpha";

  beforeEach(async () => {
    await addTask(vault, { project, title: "Task" });
    await addBug(vault, { project, title: "Bug", description: "x" });
    await addDecision(vault, { project, title: "Dec", context: "c", decision: "d", consequences: "e" });
    await createProject(vault, { name: "old", description: "x" });
    await archiveProject(vault, { project: "old" });
  });

  it.each<[string, () => Promise<unknown>]>([
    ["createProject", () => createProject(vault, { name: "new", description: "x" })],
    ["addBug", () => addBug(vault, { project, title: "New", description: "x" })],
    ["addSession", () => addSession(vault, { project, goal: "x" })],
    ["addSessionSummary", () => addSessionSummary(vault, { project })],
    ["addTask", () => addTask(vault, { project, title: "New" })],
    ["updateTask", () => updateTask(vault, { project, taskId: 1, status: "Done" })],
    ["deleteTask", () => deleteTask(vault, { project, taskId: 1 })],
    ["closeBug", () => closeBug(vault, { project, title: "Bug" })],
    ["updateProject", () => updateProject(vault, { project, context: "more" })],
    ["addDecision", () => addDecision(vault, { project, title: "New", context: "c", decision: "d", consequences: "e" })],
    ["closeDecision", () => closeDecision(vault, { project, id: 1 })],
    ["supersedeDecision", () => supersedeDecision(vault, { project, id: 1, newTitle: "New", newContext: "c", newDecision: "d", newConsequences: "e" })],
    ["linkEntity", () => linkEntity(vault, { project, entity: "TASK-001", commits: ["abc1234"] })],
    ["archiveProject", () => archiveProject(vault, { project })],
    ["restoreProject", () => restoreProject(vault, { project: "old" })],
    ["deleteProject", () => deleteProject(vault, { project, fromArchive: false })],
  ])("%s", async (_name, call) => {
    const before = await snapshot();
    const release = await hold();
    const running = call();
    await pause(60);
    const during = await snapshot();
    await release();
    await running;
    expect(during).toEqual(before);
    expect(await snapshot()).not.toEqual(before);
  });

});

describe("a project moved while a call waited for its lock", () => {
  /** Queue archiveProject first and then the call, so the call wakes up after the move. */
  async function afterArchive(call: () => Promise<unknown>): Promise<unknown> {
    const release = await hold();
    const archived = archiveProject(vault, { project: "alpha" });
    await pause(60);
    const result = call().then(() => "success", err => err);
    await pause(60);
    await release();
    await archived;
    return result;
  }

  it.each<[string, () => Promise<unknown>]>([
    ["deleteTask", () => deleteTask(vault, { project: "alpha", taskId: 1 })],
    ["updateProject", () => updateProject(vault, { project: "alpha", context: "more" })],
    ["addTask", () => addTask(vault, { project: "alpha", title: "New" })],
    ["createProject in it", () => createProject(vault, { name: "sub", parent: "alpha", description: "x" })],
    ["addSession", () => addSession(vault, { project: "alpha", goal: "x" })],
    ["addSessionSummary", () => addSessionSummary(vault, { project: "alpha" })],
    ["addBug", () => addBug(vault, { project: "alpha", title: "New", description: "x" })],
    ["addDecision", () => addDecision(vault, { project: "alpha", title: "New", context: "c", decision: "d", consequences: "e" })],
    ["deleteProject", () => deleteProject(vault, { project: "alpha", fromArchive: false })],
  ])("%s fails and leaves a namesake alone", async (_name, call) => {
    await createProject(vault, { name: "beta", description: "x" });
    await createProject(vault, { name: "alpha", parent: "beta", description: "namesake" });
    await addTask(vault, { project: "beta/alpha", title: "Namesake" });
    await addTask(vault, { project: "alpha", title: "Own" });
    const namesake = Object.entries(await snapshot()).filter(([f]) => f.startsWith("beta"));

    expect(await afterArchive(call)).toBeInstanceOf(Error);
    const after = await snapshot();
    expect(Object.entries(after).filter(([f]) => f.startsWith("beta"))).toEqual(namesake);
    expect(Object.keys(after)).toContain("_archive/alpha/TASK-001 - Own.md");
    expect(await exists(alpha)).toBe(false);
  });
});

describe("parallel calls in one process", () => {
  it("updateTask: all six cards arrive in Done", async () => {
    for (let i = 0; i < 6; i++) await addTask(vault, { project: "alpha", title: `t${i}` });
    await Promise.all([1, 2, 3, 4, 5, 6].map(taskId => updateTask(vault, { project: "alpha", taskId, status: "Done" })));
    const res = JSON.parse((await listTasks(vault, { project: "alpha", status: "Done" })).content[0].text);
    expect(res.tasks.map((t: any) => t.id)).toEqual([1, 2, 3, 4, 5, 6]);
  });

  it("addSession: no entry is lost", async () => {
    await Promise.all(Array.from({ length: 6 }, (_, i) => addSession(vault, { project: "alpha", goal: `goal-${i}` })));
    const [file] = await fs.readdir(path.join(alpha, "Sessions"));
    const text = await fs.readFile(path.join(alpha, "Sessions", file), "utf-8");
    expect(text.match(/goal-\d/g)?.sort()).toEqual(["goal-0", "goal-1", "goal-2", "goal-3", "goal-4", "goal-5"]);
  });

  // hooks/session-clear.sh appends without the lock; a tool that read the log and wrote it back
  // would drop that entry. A log that can only be written shows that nobody reads it.
  it("addSession only appends to the log", async () => {
    await addSession(vault, { project: "alpha", goal: "first" });
    const [name] = await fs.readdir(path.join(alpha, "Sessions"));
    const file = path.join(alpha, "Sessions", name);
    await fs.chmod(file, 0o200);
    await addSession(vault, { project: "alpha", goal: "second" });
    await fs.chmod(file, 0o644);
    expect((await fs.readFile(file, "utf-8")).match(/first|second/g)).toEqual(["first", "second"]);
  });

  it("updateProject: no context is lost", async () => {
    await Promise.all(Array.from({ length: 6 }, (_, i) => updateProject(vault, { project: "alpha", context: `ctx-${i}` })));
    const readme = await fs.readFile(path.join(alpha, "README.md"), "utf-8");
    expect(readme.match(/ctx-\d/g)?.sort()).toEqual(["ctx-0", "ctx-1", "ctx-2", "ctx-3", "ctx-4", "ctx-5"]);
  });
});

describe("a file that exists but cannot be read is not an empty file", () => {
  /** Run fn while the file is unreadable, then give the content back. */
  async function unreadable(file: string, fn: () => Promise<void>): Promise<string> {
    await fs.chmod(file, 0o200);
    try {
      await fn();
    } finally {
      await fs.chmod(file, 0o644);
    }
    return fs.readFile(file, "utf-8");
  }

  it("board: tasks tools fail and change nothing", async () => {
    await addTask(vault, { project: "alpha", title: "Keep" });
    const before = await board();
    const files = await fs.readdir(alpha);
    const after = await unreadable(path.join(alpha, "Board.md"), async () => {
      await expect(addTask(vault, { project: "alpha", title: "New" })).rejects.toThrow(/EACCES/);
      await expect(updateTask(vault, { project: "alpha", taskId: 1, status: "Done" })).rejects.toThrow(/EACCES/);
      await expect(deleteTask(vault, { project: "alpha", taskId: 1 })).rejects.toThrow(/EACCES/);
    });
    expect(after).toBe(before);
    expect(await fs.readdir(alpha)).toEqual(files);
  });

  it.each(["README.md", "!Project Dashboard.md"])("%s: updateProject fails and changes nothing", async (file) => {
    const before = await snapshot();
    await unreadable(path.join(alpha, file), async () => {
      await expect(updateProject(vault, { project: "alpha", description: "new", context: "more" })).rejects.toThrow(/EACCES/);
    });
    expect(await snapshot()).toEqual(before);
  });

  it("README is not needed to change the status", async () => {
    await unreadable(path.join(alpha, "README.md"), async () => {
      await updateProject(vault, { project: "alpha", status: "Paused" });
    });
    expect(await fs.readFile(path.join(alpha, "!Project Dashboard.md"), "utf-8")).toMatch(/^status: Paused$/m);
  });
});

describe("a note that cannot be written leaves no half-made change", () => {
  it("read-only board: addTask and deleteTask change nothing", async () => {
    await addTask(vault, { project: "alpha", title: "Keep" });
    const before = await snapshot();
    await fs.chmod(path.join(alpha, "Board.md"), 0o444);
    await expect(addTask(vault, { project: "alpha", title: "New" })).rejects.toThrow(/EACCES/);
    await expect(deleteTask(vault, { project: "alpha", taskId: 1 })).rejects.toThrow(/EACCES/);
    expect(await snapshot()).toEqual(before);
  });

  it("read-only decision: supersedeDecision changes nothing", async () => {
    await addDecision(vault, { project: "alpha", title: "Old", context: "c", decision: "d", consequences: "e" });
    const before = await snapshot();
    await fs.chmod(path.join(alpha, "Decisions", "DEC-001 - Old.md"), 0o444);
    await expect(supersedeDecision(vault, { project: "alpha", id: 1, newTitle: "New", newContext: "c", newDecision: "d", newConsequences: "e" })).rejects.toThrow(/EACCES/);
    expect(await snapshot()).toEqual(before);
  });

  it("board linked to a missing file (unmounted disk): the link stays, no task without a card", async () => {
    const link = path.join(alpha, "Board.md");
    await fs.rm(link);
    await fs.symlink(path.join(vault, "unmounted", "Board.md"), link);
    await expect(addTask(vault, { project: "alpha", title: "New" })).rejects.toThrow();
    expect((await fs.lstat(link)).isSymbolicLink()).toBe(true);
    expect((await fs.readdir(alpha)).filter(f => f.startsWith("TASK-"))).toEqual([]);
  });
});

describe("writeFileAtomic", () => {
  it("replaces the content, keeps the mode, leaves no temporary file", async () => {
    const file = path.join(alpha, "note.md");
    await fs.writeFile(file, "old");
    await fs.chmod(file, 0o660);
    const reader = await fs.open(file); // opened the old note: must read all of it, not a mix
    await writeFileAtomic(file, "new");
    expect(await reader.readFile("utf-8")).toBe("old");
    await reader.close();
    expect(await fs.readFile(file, "utf-8")).toBe("new");
    expect((await fs.stat(file)).mode & 0o777).toBe(0o660);
    expect((await fs.readdir(alpha)).filter(f => f.startsWith("."))).toEqual([]);
  });

  it("writes through a symlink instead of replacing it", async () => {
    const real = path.join(vault, "real.md");
    const link = path.join(alpha, "link.md");
    await fs.writeFile(real, "old");
    await fs.symlink(real, link);
    await writeFileAtomic(link, "new");
    expect(await fs.readFile(real, "utf-8")).toBe("new");
    expect((await fs.lstat(link)).isSymbolicLink()).toBe(true);
  });

  it("creates a missing file", async () => {
    await writeFileAtomic(path.join(alpha, "fresh.md"), "text");
    expect(await fs.readFile(path.join(alpha, "fresh.md"), "utf-8")).toBe("text");
  });

  it("a failed replace keeps the old file and cleans up", async () => {
    const dir = path.join(alpha, "is-a-dir");
    await fs.mkdir(dir);
    await expect(writeFileAtomic(dir, "new")).rejects.toThrow();
    expect((await fs.readdir(alpha)).filter(f => f.startsWith("."))).toEqual([]);
  });
});
