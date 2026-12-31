// Lets tests written for `bun test` run under `node --test` when bun is not installed.
// Maps the `bun:test` import to ./bun-test.mjs and provides the small part of the global `Bun` API the tests use.
// Usage: node --import ./tests/fast/support/bun-shim-register.mjs --test tests/fast/analyze.test.ts
import { register } from "node:module";
import { spawnSync } from "node:child_process";
import { writeFileSync } from "node:fs";

register(new URL("./bun-loader.mjs", import.meta.url));

globalThis.Bun ??= {
  spawnSync(cmd, opts = {}) {
    const [bin, ...args] = cmd;
    const exe = bin === "bun" ? process.execPath : bin;
    const p = spawnSync(exe, args, { cwd: opts.cwd, timeout: opts.timeout, env: opts.env ?? process.env });
    return { exitCode: p.status, stdout: p.stdout, stderr: p.stderr, success: p.status === 0 };
  },
  which: () => null,
  async write(path, data) {
    writeFileSync(path, data);
    return data.length;
  },
};
