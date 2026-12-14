"""Run an RTL-DebugBench submission on a separate reviewer machine."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import ntpath
from pathlib import Path, PureWindowsPath
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
import zlib


MAX_ARCHIVE = 20 * 1024 * 1024
MAX_EXPANDED = 100 * 1024 * 1024
MAX_ENTRIES = 2000
MAX_RESULTS = 8 * 1024 * 1024
DEFAULT_COMMAND = ["python", "agent.py", "/input/tasks.jsonl", "/output/results.jsonl"]


def _reserved(part: str) -> bool:
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def _check_members(members: list[zipfile.ZipInfo]) -> None:
    if not 1 <= len(members) <= MAX_ENTRIES:
        raise ValueError("Source ZIP must contain 1 to 2,000 entries.")
    if sum(entry.file_size for entry in members) > MAX_EXPANDED:
        raise ValueError("Expanded source exceeds 100 MiB.")

    seen = set()
    files = set()
    directories = set()
    for entry in members:
        name = entry.orig_filename
        path = name.removesuffix("/")
        parts = path.split("/")
        if (not path or len(path) > 512 or name != entry.filename
                or re.search(r'[\x00-\x1f\\:*?"<>|]', name)
                or any(part in ("", ".", "..") or part.endswith((" ", "."))
                       or len(part) > 255 or _reserved(part)
                       for part in parts)):
            raise ValueError("Source ZIP has an unsafe or unsupported path.")

        key = path.casefold()
        parents = {key[:i] for i, char in enumerate(key) if char == "/"}
        if key in seen or parents & files or (not entry.is_dir() and key in directories):
            raise ValueError("Source ZIP contains conflicting paths.")
        seen.add(key)
        directories.update(parents)

        kind = stat.S_IFMT(entry.external_attr >> 16)
        expected = stat.S_IFDIR if entry.is_dir() else stat.S_IFREG
        if kind not in (0, expected) or entry.external_attr & 0x400:
            raise ValueError("Source ZIP may contain only regular files and directories.")
        if entry.flag_bits & 1 or entry.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("Use an unencrypted ZIP with Store or Deflate compression.")
        if entry.is_dir():
            if entry.file_size:
                raise ValueError("Invalid directory in source ZIP.")
            directories.add(key)
        else:
            files.add(key)
    if not files:
        raise ValueError("Source ZIP contains no files.")


def _read_archive(raw: bytes, destination: Path | None = None) -> None:
    if not raw or len(raw) > MAX_ARCHIVE:
        raise ValueError("Source ZIP must be nonempty and at most 20 MiB.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            _check_members(archive.infolist())
            for entry in archive.infolist():
                if entry.is_dir():
                    continue
                # Stream through the decompressor to check member CRCs, even on upload.
                with archive.open(entry) as source:
                    if destination is None:
                        while source.read(65536):
                            pass
                    else:
                        path = destination / entry.filename
                        path.parent.mkdir(parents=True, exist_ok=True)
                        with path.open("xb") as output:
                            shutil.copyfileobj(source, output, 65536)
                        path.chmod(0o755 if entry.external_attr >> 16 & 0o111 else 0o644)
    except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, RuntimeError,
            EOFError, UnicodeError, zlib.error) as exc:
        raise ValueError("Source ZIP is damaged or unsupported.") from exc


def validate_archive(raw: bytes) -> None:
    """Validate uploaded bytes without extracting or executing any submitted files."""
    _read_archive(raw)


def _read_regular(path: Path, maximum: int) -> bytes:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= maximum:
        raise ValueError(f"{path.name} must be a nonempty regular file up to {maximum} bytes.")
    with path.open("rb") as handle:
        raw = handle.read(maximum + 1)
    if len(raw) != info.st_size:
        raise ValueError(f"{path.name} changed while reading.")
    return raw


def _copy_tasks(tasks: Path, destination: Path) -> None:
    allowed = {"repo", "pr_id", "lang", "rtl_files", "specs", "commit_id",
               "timestamp", "buggy_code", "buggy_files"}
    count = 0
    with tasks.open(encoding="utf-8-sig") as source, destination.open("x", encoding="utf-8", newline="\n") as output:
        for line in source:
            record = json.loads(line)
            if (not isinstance(record, dict) or set(record) != {"task_id", "input"}
                    or not isinstance(record["input"], dict)
                    or not set(record["input"]) <= allowed):
                raise ValueError("Download the public tasks.jsonl from Submit. Never supply the private dataset.")
            output.write(json.dumps(record, ensure_ascii=False) + "\n")
            count += 1
    if not count:
        raise ValueError("The task list is empty.")
    destination.chmod(0o644)


def _fetch_github(url: str, commit: str, root: Path) -> bytes:
    match = re.fullmatch(r"https://github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9_.-]+)/?", url)
    if not match or match[2] in (".", "..") or not re.fullmatch("[a-fA-F0-9]{40}", commit):
        raise ValueError("Provide a GitHub repository URL and a full 40-character commit SHA.")
    repo = root / "repo.git"
    # No checkout, submodules, inherited Git configuration, or credential prompts.
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP") if k in os.environ}
    env.update(HOME=str(root), USERPROFILE=str(root), GIT_CONFIG_NOSYSTEM="1",
               GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0",
               GIT_ALLOW_PROTOCOL="https", GCM_INTERACTIVE="never")

    def git(*args: str) -> bytes:
        return subprocess.run(
            ["git", "-c", "credential.helper=", "-c", "http.followRedirects=false", *args],
            env=env, cwd=root, check=True, capture_output=True, timeout=180,
        ).stdout

    git("init", "--quiet", "--bare", str(repo))
    git("-C", str(repo), "fetch", "--quiet", "--no-tags", "--no-recurse-submodules",
        "--depth=1", url, commit)
    actual = git("-C", str(repo), "rev-parse", "--verify", "FETCH_HEAD^{commit}")
    if actual.decode().strip() != commit.lower():
        raise ValueError("Fetched revision does not match the submitted commit.")
    package = root / "pinned.zip"
    git("-C", str(repo), "archive", "--format=zip", "--output", str(package), commit)
    return _read_regular(package, MAX_ARCHIVE)


def _run_container(root: Path, image: str, command: list[str], timeout: int) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/@:-]*", image):
        raise ValueError("Invalid Docker runtime image.")
    if "," in str(root):
        raise ValueError("Choose a temporary directory without commas.")
    name = "rtl-retest-" + secrets.token_hex(12)
    result = root / "results.jsonl"
    result.touch(exist_ok=False)
    result.chmod(0o666)
    docker = [
        "docker", "run", "--name", name, "--rm", "--pull=never",
        "--network=none", "--read-only", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--user=65534:65534",
        "--pids-limit=128", "--memory=1g", "--memory-swap=1g", "--cpus=1",
        "--ulimit", f"fsize={MAX_RESULTS}:{MAX_RESULTS}", "--log-driver=none",
        "--tmpfs", "/tmp:rw,nosuid,nodev,noexec,size=128m,mode=1777",
        "--mount", f"type=bind,src={root / 'agent'},dst=/agent,readonly",
        "--mount", f"type=bind,src={root / 'tasks.jsonl'},dst=/input/tasks.jsonl,readonly",
        "--mount", f"type=bind,src={result},dst=/output/results.jsonl",
        "--workdir=/agent", "--entrypoint", command[0], image, *command[1:],
    ]
    try:
        subprocess.run(docker, check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (subprocess.TimeoutExpired, subprocess.CalledProcessError, KeyboardInterrupt):
        subprocess.run(["docker", "rm", "-f", name], timeout=30, check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        raise
    return _read_regular(result, MAX_RESULTS)


def run(args: argparse.Namespace) -> None:
    if args.output.exists() or args.output.is_symlink():
        raise ValueError("Choose a new output path. This command never overwrites a file.")
    if not 1 <= args.timeout <= 86400:
        raise ValueError("Timeout must be between 1 and 86400 seconds.")
    if not shutil.which("docker"):
        raise ValueError("Install Docker and enable Linux containers on this reviewer machine.")
    with tempfile.TemporaryDirectory(prefix="rtl-retest-") as temporary:
        root = Path(temporary).resolve()
        raw = (_read_regular(args.source, MAX_ARCHIVE) if args.source
               else _fetch_github(args.github, args.commit, root))
        agent = root / "agent"
        agent.mkdir(mode=0o755)
        agent.chmod(0o755)
        _read_archive(raw, agent)
        _copy_tasks(args.tasks, root / "tasks.jsonl")
        result = _run_container(root, args.image, args.command or DEFAULT_COMMAND, args.timeout)
        with args.output.open("xb") as output:
            output.write(result)
    print("Source SHA-256:", hashlib.sha256(raw).hexdigest())
    print("Results SHA-256:", hashlib.sha256(result).hexdigest())


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--source", type=Path, help="Submitted source ZIP")
    source.add_argument("--github", help="Public https://github.com/owner/repo URL")
    parser.add_argument("--commit", help="Full commit SHA for --github")
    parser.add_argument("--tasks", type=Path, required=True, help="Public tasks.jsonl")
    parser.add_argument("--output", type=Path, required=True, help="New results.jsonl path")
    parser.add_argument("--image", default="python:3.13-slim", help="Trusted local runtime image")
    parser.add_argument("--timeout", type=int, default=600, help="Container deadline in seconds")
    parser.add_argument("--command", nargs=argparse.REMAINDER, help="Container command and arguments (last option)")
    args = parser.parse_args()
    if bool(args.github) != bool(args.commit):
        parser.error("Use --github and --commit together.")
    try:
        run(args)
    except subprocess.TimeoutExpired:
        print("A process exceeded its time limit. Check the reviewer machine.", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as exc:
        print(f"{exc.cmd[0]} exited with status {exc.returncode}. Check the revision, runtime, and entry point.", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(f"Retest failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
