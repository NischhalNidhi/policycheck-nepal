"""Runs one scan end to end: start the scanner program, store what it saw, read the policy, run the rules, seal the evidence."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from sqlmodel import select

from app import claims as claims_mod
from app import classify, config, evidence, rules
from app.db import Claim, Cookie, Finding, FormField, Manifest, Policy, RequestRow, Scan, Visit, session
from app.queue import claim_next
from app.text import detect_language, extract_text

# Only these environment variables reach the scanner. Keys and settings stay behind.
# Variables that never reach the scanner: anything that looks like a key or secret, and the app's own settings.
SECRET_LIKE = re.compile(r"KEY|TOKEN|SECRET|PASS|CREDENTIAL|AUTH|COOKIE|SESSION|API|^PC_|ANTHROPIC|GEMINI|CLAUDE|ALLOW_REAL_SITES", re.I)


def set_scan(scan_id: str, **values) -> None:
    with session() as s:
        scan = s.get(Scan, scan_id)
        for k, v in values.items():
            setattr(scan, k, v)
        s.add(scan)
        s.commit()


def kill_tree(pid: int) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.killpg(pid, 9)
        except Exception:
            pass


def scanner_env() -> dict:
    env = {k: v for k, v in os.environ.items() if not SECRET_LIKE.search(k)}
    env.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(config.ROOT / ".browsers"))
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_scanner(scan_id: str, url: str, scan_dir: Path, hard_limit: int) -> str:
    """Each scan gets its own temporary folder for the browser profile, deleted afterwards."""
    tmp = config.SCAN_TEMP / f"pc-{scan_id}"
    tmp.mkdir(parents=True, exist_ok=True)
    try:
        return _run_scanner(scan_id, url, scan_dir, hard_limit, tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _run_scanner(scan_id: str, url: str, scan_dir: Path, hard_limit: int, tmp: Path) -> str:
    """Returns 'ok' or 'timed_out'. The scanner gets the address, its output folder and the guard address only."""
    job = {"url": url, "out": str(scan_dir), "proxy": f"http://127.0.0.1:{config.GUARD_PORT}"}
    job_path = scan_dir / "job.json"
    job_path.write_text(json.dumps(job), encoding="utf-8")
    kwargs = {"start_new_session": True} if os.name != "nt" else {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    proc = subprocess.Popen([sys.executable, "-m", "scanner.scan", "--job", str(job_path)], cwd=str(config.ROOT),
                            stdout=subprocess.PIPE, stderr=open(scan_dir / "scanner.log", "w", encoding="utf-8"),
                            text=True, encoding="utf-8", env={**scanner_env(), "TEMP": str(tmp), "TMP": str(tmp)}, **kwargs)
    timed_out = threading.Event()

    def on_timeout():
        timed_out.set()
        kill_tree(proc.pid)

    timer = threading.Timer(hard_limit, on_timeout)
    timer.start()
    try:
        for line in proc.stdout:
            if line.startswith("STEP "):
                set_scan(scan_id, step=line[5:].strip())
        proc.wait()
    finally:
        timer.cancel()
    return "timed_out" if timed_out.is_set() else "ok"


def ingest(scan_id: str, site_url: str, obs: dict) -> dict:
    """Store what the scanner saw. Returns the IDs and facts the analysis needs."""
    site = classify.etld1(classify.host_of(site_url))
    out = {"visit_ids": {}, "requests": [], "clicks": {}, "banner_a": "none", "policy": None, "fields": []}
    with session() as s:
        for v in obs.get("visits", []):
            before, after = v.get("screenshot_before") or {}, v.get("screenshot_after") or {}
            row = Visit(scan_id=scan_id, mode=v["mode"], banner_found=v["banner_state"], banner_method=v.get("banner_method", ""),
                        button_text=v.get("button_text"), click_confirmed=v.get("click_confirmed"),
                        screenshot_path=before.get("file"), sha256=before.get("sha256"),
                        screenshot_after_path=after.get("file"), sha256_after=after.get("sha256"))
            s.add(row)
            s.flush()
            out["visit_ids"][v["mode"]] = row.id
            if v["mode"] == "none":
                out["banner_a"] = v["banner_state"]
            else:
                out["clicks"][v["mode"]] = v.get("click_confirmed")
            for r in v.get("requests", []):
                if not r["url"].startswith(("http://", "https://")):
                    continue
                c = classify.classify(r["url"], site)
                rr = RequestRow(visit_id=row.id, page_url=r.get("page_url", ""), req_url=r["url"], method=r.get("method", "GET"),
                                type=r.get("type", ""), etld1=c["etld1"], category=c["category"], entity=c["entity"],
                                t_ms=r.get("t_ms", 0), before_choice=bool(r.get("before_choice", True)))
                s.add(rr)
                s.flush()
                out["requests"].append({"id": rr.id, "visit": v["mode"], "url": rr.req_url, "category": rr.category,
                                        "entity": rr.entity, "etld1": rr.etld1, "before_choice": rr.before_choice, "t_ms": rr.t_ms})
            for ck in v.get("cookies", []):
                domain = ck["domain"].lstrip(".")
                s.add(Cookie(visit_id=row.id, name=ck["name"], domain=ck["domain"], expires=ck.get("expires", -1),
                             third_party=classify.etld1(domain) != site))
        for page in obs.get("pages", []):
            for f in page.get("fields", []):
                ff = FormField(scan_id=scan_id, page_url=page["page_url"], kind=f["kind"], label_text=f.get("label", "")[:200],
                               selector=f.get("selector", "")[:200], page_links_policy=bool(page.get("has_policy_link")))
                s.add(ff)
                s.flush()
                out["fields"].append({"id": ff.id, "kind": ff.kind, "label": ff.label_text, "page_url": ff.page_url,
                                      "page_links_policy": ff.page_links_policy})
        pol = obs.get("policy")
        if pol:
            text = extract_text(pol.get("html", ""))
            lang, preeti = detect_language(text)
            prow = Policy(scan_id=scan_id, url=pol["url"], found_via=pol.get("found_via", ""), lang=lang, is_preeti=preeti,
                          text=text, sha256=evidence.sha256(text.encode("utf-8")))
            s.add(prow)
            s.flush()
            out["policy"] = {"id": prow.id, "url": prow.url, "found_via": prow.found_via,
                             "text_ok": len(text) >= 40 and not preeti and not pol.get("file"),
                             "text": text, "lang": lang, "is_file": bool(pol.get("file"))}
        s.commit()
    return out


def analyse(scan_id: str, facts_in: dict) -> None:
    claim_rows = []
    with session() as s:
        pol = facts_in["policy"]
        if pol and pol["text_ok"]:
            for c in claims_mod.extract_claims(pol["text"], pol["lang"]):
                row = Claim(policy_id=pol["id"], category=c.category, subject=c.subject, condition=c.condition,
                            quote=c.quote, offset=c.offset, model=claims_mod.MODEL_NAME)
                s.add(row)
                s.flush()
                claim_rows.append({"id": row.id, "category": row.category, "subject": row.subject,
                                   "condition": row.condition, "quote": row.quote})
        facts = rules.Facts(policy=pol, fields=facts_in["fields"], claims=claim_rows, requests=facts_in["requests"],
                            banner_a=facts_in["banner_a"], clicks=facts_in["clicks"], visit_ids=facts_in["visit_ids"])
        for res in rules.run_all(facts):
            s.add(Finding(scan_id=scan_id, rule=res.rule, status=res.status, claim_id=res.claim_id,
                          evidence_ids=json.dumps(res.evidence), legal_refs=json.dumps(res.legal),
                          title=res.title, detail=res.detail, fix=res.fix))
        s.commit()


def snapshot_tables(scan_id: str) -> dict[str, list[dict]]:
    """Every stored row of a scan, in a fixed order, for the evidence seal."""
    with session() as s:
        visits = s.exec(select(Visit).where(Visit.scan_id == scan_id).order_by(Visit.id)).all()
        vids = [v.id for v in visits]
        policies = s.exec(select(Policy).where(Policy.scan_id == scan_id).order_by(Policy.id)).all()
        pids = [p.id for p in policies]
        scan = s.get(Scan, scan_id)
        tables = {
            "scan": [scan] if scan else [],
            "visit": visits,
            "request": s.exec(select(RequestRow).where(RequestRow.visit_id.in_(vids)).order_by(RequestRow.id)).all() if vids else [],
            "cookie": s.exec(select(Cookie).where(Cookie.visit_id.in_(vids)).order_by(Cookie.id)).all() if vids else [],
            "form_field": s.exec(select(FormField).where(FormField.scan_id == scan_id).order_by(FormField.id)).all(),
            "policy": policies,
            "claim": s.exec(select(Claim).where(Claim.policy_id.in_(pids)).order_by(Claim.id)).all() if pids else [],
            "finding": s.exec(select(Finding).where(Finding.scan_id == scan_id).order_by(Finding.id)).all(),
        }
        out = {name: [row.model_dump() for row in rows] for name, rows in tables.items()}
        # Only the details fixed at the start of a scan are sealed; status and step change while it runs.
        out["scan"] = [{k: r[k] for k in ("id", "url", "created", "location", "scanner_version")} for r in out["scan"]]
        return out


def seal(scan_id: str) -> None:
    signed_at = time.time()
    entries = evidence.build_entries(config.SCANS_DIR / scan_id, snapshot_tables(scan_id), signed_at)
    signed = evidence.sign(entries, signed_at)
    with session() as s:
        s.add(Manifest(scan_id=scan_id, **signed))
        s.commit()


def process(scan_id: str, hard_limit: int | None = None) -> str:
    """Run one claimed scan. Returns the final status."""
    with session() as s:
        scan = s.get(Scan, scan_id)
        url = scan.url
    scan_dir = config.SCANS_DIR / scan_id
    scan_dir.mkdir(parents=True, exist_ok=True)
    try:
        if run_scanner(scan_id, url, scan_dir, hard_limit or config.SCAN_HARD_LIMIT) == "timed_out":
            set_scan(scan_id, status="timed_out", step="stopped", finished=time.time(),
                     error=f"The scan was stopped at the {hard_limit or config.SCAN_HARD_LIMIT}-second limit.")
            return "timed_out"
        obs_path = scan_dir / "observations.json"
        if not obs_path.exists():
            raise RuntimeError("the scanner stopped without writing its results")
        obs = json.loads(obs_path.read_text(encoding="utf-8"))
        if obs.get("fatal"):
            raise RuntimeError(obs["fatal"])
        if obs.get("refused") == "robots":
            set_scan(scan_id, status="refused_robots", step="stopped", finished=time.time())
            return "refused_robots"
        if obs.get("refused") == "blocked":
            set_scan(scan_id, status="blocked", step="stopped", finished=time.time(),
                     error="The guard refused to connect to this address.")
            return "blocked"
        set_scan(scan_id, step="analysing")
        analyse(scan_id, ingest(scan_id, url, obs))
        seal(scan_id)
        set_scan(scan_id, status="done", step="done", finished=time.time(), held_until=None)
        return "done"
    except Exception as e:
        set_scan(scan_id, status="failed", step="stopped", finished=time.time(), error=f"{type(e).__name__}: {e}"[:400])
        return "failed"


class Worker(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="scan-worker")
        self.stop = threading.Event()

    def run(self) -> None:
        while not self.stop.is_set():
            scan_id = claim_next()
            if scan_id:
                process(scan_id)
            else:
                self.stop.wait(1.0)
