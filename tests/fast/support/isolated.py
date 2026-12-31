"""Keep a test away from the caller's home, git configuration and repositories, on every system."""
import io
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

WINDOWS = os.name == "nt"


def isolated_home(case):
    """Return a temporary home. Child processes started by `case` inherit it and no GIT_* setting of the caller."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    home = Path(tmp.name).resolve()
    env = {key: value for key, value in os.environ.items() if not key.startswith(("GIT_", "XDG_"))}
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), GIT_CONFIG_NOSYSTEM="1",
               GIT_CEILING_DIRECTORIES=str(home.parent), GIT_TERMINAL_PROMPT="0")
    if WINDOWS:                                        # Python and Claude Code read this one there, not HOME
        env["USERPROFILE"] = str(home)
    patch = mock.patch.dict(os.environ, env, clear=True)
    patch.start()
    case.addCleanup(patch.stop)
    if Path.home() != home:                            # never run a test that would write into the real home
        raise RuntimeError(f"the home folder is not isolated: {Path.home()}")
    return home


def rmtree(folder):
    """shutil.rmtree that also removes what git made read-only (Windows refuses to delete a read-only file)."""
    if WINDOWS:
        for path in [Path(folder), *Path(folder).rglob("*")]:
            if not path.is_symlink():
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
    shutil.rmtree(folder)


def fake_program(folder, name, code):
    """A program `name` in `folder` that runs the Python `code`; returns its path. Windows starts only real .exe files, so there it is
    the small launcher pip puts in front of the scripts it installs, followed by the Python to start and a zip with the code."""
    path = Path(folder) / name
    if not WINDOWS:
        path.write_text(f"#!{sys.executable}\n{code}", encoding="utf-8")
        path.chmod(0o755)
        return path
    try:
        from pip._vendor import distlib
        launcher = (Path(distlib.__file__).parent / "t64.exe").read_bytes()
    except (ImportError, OSError):
        raise unittest.SkipTest("this Python has no pip, whose launcher makes the fake .exe") from None
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive:
        archive.writestr("__main__.py", 'import sys\nif sys.argv[1:] == ["--started"]:\n    sys.exit(0)\n' + code)
    path = path.with_name(name + ".exe")
    path.write_bytes(launcher + f'#!"{sys.executable}"\r\n'.encode() + data.getvalue())
    for _ in range(20):                                # Smart App Control blocks an unknown unsigned program while it checks it
        try:
            subprocess.run([str(path), "--started"], check=True, timeout=30)
            return path
        except OSError as error:
            if error.winerror != 4551:
                raise
            time.sleep(0.5)
    raise unittest.SkipTest("Smart App Control of this Windows blocks the unsigned fake program")
