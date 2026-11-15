"""Explicit local project associations; the linked document remains the log.

Registration is a CLI operation. MCP clients only read this registry.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlparse


def registry_path():
    override = os.environ.get("ABLETON_PILOT_PROJECTS")
    if override:
        return Path(override).expanduser()
    if sys.platform == "darwin":
        base = Path.home() / "Library/Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "ableton-pilot/projects.json"


def read_registry():
    path = registry_path()
    if not path.exists():
        return {"schema_version": 1, "projects": {}}
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema_version") != 1 or not isinstance(data.get("projects"), dict):
        raise ValueError("Unsupported project registry schema")
    return data


def validate_project(project_id, als_path, doc_url, audio_folder=None):
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", project_id):
        raise ValueError("project_id must be 1–64 lowercase letters, digits, _ or -")
    path = Path(als_path).expanduser().resolve(strict=True)
    if not path.is_file() or path.suffix.lower() != ".als":
        raise ValueError("als_path must identify an existing .als file")
    url = urlparse(doc_url)
    if (url.scheme != "https" or url.netloc != "docs.google.com"
            or not re.fullmatch(r"/document/d/[A-Za-z0-9_-]+(?:/.*)?", url.path)):
        raise ValueError("doc_url must be an HTTPS Google Docs document URL")
    audio = None
    if audio_folder:
        audio = Path(audio_folder).expanduser().resolve(strict=True)
        if not audio.is_dir():
            raise ValueError("audio_folder must be an existing directory")
    return {"project_id": project_id, "als_path": str(path),
            "doc_url": doc_url, "audio_folder": str(audio) if audio else None}


def get_project(project_id):
    entry = read_registry()["projects"].get(project_id)
    if entry is None:
        raise ValueError("Unknown project_id; register the project explicitly first")
    return validate_project(project_id, entry["als_path"], entry["doc_url"],
                            entry.get("audio_folder"))


def register_project(project_id, als_path, doc_url, audio_folder=None, replace=False):
    # A separate local lock also protects atomic replacement of the registry.
    # Registration is supported on macOS/Linux, the current development targets.
    import fcntl
    entry = validate_project(project_id, als_path, doc_url, audio_folder)
    path = registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(str(path) + ".lock", "a", encoding="utf-8") as lock:
        os.chmod(lock.name, 0o600)
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = read_registry()
        old = data["projects"].get(project_id)
        if old is not None and old != entry and not replace:
            raise ValueError("Project already exists; use --replace to change its association")
        data["projects"][project_id] = entry
        name = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=path.parent,
                                             encoding="utf-8", delete=False) as out:
                name = out.name
                json.dump(data, out, indent=2, ensure_ascii=False)
                out.write("\n")
                out.flush()
                os.fsync(out.fileno())
            os.replace(name, path)
        finally:
            if name and os.path.exists(name):
                os.unlink(name)
    return entry


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("project_id")
    parser.add_argument("--als", required=True)
    parser.add_argument("--doc", required=True)
    parser.add_argument("--audio-folder")
    parser.add_argument("--replace", action="store_true")
    args = parser.parse_args()
    try:
        result = register_project(args.project_id, args.als, args.doc,
                                  args.audio_folder, args.replace)
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(1, str(exc) + "\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
