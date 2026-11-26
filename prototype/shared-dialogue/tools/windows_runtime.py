"""Start the app with real Python while retaining the pinned venv packages.

Windows venv launchers can be classified differently by per-app TUN rules.
No system network or proxy settings are changed here.
"""
from pathlib import Path
import runpy
import subprocess
import sys


def main():
    arguments = sys.argv[1:]
    if arguments[:1] != ["--environment"]:
        if sys.prefix == sys.base_prefix:
            raise SystemExit("Start this file with the project's virtual environment Python.")
        command = [sys._base_executable, "-I", "-S", "-X", "utf8", str(Path(__file__).resolve()),
                   "--environment", sys.prefix, *arguments]
        try:
            return subprocess.call(command)
        except KeyboardInterrupt:
            return 130
    environment = Path(arguments[1]).resolve()
    if not (environment / "pyvenv.cfg").is_file():
        raise SystemExit("Invalid virtual environment.")
    root = Path(__file__).resolve().parents[1]
    sys.prefix = sys.exec_prefix = str(environment)
    sys.path.insert(0, str(environment / "Lib/site-packages"))
    sys.path.insert(0, str(root))
    sys.argv = [str(root / "run.py"), *arguments[2:]]
    runpy.run_path(sys.argv[0], run_name="__main__")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
