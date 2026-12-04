"""Test settings. These must be set before any app module is imported."""
import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / ".pytest_data"
if os.environ.get("PC_KEEP_TEST_DATA") != "1":
    shutil.rmtree(DATA, ignore_errors=True)
os.environ["PC_DATA_DIR"] = str(DATA)
os.environ["PC_NO_WORKER"] = "1"
os.environ["PC_GUARD_PORT"] = "18899"
os.environ["PC_PLANTED_PORT"] = "18100"
os.environ["PC_APP_PORT"] = "18000"
os.environ["ALLOW_REAL_SITES"] = "false"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(ROOT / ".browsers"))
