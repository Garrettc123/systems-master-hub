#!/usr/bin/env python3
"""Garcar fleet sync: authenticated, default-branch-only, fail-closed local mirror.

No forced resets, merges of divergent commits, pushes, secrets, or deployments.
Requires Python 3.11+, git and an authenticated gh CLI logged in as OWNER.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

OWNER_PATTERN = re.compile(r"^[A-Za-z0-9-]{1,39}$")
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+$")
GOOD = {"CLONED", "UPDATED", "UP_TO_DATE", "EMPTY_REPO", "ARCHIVED_SKIPPED"}


def command(argv: list[str], *, cwd: Path | None = None, timeout: int = 150) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never", GH_PROMPT_DISABLED="1")
    try:
        return subprocess.run(argv, cwd=cwd, env=env, capture_output=True,
                              text=True, timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return subprocess.CompletedProcess(argv, 124, "", type(exc).__name__)


def must_ok(argv: list[str]) -> str:
    result = command(argv, timeout=60)
    if result.returncode:
        raise RuntimeError(f"Required command failed: {argv[0]} (exit {result.returncode}). No changes made.")
    return result.stdout.strip()


def validate_owner(owner: str) -> str:
    if not OWNER_PATTERN.fullmatch(owner):
        raise ValueError("Invalid GitHub owner")
    return owner


def validate_name(name: str) -> str:
    if not REPO_PATTERN.fullmatch(name) or name in {".", ".."} or "/" in name:
        raise ValueError("Unsafe repository name")
    return name


def clone_url(owner: str, name: str, protocol: str) -> str:
    owner, name = validate_owner(owner), validate_name(name)
    if protocol == "ssh":
        return f"git@github.com:{owner}/{name}.git"
    if protocol == "https":
        return f"https://github.com/{owner}/{name}.git"
    raise ValueError("GARCAR_GIT_PROTO must be https or ssh")


def origin_matches(url: str, owner: str, name: str) -> bool:
    # Do not normalize or accept user-info URLs; credentials must not be in remotes.
    expected = {clone_url(owner, name, "ssh"), clone_url(owner, name, "https"),
                f"ssh://git@github.com/{owner}/{name}.git"}
    return url.rstrip("/").casefold() in {v.casefold() for v in expected}


def list_repos(owner: str, *, max_repos: int = 10000) -> list[dict[str, Any]]:
    """gh api --paginate --slurp performs *complete* owner inventory (private when authorized)."""
    must_ok(["git", "--version"])
    must_ok(["gh", "--version"])
    must_ok(["gh", "auth", "status"])
    login = must_ok(["gh", "api", "user", "--jq", ".login"])
    if login.casefold() != owner.casefold():
        raise RuntimeError("FAIL-CLOSED: gh authenticated as a different user; cannot claim complete private inventory")
    result = command(["gh", "api", "--paginate", "--slurp", "--method", "GET",
                      "user/repos?affiliation=owner&per_page=100"], timeout=240)
    if result.returncode:
        raise RuntimeError(f"GitHub repository enumeration failed (exit {result.returncode}); no sync attempted")
    pages = json.loads(result.stdout)
    if not isinstance(pages, list) or any(not isinstance(p, list) for p in pages):
        raise RuntimeError("Unexpected GitHub pagination format; no sync attempted")
    repos = [r for page in pages for r in page]
    if not repos or len(repos) > max_repos:
        raise RuntimeError("Empty or oversized repository listing; no sync attempted")
    names: set[str] = set()
    for r in repos:
        if not isinstance(r, dict) or r.get("owner", {}).get("login", "").casefold() != owner.casefold():
            raise RuntimeError("Repository outside authenticated owner scope; no sync attempted")
        name = validate_name(str(r.get("name", "")))
        if name.casefold() in names:
            raise RuntimeError("Duplicate repository names; no sync attempted")
        names.add(name.casefold())
        branch = r.get("default_branch")
        if branch is not None:
            if not isinstance(branch, str) or not branch or branch.startswith("-"):
                raise RuntimeError("Invalid GitHub default branch in inventory")
            if command(["git", "check-ref-format", "--branch", branch], timeout=10).returncode:
                raise RuntimeError("Invalid Git branch ref in inventory")
    return sorted(repos, key=lambda r: r["name"].casefold())


def safe_root(folder: Path) -> Path:
    folder = folder.expanduser().absolute()
    # Reject symlinks in any existing path component, not only the last one.
    for part in (folder, *folder.parents):
        if part.is_symlink():
            raise RuntimeError("Repository root or ancestor is a symlink")
    if folder.exists() and not folder.is_dir():
        raise RuntimeError("Repository root is not a directory")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def sync_one(repo: dict[str, Any], root: Path, *, owner: str, protocol: str) -> dict[str, Any]:
    name = repo["name"]
    branch = repo.get("default_branch")
    target = root / name
    result: dict[str, Any] = {"repo": name, "default_branch": branch, "status": "UNKNOWN", "head_sha": None}

    def finish(status: str, detail: str = "", sha: str | None = None) -> dict[str, Any]:
        return {**result, "status": status, "detail": detail, "head_sha": sha}

    if not branch:
        return finish("EMPTY_REPO", "No default branch")
    if repo.get("archived"):
        return finish("ARCHIVED_SKIPPED", "Archived repository left untouched")
    expected = clone_url(owner, name, protocol)
    if target.is_symlink():
        return finish("SYMLINK_SKIPPED", "Target is a symlink")
    if not target.exists():
        clone = command(["git", "clone", "--quiet", "--origin", "origin", "--branch", branch,
                         "--", expected, str(target)], timeout=300)
        if clone.returncode:
            return finish("CLONE_FAILED", f"git clone exited {clone.returncode}; stderr withheld")
        sha = command(["git", "rev-parse", "HEAD"], cwd=target)
        return finish("CLONED", "Default branch cloned", sha.stdout.strip() if not sha.returncode else None)
    if not target.is_dir() or not (target / ".git").is_dir() or (target / ".git").is_symlink():
        return finish("NONSTANDARD_PATH_SKIPPED", "Not an ordinary Git checkout")
    origin = command(["git", "remote", "get-url", "origin"], cwd=target)
    if origin.returncode or not origin_matches(origin.stdout.strip(), owner, name):
        return finish("REMOTE_MISMATCH_SKIPPED", "Origin does not match expected GitHub repository")
    head = command(["git", "rev-parse", "HEAD"], cwd=target)
    head_before = head.stdout.strip() if not head.returncode else None
    current = command(["git", "symbolic-ref", "--quiet", "--short", "HEAD"], cwd=target)
    if current.returncode:
        return finish("DETACHED_SKIPPED", "Pinned/detached checkout", head_before)
    if current.stdout.strip() != branch:
        return finish("NON_DEFAULT_BRANCH_SKIPPED", "Feature branch preserved", head_before)
    dirty = command(["git", "status", "--porcelain", "--untracked-files=normal"], cwd=target)
    if dirty.returncode:
        return finish("STATUS_FAILED", "Unable to determine cleanliness", head_before)
    if dirty.stdout.strip():
        return finish("DIRTY_SKIPPED", "Uncommitted or untracked work preserved", head_before)
    # Do not prune or update unrelated refs: fetch only the default branch.
    refspec = f"refs/heads/{branch}:refs/remotes/origin/{branch}"
    fetch = command(["git", "fetch", "--no-tags", "origin", refspec], cwd=target, timeout=300)
    if fetch.returncode:
        return finish("FETCH_FAILED", f"git fetch exited {fetch.returncode}; stderr withheld", head_before)
    remote_ref = f"refs/remotes/origin/{branch}"
    remote = command(["git", "rev-parse", "--verify", remote_ref], cwd=target)
    if remote.returncode:
        return finish("REMOTE_BRANCH_MISSING", "Default remote branch missing", head_before)
    if remote.stdout.strip() == head_before:
        return finish("UP_TO_DATE", "Head matches verified origin default branch", head_before)
    ancestor = command(["git", "merge-base", "--is-ancestor", "HEAD", remote_ref], cwd=target)
    if ancestor.returncode:
        return finish("DIVERGED_MANUAL", "Non-fast-forward history; untouched", head_before)
    update = command(["git", "merge", "--ff-only", remote_ref], cwd=target)
    if update.returncode:
        return finish("MERGE_FAILED", f"Fast-forward failed (exit {update.returncode})", head_before)
    after = command(["git", "rev-parse", "HEAD"], cwd=target)
    return finish("UPDATED", "Verified fast-forward", after.stdout.strip() if not after.returncode else None)


def write_report(root: Path, owner: str, results: list[dict[str, Any]], *, scope: str) -> tuple[Path, dict[str, Any]]:
    counts = dict(sorted(Counter(r["status"] for r in results).items()))
    payload: dict[str, Any] = {
        "schema": "garcar.fleet_sync.v2", "owner": owner,
        "inventory_scope": scope, "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "total": len(results), "counts": counts, "results": sorted(results, key=lambda r: r["repo"].casefold()),
        "digest_type": "SHA-256 integrity checksum (not a signature or tamper-proof seal)",
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    payload["report_sha256"] = hashlib.sha256(raw).hexdigest()
    fd, tmp = tempfile.mkstemp(prefix=".fleet-sync-", suffix=".tmp", dir=root)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            os.fchmod(out.fileno(), 0o600)
            json.dump(payload, out, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        destination = root / "sync_report.json"
        os.replace(tmp, destination)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return destination, payload


def main() -> int:
    owner = validate_owner(os.getenv("GARCAR_GH_OWNER", "Garrettc123"))
    proto = os.getenv("GARCAR_GIT_PROTO", "https").lower()
    if proto not in {"https", "ssh"}:
        raise ValueError("Invalid GARCAR_GIT_PROTO")
    workers = int(os.getenv("GARCAR_SYNC_WORKERS", "6"))
    if not 1 <= workers <= 12:
        raise ValueError("GARCAR_SYNC_WORKERS must be 1..12")
    # Authenticate and finish inventory before creating any local directories.
    repos = list_repos(owner)
    root = safe_root(Path(os.getenv("GARCAR_REPOS_DIR", str(Path.home() / "garcar-repos"))))
    print(f"Authenticated owner inventory: {len(repos)} repositories. Sync destination: {root}")
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(lambda r: sync_one(r, root, owner=owner, protocol=proto), repos))
    report_path, payload = write_report(root, owner, rows, scope="authenticated owner listing via gh api --paginate")
    print("Counts:", json.dumps(payload["counts"], sort_keys=True))
    print("Report:", report_path, "SHA-256:", payload["report_sha256"])
    attention = [r for r in rows if r["status"] not in GOOD]
    if attention:
        for item in attention:
            print(f"REVIEW {item['repo']}: {item['status']} — {item['detail']}")
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RuntimeError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"FAIL-CLOSED: {exc}", file=sys.stderr)
        sys.exit(3)