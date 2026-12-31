import fs, { existsSync, readdirSync } from "node:fs";
import { syncBuiltinESMExports } from "node:module";
import { join } from "node:path";

if (process.env.ACME_STACK_PLATFORM) {
  Object.defineProperty(process, "platform", { value: process.env.ACME_STACK_PLATFORM });
  const statSync = fs.statSync;
  fs.statSync = (path, options) => {
    const info = statSync(path, options);
    if (typeof path !== "string" || !info.isDirectory()) return info;
    if (process.platform === "linux" && /\/app-check-runner-[^/]+(?:\/repo(?:\/|$)|$)/.test(path)) {
      info.mode |= 0o2000;
    }
    if (path.endsWith("/repo/flows")) {
      info.mode &= ~0o2000;
      if (process.env.ACME_STACK_DIRECTORY_FAULT === "group") info.gid++;
      if (process.env.ACME_STACK_DIRECTORY_FAULT === "checkout-mode") info.mode &= ~0o020;
    }
    if (process.env.ACME_STACK_DIRECTORY_FAULT === "parent-mode" && /\/app-check-runner-[^/]+$/.test(path)) {
      info.mode &= ~0o020;
    }
    return info;
  };
  syncBuiltinESMExports();
}

globalThis.fetch = async (_url, { signal } = {}) => {
  signal?.throwIfAborted();
  const root = process.env.ACME_WORK_ROOT;
  if (readdirSync(root).some((dir) => existsSync(join(root, dir, "repo", "fixture-ready")))) {
    return new Response("ok");
  }
  throw new Error("Fixture stack is not ready");
};

if (process.env.ACME_FIXED_CLOCK) {
  const RealDate = Date;
  const timestamp = RealDate.parse(process.env.ACME_FIXED_CLOCK);
  globalThis.Date = class extends RealDate {
    constructor(...args) { super(...(args.length ? args : [timestamp])); }
    static now() { return timestamp; }
  };
}
