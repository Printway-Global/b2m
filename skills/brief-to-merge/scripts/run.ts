#!/usr/bin/env bun
/**
 * Runs a Python script of this kit the same way on macOS, Linux and Windows.
 *
 * Usage: bun "$HOME/.claude/skills/brief-to-merge/scripts/run.ts" <script>.py [arguments]        (or node instead of bun)
 *
 * Why not `python3 script.py`: on Windows `python3` is often a shortcut that only opens the Microsoft Store, and `py` does not exist on
 * macOS and Linux. bun has one name everywhere and the kit needs it anyway. The exit code is the script's own.
 */
import { spawnSync } from "node:child_process";
import { readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { NO_PYTHON, python, pythonEnv } from "./python.ts";

const here = dirname(fileURLToPath(import.meta.url));
const scripts = readdirSync(here).filter((name) => name.endsWith(".py") && name !== "b2m_common.py").sort();
const [name, ...args] = process.argv.slice(2);
if (!scripts.includes(name)) {
  console.error(`run.ts: ${name ? `no script named ${name}` : "missing the script name"}. Scripts: ${scripts.join(", ")}`);
  process.exit(2);
}
const py = python();
if (!py) {
  console.error(`run.ts: ${NO_PYTHON}`);
  process.exit(2);
}
const result = spawnSync(py[0], [...py.slice(1), join(here, name), ...args], { stdio: "inherit", env: pythonEnv() });
if (result.error) console.error(`run.ts: ${name} did not run: ${result.error.message}`);
process.exit(result.status ?? 2);
