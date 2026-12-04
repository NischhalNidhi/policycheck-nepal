"""Build the Cloudflare Pages upload for the demo sites:  python deploy/pages/build.py  ->  deploy/pages/dist/"""
import json, shutil
from pathlib import Path
HERE = Path(__file__).resolve().parent
SRC = HERE.parent.parent / "tests" / "planted_sites"
DIST = HERE / "dist"
shutil.rmtree(DIST, ignore_errors=True)
DIST.mkdir()
sites = []
for d in sorted(SRC.glob("*.test")):
    name = d.name.removesuffix(".test")
    shutil.copytree(d, DIST / name)
    sites.append(name)
(DIST / "_worker.js").write_text((HERE / "_worker.js").read_text().replace("__SITES__", json.dumps(sites)))
(DIST / "404.html").write_text("<!doctype html><title>Not found</title><p>Not found</p>")
print(len(sites), "sites:", ", ".join(sites))
