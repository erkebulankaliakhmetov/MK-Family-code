"""Install Windows wheels without a network when using the complete package."""

import hashlib
import json
import platform
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def verify(root):
    folder = root / "offline"
    files = json.loads((root / "tools" / "win312.json").read_text("utf-8"))
    if {p.name for p in folder.glob("*.whl")} != set(files):
        raise SystemExit(
            "Missing or extra Windows packages. Extract the full ZIP into a NEW folder."
        )
    for name, expected in files.items():
        path = folder / name
        with path.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != expected:
                raise SystemExit(
                    f"Damaged package: {name}. Please extract the ZIP again."
                )


def install(voice=False):
    requirements = (
        ["requirements-voice.txt"]
        if voice
        else ["requirements.txt", "requirements-jury.txt"]
    )
    cmd = [
        sys.executable,
        "-m",
        "pip",
        "--isolated",
        "--disable-pip-version-check",
        "install",
    ]
    if (ROOT / "offline").is_dir():
        if not (
            sys.platform == "win32"
            and sys.version_info[:2] == (3, 12)
            and sys.maxsize > 2**32
            and platform.machine().lower() in ("amd64", "x86_64")
        ):
            raise SystemExit(
                "Offline Windows setup requires Python 3.12 x64. Install it in a fresh project folder or use Lite for Python 3.11."
            )
        print("Checking local packages for Windows x64...", flush=True)
        verify(ROOT)
        cmd += [
            "--no-index",
            "--find-links",
            str(ROOT / "offline"),
            "--only-binary=:all:",
        ]
    else:
        print("Lite: downloading required packages...", flush=True)
    for item in requirements:
        cmd += ["-r", item]
    return subprocess.call(cmd, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(install("--voice" in sys.argv))
