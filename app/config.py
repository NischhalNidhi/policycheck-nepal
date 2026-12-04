"""Settings, read from environment variables or the .env file in the project root."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    path = ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _flag(name: str, default: str = "false") -> bool:
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


MODE = os.environ.get("PC_MODE", "demo")                 # demo = planted sites only
ALLOW_REAL_SITES = _flag("ALLOW_REAL_SITES")              # turn on only after ethics approval
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "")      # empty = built-in pattern reader

DATA_DIR = Path(os.environ.get("PC_DATA_DIR", str(ROOT / "var")))
DB_PATH = DATA_DIR / "policycheck.db"
SCANS_DIR = DATA_DIR / "scans"
KEY_DIR = DATA_DIR / "keys"

GUARD_PORT = int(os.environ.get("PC_GUARD_PORT", "8899"))
PLANTED_PORT = int(os.environ.get("PC_PLANTED_PORT", "8100"))
APP_PORT = int(os.environ.get("PC_APP_PORT", "8000"))
# Where the scanner's browser keeps its temporary profile. Must not be a folder that a sync or
# scanning tool watches (on this PC, folders under E:\Herald make Chromium hang when it closes).
SCAN_TEMP = Path(os.environ.get("PC_SCAN_TEMP", "") or __import__("tempfile").gettempdir())
SCAN_HARD_LIMIT = int(os.environ.get("PC_SCAN_HARD_LIMIT", "300"))   # seconds, then the scanner is killed
JOB_HOLD_SECONDS = 600                                                 # a running job is held this long
KEEP_DAYS = 30
SCAN_LOCATION = os.environ.get("PC_SCAN_LOCATION", "this laptop (demo)")
SCANNER_VERSION = "0.1.0"
START_WORKER = not _flag("PC_NO_WORKER")
# Public copies of the demo sites live at https://pc-<name>.<PC_DEMO_DOMAIN>/ (empty = local .test names).
DEMO_DOMAIN = os.environ.get("PC_DEMO_DOMAIN", "").strip()
SCANS_PER_HOUR = int(os.environ.get("PC_SCANS_PER_HOUR", "6"))       # per visitor
MAX_WAITING = int(os.environ.get("PC_MAX_WAITING", "5"))             # scans queued or running before new ones are refused

for d in (DATA_DIR, SCANS_DIR, KEY_DIR):
    d.mkdir(parents=True, exist_ok=True)
