// Fast tier on macOS, Linux and Windows: no model calls. Usage: node tests/fast/run.ts [part ...]   (or bun instead of node)
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { NO_PYTHON, python, pythonEnv } from "../../skills/brief-to-merge/scripts/python.ts";

const windows = process.platform === "win32";
const fast = "tests/fast";
const has = (cmd: string) => spawnSync(cmd, ["--version"], { stdio: "ignore" }).status === 0;
const py = python();
if (!py) {
  console.error(NO_PYTHON);
  process.exit(2);
}
if (windows && !has("bun")) {
  console.error("bun is required on Windows: the installed status line starts with it. Install it with: winget install -e --id Oven-sh.Bun --source winget");
  process.exit(2);
}
const unittest = (...files: string[]) => [...py, "-m", "unittest", ...files.map((f) => `${fast}/${f}.py`)];
const REFUSES = "app-check and app-gate do not run on Windows; test_systems.py checks that they refuse";
const parts: Record<string, string[] | string> = {
  package: unittest("test_package"),
  systems: unittest("test_systems"),
  slices: unittest("test_slices"),
  "step-gate": unittest("test_step_gate"),
  "name-guard": unittest("test_name_guard"),
  "kit-release": unittest("test_kit_release", "test_statusline"),
  "app-gate": windows ? REFUSES : unittest("test_app_gate"),
  "app-check": windows ? REFUSES : ["node", "--test", `${fast}/app-check/app-check.test.ts`],
  // without bun the bun:test file runs under node with the shim of tests/fast/support
  // bun stops a test after 5 s by default, node does not: one test starts about ten processes, beside all the other parts
  analyze: has("bun") ? ["bun", "test", "--timeout", "60000", `${fast}/analyze.test.ts`] : ["node", "--import", `./${fast}/support/bun-shim-register.mjs`, "--test", `${fast}/analyze.test.ts`],
};
// No test may write into the home folder of the person who runs it: the parts get an empty one. app-check only reads the real one, to find
// Playwright and its Chromium.
const home = mkdtempSync(join(tmpdir(), "b2m-tests-"));
const wanted = process.argv.slice(2);
const unknown = wanted.filter((name) => !(name in parts));
if (unknown.length) {
  console.error(`no part named ${unknown.join(", ")}; parts: ${Object.keys(parts).join(", ")}`);
  process.exit(2);
}
const run = (name: string, cmd: string[]) =>
  new Promise<boolean>((done) => {
    let log = "";
    const child = spawn(cmd[0], cmd.slice(1), {
      cwd: join(dirname(fileURLToPath(import.meta.url)), "../.."),
      env: { ...pythonEnv(), PYTHONDONTWRITEBYTECODE: "1", ...(name === "app-check" ? {} : { HOME: home, USERPROFILE: home }) },
      stdio: ["ignore", "pipe", "pipe"],
    });
    for (const stream of [child.stdout, child.stderr]) stream.setEncoding("utf8").on("data", (text: string) => (log += text));
    const end = (ok: boolean) => {
      console.log(`== ${name}\n${log}`);
      done(ok);
    };
    child.on("error", (e) => {
      log += `could not start ${cmd[0]}: ${e.message}\n`;
      end(false);
    });
    child.on("close", (code) => end(code === 0));
  });
const results = await Promise.all(
  Object.entries(parts)
    .filter(([name]) => !wanted.length || wanted.includes(name))
    .map(async ([name, cmd]) => {
      if (typeof cmd !== "string") return [name, (await run(name, cmd)) ? "PASS" : "FAIL"];
      return [name, `SKIPPED (${cmd})`];
    }),
);
rmSync(home, { recursive: true, force: true });
for (const [name, result] of results) console.log(`${name}: ${result}`);
const failed = results.some(([, result]) => result === "FAIL");
console.log(failed ? "FAST TIER: FAIL" : "FAST TIER: PASS");
process.exit(failed ? 1 : 0);
