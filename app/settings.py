import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            line = line.split("#", 1)[0].strip()
            if "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


DRY_RUN = env("DRY_RUN", "true").lower() == "true"
DB_PATH = env("DB_PATH", str(ROOT / "leads.db"))
# Serve the app under a sub-path, e.g. "/villa-agent" for shreedash.com/villa-agent
BASE_PATH = "/" + env("BASE_PATH", "").strip("/") if env("BASE_PATH", "").strip("/") else ""
PUBLIC_BASE_URL = env("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
CLAUDE_MODEL = env("CLAUDE_MODEL", "claude-opus-5-5")
CALL_WINDOW_START = int(env("CALL_WINDOW_START", "10"))
CALL_WINDOW_END = int(env("CALL_WINDOW_END", "20"))


def load_project() -> dict:
    return yaml.safe_load((ROOT / "config" / "project.yaml").read_text())
