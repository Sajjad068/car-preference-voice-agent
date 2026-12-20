"""Versioned prompt management and unified diff utilities."""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

from app.config import get_settings

# Why: Restrict prompt versions to safe filename characters so user input via
# API routes cannot traverse outside prompts/.
_SAFE_VERSION_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _prompts_dir() -> Path:
    settings = get_settings()
    path = Path(settings.prompts_dir)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _validate_version(version: str) -> str:
    clean = (version or "").strip()
    if not clean or not _SAFE_VERSION_RE.match(clean):
        raise ValueError(f"Invalid prompt version identifier: {version!r}")
    # Allow callers to pass either "v1.1" or "v1.1.md".
    if clean.endswith(".md"):
        clean = clean[:-3]
    return clean


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, str], str]:
    """Parse simple YAML-style key: value frontmatter without extra deps."""
    lines = raw_text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw_text.strip()

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break

    if end_idx is None:
        return {}, raw_text.strip()

    metadata: dict[str, str] = {}
    for line in lines[1:end_idx]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        metadata[key.strip()] = value.strip()

    body = "\n".join(lines[end_idx + 1 :]).strip()
    return metadata, body


def _version_sort_key(version: str) -> tuple[Any, ...]:
    """Sort semantic-like versions (v1.0, v1.1, v1.10) naturally."""
    parts = re.findall(r"\d+|[A-Za-z]+", version)
    return tuple((0, int(p)) if p.isdigit() else (1, p.lower()) for p in parts)


def list_versions() -> list[str]:
    """Return sorted prompt version names found in prompts_dir (excluding CHANGELOG)."""
    pdir = _prompts_dir()
    versions: list[str] = []
    for file_path in pdir.glob("*.md"):
        stem = file_path.stem
        if stem.upper() == "CHANGELOG" or stem.upper() == "README":
            continue
        versions.append(stem)
    return sorted(versions, key=_version_sort_key)


def load_prompt(version: str) -> dict[str, Any]:
    """Load a prompt version file and return {'version', 'content', 'metadata'}."""
    clean = _validate_version(version)
    file_path = _prompts_dir() / f"{clean}.md"
    if not file_path.exists():
        raise FileNotFoundError(f"Prompt version '{clean}' not found at {file_path}")

    raw_text = file_path.read_text(encoding="utf-8")
    metadata, body = _parse_frontmatter(raw_text)
    if "version" not in metadata:
        metadata["version"] = clean
    metadata["path"] = str(file_path)
    return {
        "version": clean,
        "content": body,
        "metadata": metadata,
        "raw": raw_text,
    }


def save_prompt(version: str, content: str) -> dict[str, Any]:
    """Persist a prompt version to prompts/<version>.md and return loaded metadata."""
    clean = _validate_version(version)
    if not isinstance(content, str) or not content.strip():
        raise ValueError("Prompt content must be a non-empty string.")

    file_path = _prompts_dir() / f"{clean}.md"
    normalized = content.strip() + "\n"
    file_path.write_text(normalized, encoding="utf-8")
    return load_prompt(clean)


def diff_prompts(v_from: str, v_to: str) -> str:
    """Return a standard unified diff between two prompt versions."""
    left = load_prompt(v_from)
    right = load_prompt(v_to)
    diff_lines = difflib.unified_diff(
        left["raw"].splitlines(keepends=True),
        right["raw"].splitlines(keepends=True),
        fromfile=f"prompts/{left['version']}.md",
        tofile=f"prompts/{right['version']}.md",
    )
    return "".join(diff_lines)
