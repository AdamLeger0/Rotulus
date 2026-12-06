"""Self-contained GitHub auto-updater for Rotulus Windows installations."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from rotulus import __version__

GITHUB_REPO = "AdamLeger0/Rotulus"
RELEASES_LATEST_API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
MAIN_COMMIT_API = f"https://api.github.com/repos/{GITHUB_REPO}/commits/main"
MAIN_ARCHIVE_URL = f"https://github.com/{GITHUB_REPO}/archive/refs/heads/main.zip"
GITHUB_REPO_URL = f"https://github.com/{GITHUB_REPO}"
VERSION_META_FILENAME = ".rotulus_version.json"

_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)")


@dataclass(frozen=True, slots=True)
class UpdateInfo:
    update_available: bool
    current_version: str
    latest_version: str
    current_commit: str
    latest_commit: str
    download_url: str
    release_url: str
    summary: str
    source: str  # "release" | "branch"


def parse_semver(text: str) -> tuple[int, ...]:
    """Parse a version tag like 'v0.1.2' into a comparable integer tuple."""
    match = _SEMVER_RE.match(text.strip())
    if not match:
        return (0,)
    return tuple(int(part) for part in match.group(1).split("."))


def detect_install_root(module_file: Path | None = None) -> Path | None:
    """Return the Windows installer root if running from an installed copy."""
    resolved = (module_file or Path(__file__)).resolve()
    # Layout: <InstallDir>/app/rotulus/updater.py
    app_dir = resolved.parent.parent
    install_root = app_dir.parent
    if (
        app_dir.name.lower() == "app"
        and (app_dir / "rotulus" / "__main__.py").is_file()
        and (install_root / "bin" / "rotulus_cli.py").is_file()
        and not (app_dir / ".git").exists()
        and not (install_root / ".git").exists()
    ):
        return install_root
    return None


def read_installed_metadata(install_root: Path | None) -> dict[str, str]:
    """Read .rotulus_version.json metadata from *install_root*/app if present."""
    if install_root is None:
        return {}
    meta_path = install_root / "app" / VERSION_META_FILENAME
    if not meta_path.is_file():
        return {}
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {str(k): str(v) for k, v in raw.items() if v is not None}


def _http_get_json(url: str, timeout_s: float) -> object:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": f"Rotulus/{__version__}",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8"))


def check_for_updates(timeout_s: float = 6.0, install_root: Path | None = None) -> UpdateInfo:
    """Query GitHub Releases (falling back to main branch commit) for updates."""
    root = install_root if install_root is not None else detect_install_root()
    meta = read_installed_metadata(root)
    current_commit = meta.get("commit", "").strip()

    try:
        release = _http_get_json(RELEASES_LATEST_API, timeout_s=timeout_s)
        if isinstance(release, dict) and release.get("tag_name"):
            tag = str(release["tag_name"])
            latest_ver = tag.lstrip("vV")
            download_url = str(release.get("zipball_url") or MAIN_ARCHIVE_URL)
            assets = release.get("assets")
            if isinstance(assets, list):
                for asset in assets:
                    if isinstance(asset, dict):
                        name = str(asset.get("name", "")).lower()
                        if name.endswith(".zip") and asset.get("browser_download_url"):
                            download_url = str(asset["browser_download_url"])
                            break
            release_url = str(release.get("html_url") or f"{GITHUB_REPO_URL}/releases")
            body = str(release.get("body") or release.get("name") or f"Release {tag}").strip()
            summary = body.splitlines()[0] if body else f"Release {tag}"
            is_newer = parse_semver(latest_ver) > parse_semver(__version__)
            return UpdateInfo(
                update_available=is_newer,
                current_version=__version__,
                latest_version=latest_ver,
                current_commit=current_commit,
                latest_commit="",
                download_url=download_url,
                release_url=release_url,
                summary=summary,
                source="release",
            )
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise RuntimeError(f"GitHub release check failed (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Unable to reach GitHub: {exc.reason}") from exc

    try:
        commit_data = _http_get_json(MAIN_COMMIT_API, timeout_s=timeout_s)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"GitHub update check failed (HTTP {exc.code}).") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Unable to reach GitHub: {exc.reason}") from exc

    if not isinstance(commit_data, dict):
        raise RuntimeError("Unexpected response from GitHub commits API.")

    sha = str(commit_data.get("sha", ""))[:12]
    commit_obj = commit_data.get("commit", {})
    raw_msg = ""
    if isinstance(commit_obj, dict):
        raw_msg = str(commit_obj.get("message", "")).strip()
    first_line = raw_msg.splitlines()[0] if raw_msg else "Latest main branch commit"
    release_url = str(commit_data.get("html_url") or GITHUB_REPO_URL)
    is_newer = bool(current_commit and sha and current_commit != sha)

    return UpdateInfo(
        update_available=is_newer,
        current_version=__version__,
        latest_version=__version__,
        current_commit=current_commit,
        latest_commit=sha,
        download_url=MAIN_ARCHIVE_URL,
        release_url=release_url,
        summary=first_line,
        source="branch",
    )


def _copy_tree_filtered(src_dir: Path, dst_dir: Path) -> None:
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    shutil.copytree(
        src_dir,
        dst_dir,
        ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
    )


def _find_extracted_source_root(extract_dir: Path) -> Path:
    for candidate in extract_dir.rglob("__main__.py"):
        if candidate.parent.name == "rotulus":
            return candidate.parent.parent
    raise RuntimeError("Update archive did not contain rotulus/__main__.py.")


def apply_update(
    info: UpdateInfo,
    install_root: Path | None = None,
    timeout_s: float = 30.0,
) -> Path:
    """Download and apply *info* into *install_root* without modifying user config."""
    root = install_root if install_root is not None else detect_install_root()
    if root is None:
        raise RuntimeError(
            "Automatic in-place updates require the Windows Installer installation. "
            "If running from git or pip, update with 'git pull' or "
            "'pip install --upgrade --force-reinstall git+https://github.com/AdamLeger0/Rotulus.git'."
        )

    app_dir = root / "app"
    if not app_dir.is_dir() or not (root / "bin" / "rotulus_cli.py").is_file():
        raise RuntimeError(f"Invalid Rotulus installation directory: {root}")

    temp_dir = Path(tempfile.mkdtemp(prefix="rotulus_update_"))
    try:
        zip_path = temp_dir / "update.zip"
        req = urllib.request.Request(
            info.download_url,
            headers={"User-Agent": f"Rotulus/{__version__}"},
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            zip_path.write_bytes(resp.read())

        extract_dir = temp_dir / "src"
        with zipfile.ZipFile(zip_path, "r") as zf:
            names = [name.replace("\\", "/") for name in zf.namelist()]
            if not any(name.endswith("/rotulus/__main__.py") or name == "rotulus/__main__.py" for name in names):
                raise RuntimeError("Downloaded archive is missing rotulus/__main__.py.")
            zf.extractall(extract_dir)

        src_root = _find_extracted_source_root(extract_dir)
        _copy_tree_filtered(src_root / "rotulus", app_dir / "rotulus")

        for subdir in ("config", "docs"):
            src_sub = src_root / subdir
            if src_sub.is_dir():
                _copy_tree_filtered(src_sub, app_dir / subdir)

        for filename in ("README.md", "pyproject.toml", "uninstall.ps1"):
            src_file = src_root / filename
            if src_file.is_file():
                shutil.copy2(src_file, app_dir / filename)

        src_uninstaller = src_root / "uninstall.ps1"
        if src_uninstaller.is_file():
            shutil.copy2(src_uninstaller, root / "uninstall.ps1")

        meta_path = app_dir / VERSION_META_FILENAME
        tmp_meta = meta_path.with_suffix(".json.tmp")
        meta_payload = {
            "version": info.latest_version or __version__,
            "commit": info.latest_commit,
            "source": info.source,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        tmp_meta.write_text(json.dumps(meta_payload, indent=2), encoding="utf-8")
        os.replace(tmp_meta, meta_path)
        return root
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
