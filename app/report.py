"""Builds the plain-language report and the verify page from stored rows."""
from __future__ import annotations

import json
from datetime import datetime
from functools import lru_cache

import yaml
from sqlmodel import select

from app import config, evidence, rules
from app.db import Claim, FormField, Manifest, Policy, RequestRow, Scan, Visit, session
from app.text import LANG_LABELS

STATUS_STYLE = {
    rules.CONSISTENT: ("ok", "Consistent"), rules.MISMATCH: ("bad", "Potential mismatch"),
    rules.UNDISCLOSED: ("warn", "Undisclosed"), rules.NOT_OBSERVABLE: ("grey", "Not observable"),
    rules.UNCLEAR: ("info", "Unclear"), rules.NOT_FOUND: ("none", "Not found"),
}
GROUPS = [
    ("Needs a closer look", "The browser saw something the policy does not explain, or something it needs is missing.",
     {rules.MISMATCH, rules.UNDISCLOSED, rules.NOT_FOUND}),
    ("Could not tell", "The tool tried, but could not be sure, or found nothing to compare. These are not results either way.",
     {rules.UNCLEAR}),
    ("Agrees with the policy", "What the policy says and what the browser saw match.", {rules.CONSISTENT}),
    ("What a browser cannot see", "Promises about what happens on the site's own servers cannot be checked from outside.",
     {rules.NOT_OBSERVABLE}),
]
VISIT_LABELS = {"none": "Visit A, no click", "accept": "Visit B, after Accept", "reject": "Visit C, after Reject"}
RULE_ORDER = {"R1": 1, "R2": 2, "R3": 3, "R5": 5, "NO": 9}


@lru_cache(maxsize=1)
def legal_kb() -> dict:
    return yaml.safe_load((config.ROOT / "data" / "legal_kb.yaml").read_text(encoding="utf-8"))


def fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d %b %Y, %H:%M")


def legal_notes(keys: list[str]) -> list[dict]:
    kb = legal_kb()
    out = []
    for k in keys:
        n = kb["notes"].get(k)
        if not n:
            continue
        note = (f"Section {n['section']}." if n.get("verified") and n.get("section")
                else "Section number not yet checked against the Nepali gazette text.")
        out.append({"act": kb["act"], "topic": n["topic"], "note": note})
    return out


def headline(findings: list) -> str:
    by_rule = {f.rule: f for f in findings}
    r3 = by_rule.get("R3")
    if r3 and r3.status == rules.MISMATCH:
        return r3.title
    problems = [f for f in findings if group_status(f) in (rules.MISMATCH, rules.UNDISCLOSED, rules.NOT_FOUND)]
    if problems:
        extra = len(problems) - 1
        if not extra:
            return problems[0].title
        return f"{problems[0].title} {extra} more {'thing needs' if extra == 1 else 'things need'} a closer look."
    if any(group_status(f) == rules.UNCLEAR for f in findings):
        return "No disagreement was found, but the tool could not check everything. See \"Could not tell\"."
    return "What this site's policy says matches what the browser saw."


def group_status(f) -> str:
    """R2 finding no forms means there was nothing to compare: shown under "Could not tell", not as a problem."""
    return rules.UNCLEAR if (f.rule == "R2" and f.status == rules.NOT_FOUND) else f.status


