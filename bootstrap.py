"""Forward older Python launch commands to the uv project."""
from pathlib import Path
import shutil
import subprocess
import sys


def launch(args):
    uv = shutil.which("uv")
    if not uv:
        print("请先安装 uv，再运行 uv run python monitor.py inspect。", file=sys.stderr)
        return 1
    root = Path(__file__).resolve().parent
    group = ["--group", "binding"] if args[:1] == ["bind"] else []
    return subprocess.run([uv, "run", "--locked", *group, "python", "monitor.py", *args], cwd=root).returncode


if __name__ == "__main__":
    args = sys.argv[1:]
    sys.exit(launch(["build"] if args in ([], ["setup"]) else args))
