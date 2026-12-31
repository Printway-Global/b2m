/**
 * Linked chapters of a split document — the ONE rule shared by analyze.ts and inventory.ts, identical to spec-review.py
 * (`chapter_files`).
 *
 * One level, root only: a regular file (not a symlink) in the root's folder named <DOC>-<name>.md, linked as `](DOC-x.md)`,
 * `](./DOC-x.md)` or `](<DOC-x.md>)` (optional #anchor) on a NORMAL line: indent <= 3 spaces, not starting with `>`, outside fenced
 * blocks (CommonMark: the closing fence uses the same character, is at least as long, and has only spaces after it), outside HTML
 * comments, after removing inline code spans (backtick runs of equal length). A real <DOC>-*.md file in the folder (except
 * <DOC>-CHANGELOG.md) whose name appears in the root but not as a valid link is a problem (no guessing).
 * Encoding: the root is read as UTF-8 bytes; invalid bytes become U+FFFD and one leading byte-order mark is dropped.
 * A line that starts with `>` (block quote), a tab, or 4+ spaces is never a normal line, even when it closes an HTML comment.
 */
import { existsSync, lstatSync, readdirSync, readFileSync } from "fs";
import { basename, dirname, join } from "path";

const OPEN_FENCE = /^ {0,3}(`{3,}|~{3,})(.*)$/;
const CLOSE_FENCE = /^ {0,3}(`{3,}|~{3,})[ \t]*$/;

const runLength = (s: string, i: number): number => {
  let j = i;
  while (j < s.length && s[j] === "`") j++;
  return j - i;
};

const stripInline = (s: string, inComment: boolean): [string, boolean] => {
  let out = "";
  let i = 0;
  while (i < s.length) {
    if (inComment) {
      const j = s.indexOf("-->", i);
      if (j < 0) return [out, true];
      i = j + 3;
      inComment = false;
      continue;
    }
    if (s.startsWith("<!--", i)) {
      inComment = true;
      i += 4;
      continue;
    }
    if (s[i] === "`") {
      const n = runLength(s, i);
      let j = i + n;
      let end = -1;
      while (j < s.length) {
        if (s[j] === "`") {
          const m = runLength(s, j);
          if (m === n) {
            end = j + m;
            break;
          }
          j += m;
        } else j++;
      }
      if (end >= 0) {
        out += " ";
        i = end;
      } else {
        out += s.slice(i, i + n);
        i += n;
      }
      continue;
    }
    out += s[i];
    i++;
  }
  return [out, inComment];
};

export const normalLines = (text: string): string[] => {
  let fence: [string, number] | null = null;
  let inComment = false;
  const out: string[] = [];
  for (const line of text.split(/\r\n|\n|\r/)) {
    if (fence) {
      const m = line.match(CLOSE_FENCE);
      if (m && m[1][0] === fence[0] && m[1].length >= fence[1]) fence = null;
      continue;
    }
    const indent = line.length - line.replace(/^ +/, "").length;
    const normal = indent <= 3 && line[indent] !== "\t" && line[indent] !== ">";
    if (!inComment) {
      const m = line.match(OPEN_FENCE);
      if (m && !(m[1][0] === "`" && m[2].includes("`"))) {
        fence = [m[1][0], m[1].length];
        continue;
      }
      if (!normal) continue;
    }
    const [kept, c] = stripInline(line, inComment); // a comment may close on any line; only normal lines are kept
    inComment = c;
    if (normal) out.push(kept);
  }
  return out;
};

/** The text every reader sees: UTF-8, invalid bytes replaced by U+FFFD, one leading byte-order mark dropped (same as spec-review.py). */
export const decode = (data: Uint8Array): string => {
  const text = new TextDecoder("utf-8", { ignoreBOM: true }).decode(data);
  return text.startsWith("\ufeff") ? text.slice(1) : text;
};

const esc = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** [root, linked chapters in link order] or the problems that make the reader refuse. */
export const chapterFiles = (root: string, prefix: string): { files: string[]; problems: string[] } => {
  if (!existsSync(root) || lstatSync(root).isSymbolicLink() || !lstatSync(root).isFile())
    return { files: [], problems: [`${basename(root)}: the root document must be a regular file (not a symlink)`] };
  const text = decode(readFileSync(root));
  const name = `${esc(prefix)}-[A-Za-z0-9._-]+\\.md`;
  const link = new RegExp(`\\]\\((?:<(?:\\./)?(${name})(?:#[^<>\\s]*)?>|(?:\\./)?(${name})(?:#[^()<>\\s]*)?)\\)`, "g");
  const links: string[] = [];
  for (const line of normalLines(text))
    for (const m of line.matchAll(link)) {
      const n = m[1] ?? m[2];
      if (!links.includes(n)) links.push(n);
    }
  const dir = dirname(root);
  const problems: string[] = [];
  const files = [root];
  for (const n of links) {
    const p = join(dir, n);
    let st;
    try {
      st = lstatSync(p);
    } catch {
      problems.push(`${prefix}: linked chapter ${n} is missing`);
      continue;
    }
    if (st.isSymbolicLink() || !st.isFile()) problems.push(`${prefix}: linked chapter ${n} must be a regular file (not a symlink)`);
    else files.push(p);
  }
  for (const n of readdirSync(dir).sort())
    if (n.startsWith(prefix + "-") && n.endsWith(".md") && n !== `${prefix}-CHANGELOG.md` && !links.includes(n) && text.includes(n))
      problems.push(`${prefix}: ${n} is named in ${basename(root)} but not as a valid chapter link ([title](${n}) on a normal line) — link it or remove the mention`);
  return { files, problems };
};
