"""Local skill library management for ``.agents/skills`` + ``skills-lock.json``.

Skills are plain ``SKILL.md`` files with YAML frontmatter (``name`` and
``description``). Uploads and remote installs are validated, sanitized against
path traversal, and recorded with a SHA-256 lock entry.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import yaml

MAX_SKILL_BYTES = 512_000
MAX_ZIP_BYTES = 2_000_000
MAX_ZIP_FILES = 200
ALLOWED_SOURCE_HOSTS = {"github.com", "www.github.com", "raw.githubusercontent.com"}
_GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def utc_stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _assert_no_traversal(raw: str, label: str) -> None:
    text = str(raw or "")
    normalized = text.replace("\\", "/")
    if "\x00" in text or normalized.startswith("/") or ".." in Path(normalized).parts or ".." in normalized.split("/"):
        raise ValueError(f"unsafe path traversal in {label}")


def slugify(name: str) -> str:
    _assert_no_traversal(name, "skill name")
    if "/" in str(name) or "\\" in str(name):
        raise ValueError("skill name must not contain path separators")
    slug = re.sub(r"[^a-z0-9]+", "-", str(name).strip().lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)[:64]
    if not slug:
        raise ValueError("skill name must contain letters or numbers")
    return slug


def _safe_slug(slug: str) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,63}", slug or ""):
        raise ValueError("invalid skill name")
    return slug


def parse_skill_markdown(text: str) -> dict[str, Any]:
    if not isinstance(text, str) or not text.strip():
        raise ValueError("SKILL.md is empty")
    if len(text.encode("utf-8")) > MAX_SKILL_BYTES:
        raise ValueError("SKILL.md is too large")
    if not text.startswith("---"):
        raise ValueError("SKILL.md requires YAML frontmatter with name and description")
    parts = text.split("---", 2)
    if len(parts) < 3:
        raise ValueError("SKILL.md frontmatter is not terminated")
    try:
        meta = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError as exc:
        raise ValueError(f"invalid frontmatter: {exc}") from exc
    if not isinstance(meta, dict):
        raise ValueError("frontmatter must be a mapping")
    name = str(meta.get("name") or "").strip()
    description = str(meta.get("description") or "").strip()
    if not name or len(name) > 80:
        raise ValueError("frontmatter requires a name (1-80 chars)")
    if not description or len(description) > 600:
        raise ValueError("frontmatter requires a description (1-600 chars)")
    body = parts[2].strip()
    if not body:
        raise ValueError("SKILL.md body is empty")
    return {
        "name": name,
        "description": description,
        "slug": slugify(name),
        "body_chars": len(body),
        "markdown": text,
        "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
    }


def extract_skill_from_zip(data: bytes) -> str:
    if len(data) > MAX_ZIP_BYTES:
        raise ValueError("zip is too large")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("invalid zip file") from exc
    with archive:
        infos = archive.infolist()
        if len(infos) > MAX_ZIP_FILES:
            raise ValueError("zip contains too many files")
        total = sum(info.file_size for info in infos)
        if total > MAX_ZIP_BYTES * 4:
            raise ValueError("zip expands to too much data")
        candidates: list[zipfile.ZipInfo] = []
        for info in infos:
            raw_name = info.filename.replace("\\", "/")
            if raw_name.startswith("/") or ".." in Path(raw_name).parts:
                raise ValueError("zip contains an unsafe path")
            if info.is_dir():
                continue
            if Path(raw_name).name.lower() == "skill.md":
                candidates.append(info)
        if not candidates:
            raise ValueError("zip does not contain a SKILL.md")
        candidates.sort(key=lambda item: len(Path(item.filename).parts))
        raw = archive.read(candidates[0])
        if len(raw) > MAX_SKILL_BYTES:
            raise ValueError("SKILL.md is too large")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("SKILL.md must be UTF-8") from exc


def load_lock(lock_path: Path) -> dict[str, Any]:
    if not lock_path.is_file():
        return {"version": 1, "skills": {}}
    try:
        data = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 1, "skills": {}}
    if not isinstance(data, dict):
        return {"version": 1, "skills": {}}
    data.setdefault("version", 1)
    if not isinstance(data.get("skills"), dict):
        data["skills"] = {}
    return data


def save_lock(lock_path: Path, lock: dict[str, Any]) -> None:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = lock_path.with_suffix(lock_path.suffix + ".tmp")
    tmp.write_text(json.dumps(lock, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(lock_path)


def skill_file(skills_root: Path, slug: str, *, create: bool = False) -> tuple[Path, Path]:
    clean = _safe_slug(slug)
    root = skills_root.resolve()
    directory = (root / clean).resolve()
    if root != directory and root not in directory.parents:
        raise ValueError("path traversal rejected")
    if create:
        directory.mkdir(parents=True, exist_ok=True)
    return directory, directory / "SKILL.md"


def list_skills(skills_root: Path, lock_path: Path) -> list[dict[str, Any]]:
    lock = load_lock(lock_path)
    locked = lock.get("skills") or {}
    discovered: dict[str, dict[str, Any]] = {}
    if skills_root.is_dir():
        for child in sorted(skills_root.iterdir()):
            if not child.is_dir():
                continue
            path = child / "SKILL.md"
            if not path.is_file():
                continue
            slug = child.name
            try:
                parsed = parse_skill_markdown(path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                discovered[slug] = {
                    "name": slug, "description": "", "slug": slug, "source": "local",
                    "sha256": "", "locked": False, "installed_agents": [],
                    "error": str(exc), "body_chars": 0, "path": f".agents/skills/{slug}/SKILL.md",
                }
                continue
            entry = locked.get(slug) if isinstance(locked, dict) else None
            discovered[slug] = {
                "name": parsed["name"],
                "slug": slug,
                "description": parsed["description"],
                "body_chars": parsed["body_chars"],
                "sha256": parsed["sha256"],
                "locked_sha256": (entry or {}).get("sha256"),
                "source": (entry or {}).get("source", "local"),
                "installed_at": (entry or {}).get("installed_at"),
                "installed_agents": (entry or {}).get("installed_agents", ["orx"]),
                "locked": bool(entry),
                "path": f".agents/skills/{slug}/SKILL.md",
            }
    for slug, entry in (locked.items() if isinstance(locked, dict) else []):
        if slug not in discovered and isinstance(entry, dict):
            discovered[slug] = {
                "name": entry.get("name", slug),
                "slug": slug,
                "description": entry.get("description", ""),
                "body_chars": 0,
                "sha256": "",
                "locked_sha256": entry.get("sha256"),
                "source": entry.get("source", "local"),
                "installed_at": entry.get("installed_at"),
                "installed_agents": entry.get("installed_agents", ["orx"]),
                "locked": True,
                "missing": True,
                "path": f".agents/skills/{slug}/SKILL.md",
            }
    return sorted(discovered.values(), key=lambda item: item["name"].lower())


def install_skill(
    skills_root: Path,
    lock_path: Path,
    markdown: str,
    *,
    source: str = "upload",
    agents: list[str] | None = None,
) -> dict[str, Any]:
    parsed = parse_skill_markdown(markdown)
    slug = parsed["slug"]
    directory, path = skill_file(skills_root, slug, create=True)
    path.write_text(markdown, encoding="utf-8")
    lock = load_lock(lock_path)
    entry = {
        "name": parsed["name"],
        "description": parsed["description"],
        "sha256": parsed["sha256"],
        "source": source,
        "installed_at": utc_stamp(),
        "installed_agents": agents or ["orx"],
    }
    lock["skills"][slug] = entry
    save_lock(lock_path, lock)
    return {
        "name": parsed["name"],
        "slug": slug,
        "description": parsed["description"],
        "sha256": parsed["sha256"],
        "source": source,
        "installed_at": entry["installed_at"],
        "installed_agents": entry["installed_agents"],
        "locked": True,
        "body_chars": parsed["body_chars"],
        "path": f".agents/skills/{slug}/SKILL.md",
        "directory": str(directory),
    }


def remove_skill(skills_root: Path, lock_path: Path, slug: str) -> bool:
    clean = _safe_slug(slug)
    lock = load_lock(lock_path)
    existed = False
    directory = skills_root.resolve() / clean
    if directory.exists() and directory.resolve().parent == skills_root.resolve():
        shutil.rmtree(directory)
        existed = True
    if clean in lock.get("skills", {}):
        del lock["skills"][clean]
        save_lock(lock_path, lock)
        existed = True
    return existed


def _find_skill_files(root: Path) -> list[Path]:
    found: list[Path] = []
    for candidate in [root / "SKILL.md", *sorted(root.glob("*/SKILL.md")), *sorted(root.glob("*/*/SKILL.md"))]:
        if candidate.is_file() and candidate not in found:
            found.append(candidate)
    return found


def _http_get_text(url: str, timeout: float = 10.0) -> str:
    response = httpx.get(url, timeout=timeout, follow_redirects=True)
    if response.status_code >= 400:
        raise ValueError(f"HTTP {response.status_code} from source")
    return response.text


def resolve_github_source(source: str) -> dict[str, str]:
    """Parse a GitHub repo URL, ``owner/repo`` shorthand, or raw SKILL.md URL."""
    raw = source.strip()
    if not raw:
        raise ValueError("source is required")
    if raw.startswith(("http://", "https://")):
        parsed = urlparse(raw)
        host = (parsed.hostname or "").lower()
        if host not in ALLOWED_SOURCE_HOSTS:
            raise ValueError("only GitHub sources are supported")
        path = parsed.path.strip("/")
        if host == "raw.githubusercontent.com" or path.lower().endswith("skill.md"):
            return {"kind": "raw", "url": raw}
        segments = [segment for segment in path.split("/") if segment]
        if len(segments) < 2:
            raise ValueError("GitHub URL must point to owner/repo")
        owner, repo = segments[0], segments[1].removesuffix(".git")
        subpath = "/".join(segments[2:]) if len(segments) > 2 else ""
        return {"kind": "repo", "owner": owner, "repo": repo, "subpath": subpath, "url": raw}
    if raw.startswith("git@"):
        match = re.match(r"git@github\.com:([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?$", raw)
        if not match:
            raise ValueError("unsupported git source")
        return {"kind": "repo", "owner": match.group(1), "repo": match.group(2), "subpath": "", "url": raw}
    if _GITHUB_REPO_RE.match(raw):
        owner, repo = raw.split("/", 1)
        return {"kind": "repo", "owner": owner, "repo": repo.removesuffix(".git"), "subpath": "", "url": raw}
    raise ValueError("source must be a GitHub repo URL, owner/repo, or raw SKILL.md URL")


def fetch_skill_markdown(source: str, *, timeout: float = 20.0) -> tuple[str, str]:
    """Fetch a SKILL.md from a safe GitHub source. Returns (markdown, origin)."""
    info = resolve_github_source(source)
    if info["kind"] == "raw":
        return _http_get_text(info["url"], timeout=min(timeout, 12.0)), info["url"]
    owner, repo = info["owner"], info["repo"]
    clone_url = f"https://github.com/{owner}/{repo}.git"
    with tempfile.TemporaryDirectory(prefix="orx-skill-") as tmp:
        dest = Path(tmp) / "repo"
        try:
            subprocess.run(
                ["git", "clone", "--depth", "1", "--quiet", clone_url, str(dest)],
                capture_output=True,
                text=True,
                timeout=max(5.0, timeout),
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            dest = None  # type: ignore[assignment]
        if dest is not None and dest.is_dir():
            if info.get("subpath"):
                _assert_no_traversal(info["subpath"], "repository subpath")
            base = (dest / info["subpath"]).resolve() if info.get("subpath") else dest.resolve()
            if not base.is_relative_to(dest.resolve()):
                raise ValueError("unsafe repository subpath")
            if not base.is_dir():
                raise ValueError("subpath not found in repository")
            files = _find_skill_files(base)
            if not files:
                raise ValueError("repository does not contain a SKILL.md")
            return files[0].read_text(encoding="utf-8"), clone_url
    # Fallback: raw GitHub endpoints on default branches.
    for branch in ("main", "master"):
        for path in ("SKILL.md", f"skills/{repo}/SKILL.md", f"{repo}/SKILL.md"):
            url = f"https://raw.githubusercontent.com/{owner}/{repo}/{branch}/{path}"
            try:
                return _http_get_text(url, timeout=min(timeout, 10.0)), url
            except Exception:  # noqa: BLE001 - try next candidate
                continue
    raise ValueError("could not fetch SKILL.md from GitHub source")


def skill_upload_from_bytes(filename: str, data: bytes) -> str:
    if filename:
        _assert_no_traversal(filename, "upload filename")
        if "/" in filename or "\\" in filename:
            raise ValueError("upload filename must not contain path separators")
    if len(data) > MAX_ZIP_BYTES:
        raise ValueError("upload is too large")
    lower = (filename or "").lower()
    if lower.endswith(".zip") or data[:4] == b"PK\x03\x04":
        return extract_skill_from_zip(data)
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("SKILL.md must be UTF-8") from exc
