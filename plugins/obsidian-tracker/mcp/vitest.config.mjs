import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

// Lock files live in ~/.config/obsidian-tracker. Tests and the processes they start
// get a temporary HOME, so they never touch the real one.
export default {
  test: { env: { HOME: mkdtempSync(path.join(tmpdir(), "tracker-home-")) } },
};
