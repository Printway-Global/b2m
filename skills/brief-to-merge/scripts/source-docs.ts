import { spawnSync } from "node:child_process";
import { existsSync, lstatSync, readFileSync, realpathSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { basename, dirname, isAbsolute, join, relative, resolve } from "node:path";

export function realPath(path: string): string {
  const absolute = resolve(path);
  try {
    return realpathSync.native(absolute); // Windows: the real letter case and the long name
  } catch {
    // Keep the existing ancestors canonical even when the file has not been created.
    const parent = dirname(absolute);
    return parent === absolute ? absolute : join(realPath(parent), basename(absolute));
  }
}

/** The bytes with LF line ends: git may check a file out with CRLF on Windows, the document is still the same (as in spec-review.py). */
export const lf = (data: Buffer): Buffer => Buffer.from(data.toString("latin1").replace(/\r\n/g, "\n"), "latin1");

/** A document as text, with LF line ends. */
export const readText = (path: string): string => lf(readFileSync(path)).toString("utf8");

function readLedger(docs: string) {
  try {
    return JSON.parse(readFileSync(join(docs, ".gate", "ledger.json"), "utf8"));
  } catch {
    return null;
  }
}

function repoRoot(docs: string): string {
  const git = spawnSync("git", ["-C", docs, "rev-parse", "--show-toplevel"], { encoding: "utf8" });
  return realPath(git.status === 0 ? git.stdout.trim() : docs);
}

function insideRepo(path: string, repo: string): boolean {
  const below = relative(repo, realPath(path)); // compares as the system does; another Windows drive stays absolute
  return below !== ".." && !/^\.\.[\\/]/.test(below) && !isAbsolute(below);
}

export function reviewedSourceMismatch(graphPath?: string, ledgerPath?: string): string | undefined {
  if (graphPath && ledgerPath && realPath(graphPath) !== realPath(ledgerPath)) {
    return `task-graph source_docs points at ${graphPath}, the reviewed document is ${ledgerPath}`;
  }
}

export function sourceDocs(docs: string) {
  const repo = repoRoot(docs);
  const ledger = readLedger(docs);
  function inside(path: string): string {
    if (!insideRepo(path, repo)) {
      console.error(`source_docs points outside the repository (${repo}): ${path}`);
      process.exit(2);
    }
    return path;
  }
  function fromGraph(value?: string): string | undefined {
    if (!value) return undefined;
    if (typeof value !== "string") {
      console.error("source_docs needs a string path");
      process.exit(2);
    }
    const path = value.replace(/\s*\(.*\)\s*$/, "").trim();
    const expanded = /^~[\\/]/.test(path) ? join(homedir(), path.slice(2)) : path;
    return inside(isAbsolute(expanded) ? expanded : resolve(docs, expanded));
  }
  function fromLedger(doc: string): string | undefined {
    const path = ledger?.docs?.[doc]?.root;
    return typeof path === "string" ? inside(resolve(docs, path)) : undefined;
  }
  function pick(doc: string, graphValue?: string, { explicit, matchLedger = false }: {
    explicit?: string;
    matchLedger?: boolean;
  } = {}): string {
    const graphPath = fromGraph(graphValue);
    const ledgerPath = fromLedger(doc);
    const explicitPath = explicit ? resolve(explicit) : undefined;
    if (matchLedger) {
      for (const path of [graphPath, ledgerPath]) {
        if (path && !existsSync(path)) {
          console.error(`Missing file ${doc} declared in the graph or gate ledger: ${path}`);
          process.exit(2);
        }
      }
      const mismatch = reviewedSourceMismatch(graphPath, ledgerPath);
      if (mismatch) {
        console.error(`[source_docs_not_reviewed] ${doc}.md: ${mismatch}`);
        process.exit(2);
      }
      if (ledgerPath) {
        if (explicitPath && realPath(explicitPath) !== realPath(ledgerPath)) {
          console.error(`[source_docs_not_reviewed] ${doc}.md: --${doc.toLowerCase()} points at ${explicitPath}, the reviewed document is ${ledgerPath}`);
          process.exit(2);
        }
        return ledgerPath;
      }
    }
    // Without matchLedger (standalone analyze) the order stays as before 0.1.4: --flag, graph source_docs, the module file.
    const paths = [explicitPath, graphPath, join(docs, `${doc}.md`)]
      .filter((p): p is string => p !== undefined);
    return paths.find((p) => existsSync(p)) ?? paths[0];
  }
  return { ledger, fromGraph, fromLedger, pick };
}

// BRIEF fields are shared with spec-review.py and documented in references/brief-template.md.
export function smallBrief(docs: string): Buffer | null {
  const path = join(docs, "BRIEF.md");
  const entry = lstatSync(path, { throwIfNoEntry: false });
  if (!entry) return null;
  if (entry.isSymbolicLink() && !insideRepo(path, repoRoot(docs))) {
    console.error(`${path}: BRIEF.md points outside the repository`);
    process.exit(2);
  }
  if (!(entry.isSymbolicLink() ? statSync(path, { throwIfNoEntry: false }) : entry)?.isFile()) {
    console.error(`${path}: BRIEF.md must point to a regular file`);
    process.exit(2);
  }
  const data = lf(readFileSync(path));
  const lines = data.toString("utf8").replace(/^\uFEFF/, "").split(/\r\n|\n|\r/).map((line) => line.trimEnd());
  if (!lines.includes("Mode: small")) return null;
  const modes = lines.filter((line) => line.startsWith("Mode:"));
  const estimates = lines.filter((line) => line.startsWith("Estimated lines:"));
  const estimate = /^Estimated lines: ([0-9]+)$/.exec(estimates[0] ?? "");
  if (modes.length !== 1 || estimates.length !== 1 || !estimate || Number(estimate[1]) > 150) {
    console.error(`${path}: Mode: small needs a Mode declaration and Estimated lines: N (0-150)`);
    process.exit(2);
  }
  return data;
}
