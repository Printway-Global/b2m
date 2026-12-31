import { spawnSync } from "node:child_process";

const WINDOWS = process.platform === "win32";
// On Windows `python3` and `python` are often the Microsoft Store shortcut, which is not Python: `py` first, and every candidate must answer.
const CANDIDATES = WINDOWS ? [["py", "-3"], ["python"], ["python3"]] : [["python3"], ["python"]];

let found: string[] | undefined;

/** The command that starts Python >= 3.9 on this machine, e.g. ["python3"] or ["py", "-3"]; undefined when there is none. */
export function python(): string[] | undefined {
  return (found ??= CANDIDATES.find(([cmd, ...args]) =>
    spawnSync(cmd, [...args, "-c", "import sys; sys.exit(sys.version_info < (3, 9))"], { stdio: "ignore", windowsHide: true, env: pythonEnv() }).status === 0));
}

/** UTF-8 for files, pipes and the console. NoDefaultCurrentDirectoryInExePath: Windows must not run a git.exe lying in the project folder. */
export const pythonEnv = () => ({ ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8", ...(WINDOWS ? { NoDefaultCurrentDirectoryInExePath: "1" } : {}) });

export const NO_PYTHON = WINDOWS
  ? "Python 3.9 or newer was not found (tried py -3, python, python3). Install it with: winget install -e --id Python.Python.3.13 --source winget — then open a new terminal."
  : "Python 3.9 or newer was not found (tried python3, python).";
