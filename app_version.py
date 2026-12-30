import subprocess
from pathlib import Path


VERSION_FILE = "VERSION"


def resolve_app_version(project_dir: Path) -> str:
    if (project_dir / ".git").exists():
        try:
            result = subprocess.run(
                ["git", "--no-optional-locks", "describe", "--tags", "--abbrev=0"],
                cwd=project_dir, check=True, capture_output=True, encoding="utf-8", errors="replace", timeout=5,
            )
            if version := result.stdout.strip():
                return version
        except (OSError, subprocess.SubprocessError):
            pass

    try:
        return (project_dir / VERSION_FILE).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""