def build_report(scan: Scan) -> dict:
    from app.db import Finding
    with session() as s:
        findings = s.exec(select(Finding).where(Finding.scan_id == scan.id)).all()
        findings.sort(key=lambda f: (RULE_ORDER.get(f.rule, 8), f.id))
        visits = {v.id: v for v in s.exec(select(Visit).where(Visit.scan_id == scan.id)).all()}
        policy = s.exec(select(Policy).where(Policy.scan_id == scan.id)).first()
        claims = {c.id: c for c in s.exec(select(Claim).where(Claim.policy_id == policy.id)).all()} if policy else {}
        fields = {f.id: f for f in s.exec(select(FormField).where(FormField.scan_id == scan.id)).all()}
        req_ids = [int(e.split(":")[1]) for f in findings for e in json.loads(f.evidence_ids) if e.startswith("request:")]
        reqs = {r.id: r for r in s.exec(select(RequestRow).where(RequestRow.id.in_(req_ids))).all()} if req_ids else {}
    visit_by_mode = {v.mode: v for v in visits.values()}

    def finding_view(f) -> dict:
        ev = json.loads(f.evidence_ids)
        cls, label = STATUS_STYLE[f.status]
        claim = claims.get(f.claim_id) if f.claim_id else None
        req_rows = [reqs[int(e.split(":")[1])] for e in ev if e.startswith("request:") and int(e.split(":")[1]) in reqs]
        mode_of = {v.id: v.mode for v in visits.values()}
        shots = []
        for e in ev:
            if e.startswith("visit:") and e != "visit:None":
                v = visits.get(int(e.split(":")[1]))
                if v and v.screenshot_path:
                    cap = f"{VISIT_LABELS[v.mode]}: page as first loaded"
                    if v.mode != "none" and v.click_confirmed is False:
                        cap = f"{VISIT_LABELS[v.mode].split(',')[0]}: the '{v.button_text}' button was clicked but nothing changed"
                    shots.append({"url": f"/evidence/{scan.id}/{v.screenshot_path}", "caption": cap, "sha": v.sha256})
        if req_rows and not shots and "none" in visit_by_mode and visit_by_mode["none"].screenshot_path:
            v = visit_by_mode["none"]
            shots.append({"url": f"/evidence/{scan.id}/{v.screenshot_path}", "caption": "Visit A, no click: page as first loaded",
                          "sha": v.sha256})
        return {
            "rule": f.rule if f.rule != "NO" else "Note", "rule_title": rules.RULE_TITLES.get(f.rule, ""),
            "status_label": label, "status_class": cls, "title": f.title, "detail": f.detail, "fix": f.fix,
            "quote": claim.quote if claim else None, "policy_url": policy.url if (claim and policy) else None,
            "requests": [{"url": r.req_url, "t_text": f"{r.t_ms / 1000:.2f} s", "before_choice": r.before_choice,
                          "visit_label": VISIT_LABELS.get(mode_of.get(r.visit_id), ""), "entity": r.entity} for r in req_rows],
            "fields": [{"kind": rules.FIELD_WORDS.get(fields[int(e.split(':')[1])].kind, ""), "label": fields[int(e.split(':')[1])].label_text,
                        "page_url": fields[int(e.split(':')[1])].page_url}
                       for e in ev if e.startswith("form_field:") and int(e.split(":")[1]) in fields],
            "screenshots": shots, "legal": legal_notes(json.loads(f.legal_refs)),
        }

    groups = []
    for title, intro, statuses in GROUPS:
        items = [finding_view(f) for f in findings if group_status(f) in statuses]
        if items:
            groups.append({"title": title, "intro": intro, "findings": items})
    count = lambda st: sum(group_status(f) in st for f in findings)
    return {
        "url": scan.url, "scan_id": scan.id, "created_text": fmt_time(scan.created), "location": scan.location,
        "headline": headline(findings), "verify_url": f"/verify/{scan.id}",
        "counts": {"problems": count({rules.MISMATCH, rules.UNDISCLOSED, rules.NOT_FOUND}), "unclear": count({rules.UNCLEAR}),
                   "ok": count({rules.CONSISTENT}), "not_observable": count({rules.NOT_OBSERVABLE})},
        "policy": {"url": policy.url, "lang_label": LANG_LABELS.get(policy.lang, policy.lang), "is_preeti": policy.is_preeti,
                   "found_via": policy.found_via} if policy else None,
        "groups": groups,
    }


def build_verify(scan: Scan) -> dict:
    from app.worker import snapshot_tables
    with session() as s:
        m = s.exec(select(Manifest).where(Manifest.scan_id == scan.id)).first()
    if not m:
        return {"ok": False, "signature_ok": False, "rows": [], "url": scan.url, "scan_id": scan.id, "root_hash": "(not sealed)",
                "signed_at_text": "never", "report_url": f"/report/{scan.id}"}
    current = evidence.build_entries(config.SCANS_DIR / scan.id, snapshot_tables(scan.id), m.signed_at)
    try:
        signed_entries = json.loads(m.entries)
    except ValueError:
        signed_entries = {}
    result = evidence.verify(signed_entries, m.root_hash, m.signature, current)
    return {**result, "url": scan.url, "scan_id": scan.id, "root_hash": m.root_hash,
            "signed_at_text": fmt_time(m.signed_at), "report_url": f"/report/{scan.id}"}
