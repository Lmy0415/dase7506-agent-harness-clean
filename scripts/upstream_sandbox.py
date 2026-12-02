"""macOS Seatbelt launcher for an offline, credential-free AppWorld worker."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / ".upstream/InterventionBench"
SOURCE = ROOT / ".upstream/appworld-src/src"
DATA = ROOT / ".appworld/data"
RAW = ROOT / "artifacts/raw"
PYTHON = ROOT / ".venv/bin/python"
SETTINGS = frozenset({"MODEL_ID", "APPWORLD_MAX_STEPS", "INJECT_FRAC", "INTERVENTIONS_FILE",
                      "RESULTS_DIR", "RESULTS_ROOT", "MAX_OUTPUT_TOKENS"})


def sandbox_command(command: list[str], run_dir: Path, *, read_paths: tuple[Path, ...] = (),
                    settings: dict[str, str] | None = None) -> tuple[list[str], dict[str, str]]:
    """Pass the returned argv and entire env to Popen with cwd=run_dir and pipes."""
    run_dir = run_dir.resolve()
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").is_file():
        raise RuntimeError("This worker requires macOS Seatbelt")
    if RAW.resolve() not in run_dir.parents:
        raise ValueError("Run directory must be a private child of artifacts/raw")
    if not command or Path(command[0]).absolute() != PYTHON:
        raise ValueError("Worker must use the isolated worktree interpreter")
    options = settings or {}
    if set(options) - SETTINGS:
        raise ValueError("Unknown sandbox environment option")
    if not (DATA / "version.txt").is_file():
        raise RuntimeError("Install AppWorld data before starting the worker")
    run_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    home, tmp, aw = (run_dir / n for n in ("home", "tmp", "appworld"))
    for folder in (home, tmp, aw):
        folder.mkdir(exist_ok=True, mode=0o700)
    local_data = aw / "data"
    if local_data.is_symlink() and local_data.resolve() == DATA:
        local_data.unlink()
    local_data.mkdir(exist_ok=True)
    for item in DATA.iterdir():
        dest = local_data / item.name
        if item.name == "base_dbs":
            # AppWorld opens SQLite source files in read/write mode. Each worker
            # gets private APFS copy-on-write files, including its own journals.
            if not dest.exists():
                subprocess.run(["/bin/cp", "-cR", str(item), str(dest)], check=True)
        elif not dest.exists():
            dest.symlink_to(item, target_is_directory=item.is_dir())
        elif dest.resolve() != item:
            raise ValueError("Unexpected worker AppWorld dataset")
    compatible_read = {BENCH/"src", BENCH/"scripts", SOURCE, DATA, ROOT/".venv"}
    for path in read_paths:
        path = Path(path).resolve(strict=True)
        if not path.is_file() or not any(parent in path.parents for parent in
            (ROOT/"src", ROOT/"scripts", ROOT/"protocol", BENCH/"data", RAW)):
            raise ValueError("Additional inputs must be individual research files")
        compatible_read.add(path)
    if len(command) > 1 and Path(command[1]).is_absolute():
        script = Path(command[1]).resolve(strict=True)
        if ROOT/"scripts" not in script.parents and BENCH/"scripts" not in script.parents:
            raise ValueError("Unexpected worker entry script")
        compatible_read.add(script)
    executable = PYTHON.resolve(strict=True)
    # The Python.org framework launcher execs its Python.app binary on macOS.
    framework = executable.parent.parent
    python_app = framework / "Resources/Python.app/Contents/MacOS/Python"
    compatible_read.add(framework)

    def rule(operations, path, subtree):
        kind = "subpath" if subtree else "literal"
        return f'(allow {operations} ({kind} {json.dumps(str(path))}))'

    rules = ['(version 1)', '(deny default)', '(import "system.sb")',
             '(deny network*)', '(deny mach-lookup)', '(allow sysctl-read)',
             '(allow file-read-metadata file-test-existence (literal "/dev/tty"))',
             '(allow file-read* (subpath "/usr/share/zoneinfo") (subpath "/usr/share/locale") (literal "/private/etc/localtime"))',
             rule("process-exec", executable, False), rule("process-exec", python_app, False),
             rule("file-read* file-test-existence file-write*", run_dir, True)]
    for parent in run_dir.parents:
        rules.append(rule("file-read-metadata file-test-existence", parent, False))
    for path in sorted(compatible_read):
        rules.append(rule("file-read* file-test-existence file-map-executable", path, path.is_dir()))
        # Python's import and path resolver need stat, but not directory listings.
        if path.is_file():
            rules.append(rule("file-read-data", path.parent, False))
        for parent in path.parents:
            rules.append(rule("file-read-metadata file-test-existence", parent, False))
    env = {
        "HOME": str(home), "TMPDIR": str(tmp), "IPYTHONDIR": str(home/"ipython"),
        "XDG_CACHE_HOME": str(home/"cache"), "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1", "PYTHON_DOTENV_DISABLED": "1",
        "LANG": "en_US.UTF-8", "PATH": str(PYTHON.parent),
        "APPWORLD_ROOT": str(aw), "APPWORLD_CACHE": str(home/"appworld-cache"),
        "PYTHONPATH": str(ROOT),
        **options,
    }
    return ["/usr/bin/sandbox-exec", "-p", "\n".join(dict.fromkeys(rules)), *command], env
