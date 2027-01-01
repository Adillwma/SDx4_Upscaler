"""Puts everything the installer carries into place. Run before `tauri build`.

- the engine wheel and its pinned requirements, in app/src-tauri/resources/engine
- uv, which installs them on first start, in app/src-tauri/binaries

Needs uv and rustc on the PATH.
"""

import hashlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "engine"
RESOURCES = ROOT / "app/src-tauri/resources/engine"
BINARIES = ROOT / "app/src-tauri/binaries"

# uv picks the build of these that fits the computer's graphics card. What they
# depend on differs per build, so it can't be pinned for everyone.
PER_COMPUTER = ("torch", "torchvision")


def output(*command: str) -> str:
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout


def main() -> None:
    for old in RESOURCES.glob("*"):
        if old.suffix in (".whl", ".txt"):
            old.unlink()
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(RESOURCES), str(ENGINE)], check=True
    )
    (RESOURCES / ".gitignore").unlink(missing_ok=True)  # written by uv build

    export = ["uv", "export", "--project", str(ENGINE), "--locked", "--no-dev"]
    export += ["--no-hashes", "--no-emit-project", "--no-header", "--no-annotate"]
    everything = output(*export)
    pinned = output(*export, *(arg for name in PER_COMPUTER for arg in ("--prune", name)))
    for name in PER_COMPUTER:
        match = re.search(rf"^{name}==[\w.]+", everything, re.M)
        if not match:
            sys.exit(f"{name} is missing from uv.lock")
        pinned += match.group() + "\n"
    (RESOURCES / "requirements.txt").write_text(pinned, "utf-8")

    digest = hashlib.sha256(pinned.encode())
    for path in sorted((ENGINE / "src").rglob("*")):
        if path.is_file() and path.suffix != ".pyc":
            digest.update(path.relative_to(ENGINE).as_posix().encode() + path.read_bytes())
    (RESOURCES / "fingerprint.txt").write_text(digest.hexdigest(), "utf-8")

    triple = re.search(r"host: (\S+)", output("rustc", "-vV")).group(1)
    suffix = ".exe" if sys.platform == "win32" else ""
    BINARIES.mkdir(exist_ok=True)
    shutil.copy2(shutil.which("uv"), BINARIES / f"sdx4-uv-{triple}{suffix}")
    print(f"Ready to bundle for {triple}")


if __name__ == "__main__":
    main()
