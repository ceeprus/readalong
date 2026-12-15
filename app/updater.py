"""Updates Readalong from its GitHub releases.

Only files the release ships are written. The environment (.venv), the git folder, your library and
positions (%APPDATA%\\Readalong), your audiobooks and anything else you put in the app folder are never
touched. A git checkout is fast-forwarded with git instead, and refuses if it has local changes.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from version import VERSION

REPO = "ceeprus/readalong"
ROOT = Path(__file__).resolve().parent.parent
NEVER = {".venv", ".git"}  # top-level folders an update must not write into
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW: pip and git run without flashing a console


class UpdateError(Exception):
    pass


def parse(v):
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3])


def latest():
    """(version, zip url, release notes) of the newest release on GitHub."""
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "Readalong-updater"})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.load(r)
    return d["tag_name"].lstrip("v"), d["zipball_url"], (d.get("body") or "")[:2000]


def check():
    v, url, notes = latest()
    return {"current": VERSION, "latest": v, "newer": parse(v) > parse(VERSION), "notes": notes, "url": url}


def is_git():
    return (ROOT / ".git").exists() and shutil.which("git") is not None


def run(cmd):
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode:
        raise UpdateError((r.stderr or r.stdout).strip()[:400] or f"{cmd[0]} failed")
    return r.stdout


def requirements_hash():
    h = hashlib.sha1()
    for name in ("requirements.txt", "requirements-gpu.txt"):
        f = ROOT / name
        h.update(f.read_bytes() if f.exists() else b"")
    return h.hexdigest()


def apply(version, url, backup_dir):
    """Install the release. Returns a short description of what changed."""
    before = requirements_hash()
    if is_git():
        if run(["git", "status", "--porcelain", "--untracked-files=no"]).strip():
            raise UpdateError("This copy has changes of its own. Update it with git yourself.")
        run(["git", "fetch", "--tags", "--quiet", "origin"])
        run(["git", "merge", "--ff-only", "--quiet", f"refs/tags/v{version}"])  # an older tag is a no-op
        how = "git"
    else:
        how = install_zip(version, url, Path(backup_dir))
    if requirements_hash() != before:
        try:
            update_packages()
        except Exception:
            if not is_git():
                restore(Path(backup_dir))  # new code must not start on old packages
            raise
        how += ", packages updated"
    return how


def restore(backup_dir):
    """Put the replaced files back after an update that failed half way."""
    for f in backup_dir.rglob("*"):
        if f.is_file():
            shutil.copy2(f, ROOT / f.relative_to(backup_dir))


def install_zip(version, url, backup_dir):
    shutil.rmtree(backup_dir, ignore_errors=True)  # left over from an earlier try
    with tempfile.TemporaryDirectory() as tmp:
        zpath = Path(tmp) / "release.zip"
        req = urllib.request.Request(url, headers={"User-Agent": "Readalong-updater"})
        with urllib.request.urlopen(req, timeout=120) as r, open(zpath, "wb") as fh:
            shutil.copyfileobj(r, fh)
        with zipfile.ZipFile(zpath) as z:
            names = [n for n in z.namelist() if not n.endswith("/")]
            prefix = names[0].split("/", 1)[0] + "/"  # GitHub wraps everything in "owner-repo-sha/"
            files = {n[len(prefix):]: n for n in names if n.startswith(prefix)}
            ver = z.read(files.get("app/version.py", "")).decode("utf-8", "replace") if "app/version.py" in files else ""
            if f'"{version}"' not in ver:
                raise UpdateError("The download doesn't look like the right release. Nothing was changed.")
            written = 0
            try:
                for rel, member in files.items():
                    parts = Path(rel).parts
                    if not parts or parts[0] in NEVER or ".." in parts:
                        continue
                    dest = ROOT / rel
                    data = z.read(member)
                    if dest.exists():
                        if dest.read_bytes() == data:
                            continue
                        keep = backup_dir / rel  # the old file, in case something goes wrong
                        keep.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(dest, keep)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    part = dest.with_name(dest.name + ".update")
                    part.write_bytes(data)
                    os.replace(part, dest)
                    written += 1
            except Exception:
                restore(backup_dir)
                raise
    return f"{written} files"


def update_packages():
    py = ROOT / ".venv" / "Scripts" / "python.exe"
    if not py.exists():
        return
    run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(ROOT / "requirements.txt")])
    if shutil.which("nvidia-smi"):
        run([str(py), "-m", "pip", "install", "--disable-pip-version-check", "-q", "-r", str(ROOT / "requirements-gpu.txt")])
