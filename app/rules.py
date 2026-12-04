"""Rules R1, R2, R3, R5 as plain functions. Each returns a status plus the IDs of the evidence it used.

Statuses: CONSISTENT, POTENTIAL MISMATCH, UNDISCLOSED, NOT OBSERVABLE, UNCLEAR, NOT FOUND.
The rules compare the site with its own policy. They never decide whether a law was broken.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from app import classify

CONSISTENT = "CONSISTENT"
MISMATCH = "POTENTIAL MISMATCH"
UNDISCLOSED = "UNDISCLOSED"
NOT_OBSERVABLE = "NOT OBSERVABLE"
UNCLEAR = "UNCLEAR"
NOT_FOUND = "NOT FOUND"

RULE_TITLES = {"R1": "Policy can be found", "R2": "Data matches the policy", "R3": "Consent comes first",
               "R5": "Sharing is disclosed", "NO": "A browser cannot check this"}
FIELD_WORDS = {"name": "name", "email": "email address", "phone": "phone number", "address": "postal address", "dob": "date of birth"}


@dataclass
class Facts:
    """Everything the rules need, with database IDs so findings can point back at their proof."""
    policy: dict | None = None                         # {id, url, found_via, text_ok}
    fields: list[dict] = field(default_factory=list)   # {id, kind, label, page_url, page_links_policy}
    claims: list[dict] = field(default_factory=list)   # {id, category, subject, condition, quote}
    requests: list[dict] = field(default_factory=list)  # {id, visit, url, category, entity, before_choice, t_ms}
    banner_a: str = "none"                             # found | none | unclear  (Visit A, no click)
    clicks: dict = field(default_factory=dict)         # {"accept": True/False/None, "reject": ...}
    visit_ids: dict = field(default_factory=dict)      # {"none": id, "accept": id, "reject": id}


@dataclass
class Result:
    rule: str
    status: str
    title: str
    detail: str
    evidence: list[str] = field(default_factory=list)
    claim_id: int | None = None
    fix: str | None = None
    legal: list[str] = field(default_factory=list)


def _claims(facts: Facts, category: str, **match) -> list[dict]:
    return [c for c in facts.claims if c["category"] == category and all(c.get(k) == v for k, v in match.items())]


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def r1_policy_found(facts: Facts) -> Result:
    p = facts.policy
    if not p:
        return Result("R1", NOT_FOUND, "No privacy policy could be found.",
                      "The tool looked for a policy link on the home page and tried common addresses such as /privacy.",
                      [f"visit:{facts.visit_ids.get('none')}"] if facts.visit_ids.get("none") else [],
                      fix="Publish a privacy policy and link to it from the footer of every page.", legal=["notice"])
    if not p.get("text_ok"):
        return Result("R1", UNCLEAR, "A policy was found, but its text could not be read.",
                      f"Found at {p['url']}. It may be a PDF file, an image, a script-only page or Nepali in the old Preeti font, "
                      "which this version does not convert.", [f"policy:{p['id']}"])
    unlinked = [f for f in facts.fields if not f.get("page_links_policy")]
    if unlinked:
        pages = sorted({f["page_url"] for f in unlinked})
        return Result("R1", MISMATCH, "A page that collects personal data does not link to the privacy policy.",
                      f"The policy exists at {p['url']}, but {_plural(len(pages), 'page')} with a form "
                      f"({', '.join(pages[:3])}) has no link to it.",
                      [f"policy:{p['id']}"] + [f"form_field:{f['id']}" for f in unlinked],
                      fix="Add a link to the privacy policy next to every form that asks for personal data.", legal=["notice"])
    how = "linked from the site" if p.get("found_via") == "link" else "found at a common address"
    return Result("R1", CONSISTENT, "The privacy policy can be found.", f"Found at {p['url']}, {how}.", [f"policy:{p['id']}"])


def r2_data_matches(facts: Facts) -> Result:
    if not facts.fields:
        return Result("R2", NOT_FOUND, "No form asking for personal data was found on the pages checked.",
                      "The tool checked the home page and up to five linked pages.")
    kinds = sorted({f["kind"] for f in facts.fields})
    field_ev = [f"form_field:{f['id']}" for f in facts.fields]
    if facts.policy and not facts.policy.get("text_ok"):
        return Result("R2", UNCLEAR, "Forms ask for personal data, but the policy text could not be read to compare.",
                      "The forms ask for: " + ", ".join(FIELD_WORDS[k] for k in kinds) + ".", field_ev)
    if not facts.policy:
        return Result("R2", UNDISCLOSED, "Forms ask for personal data, and there is no policy to explain it.",
                      "The forms ask for: " + ", ".join(FIELD_WORDS[k] for k in kinds) + ".", field_ev,
                      fix="Publish a privacy policy that lists each kind of personal data the forms collect.",
                      legal=["personal_data"])
    mentioned = {c["subject"] for c in _claims(facts, "collects")}
    missing = [k for k in kinds if k not in mentioned]
    if missing:
        ev = [f"form_field:{f['id']}" for f in facts.fields if f["kind"] in missing]
        return Result("R2", UNDISCLOSED,
                      f"A form asks for {' and '.join(FIELD_WORDS[k] for k in missing)}, which the policy never mentions.",
                      "The policy mentions: " + (", ".join(FIELD_WORDS[k] for k in sorted(mentioned) if k in FIELD_WORDS) or "none of these") + ".",
                      ev + [f"policy:{facts.policy['id']}"],
                      fix=f"Add {' and '.join(FIELD_WORDS[k] for k in missing)} to the list of data the policy says is collected, "
                          "or remove the field if it is not needed.", legal=["personal_data"])
    claim = _claims(facts, "collects")[0]
    return Result("R2", CONSISTENT, "Every kind of personal data the forms ask for is mentioned in the policy.",
                  "The forms ask for: " + ", ".join(FIELD_WORDS[k] for k in kinds) + ".", field_ev, claim_id=claim["id"])


def r3_consent_first(facts: Facts) -> Result:
    early = [r for r in facts.requests if r["visit"] == "none" and classify.is_tracker(r["category"]) and r["before_choice"]]
    if not early:
        return Result("R3", CONSISTENT, "No tracking service loaded before a choice was made.",
                      "In the visit with no click, no analytics, advertising or social tracker was contacted.",
                      [f"visit:{facts.visit_ids.get('none')}"] if facts.visit_ids.get("none") else [])
    names = sorted({r["entity"] for r in early})
    ev = [f"request:{r['id']}" for r in early[:50]] + ([f"visit:{facts.visit_ids['none']}"] if facts.visit_ids.get("none") else [])
    first_ms = min(r["t_ms"] for r in early)
    seen = f"{', '.join(names)} loaded {first_ms / 1000:.1f} s after the page opened, before any click on a banner."
    if facts.policy and not facts.policy.get("text_ok"):
        return Result("R3", UNCLEAR, "Tracking services load before a choice, and the policy text could not be read to compare.",
                      seen, ev)
    promise = _claims(facts, "tracking", condition="after_consent")
    if promise:
        return Result("R3", MISMATCH,
                      f"This site loads {_plural(len(names), 'tracking service')} before you choose anything, "
                      "although its policy says it waits for your consent.", seen, ev, claim_id=promise[0]["id"],
                      fix="Load analytics and advertising scripts only after the visitor clicks Accept.", legal=["consent"])
    if facts.banner_a == "none":
        return Result("R3", NOT_FOUND, "Tracking services load, and the site offers no way to accept or refuse them.",
                      seen + " No consent banner or consent wording was found.", ev,
                      fix="Add a consent banner with equal Accept and Reject buttons, and wait for the choice before loading trackers.",
                      legal=["consent"])
    if facts.banner_a == "unclear" or facts.clicks.get("accept") is not True or facts.clicks.get("reject") is not True:
        return Result("R3", UNCLEAR, "Tracking services load early, and the tool could not confirm the consent banner works.",
                      seen + " The banner was found but a click on it did not visibly change the page, or no banner could be recognised.",
                      ev + [f"visit:{facts.visit_ids[m]}" for m in ("accept", "reject") if facts.visit_ids.get(m)])
    disclosed = _claims(facts, "tracking", condition="disclosed")
    if disclosed:
        return Result("R3", CONSISTENT, "Tracking starts before a choice, and the policy says the site uses it.",
                      seen, ev, claim_id=disclosed[0]["id"])
    return Result("R3", UNDISCLOSED, "Tracking services load before any choice, and the policy never mentions tracking.",
                  seen, ev, fix="Say in the policy which tracking services the site uses, and load them only after consent.",
                  legal=["consent"])


def _covered(entity: str, category: str, facts: Facts) -> dict | None:
    for c in _claims(facts, "shares_with"):
        if c["subject"] == entity:
            return c
    for c in _claims(facts, "sharing", condition="shared"):
        # "we share with third parties" covers only companies not on any list; named kinds cover their kind
        if c["subject"] == category or (c["subject"] == "third_parties" and category == "third_party"):
            return c
    return None


def r5_sharing_disclosed(facts: Facts) -> Result:
    recipients: dict[str, list[dict]] = {}
    for r in facts.requests:
        if classify.is_recipient(r["category"]):
            recipients.setdefault(r["entity"] or r.get("etld1", "unknown"), []).append(r)
    if not recipients:
        return Result("R5", CONSISTENT, "No other company was contacted during the three visits.",
                      "Only the site itself and plain infrastructure (such as font or file hosting) were seen.")
    if facts.policy and not facts.policy.get("text_ok"):
        return Result("R5", UNCLEAR, "The pages contact other companies, and the policy text could not be read to compare.",
                      "Contacted: " + ", ".join(sorted(recipients)) + ".", [f"request:{rs[0]['id']}" for rs in recipients.values()])
    no_share = _claims(facts, "sharing", condition="none_shared")
    all_ev = [f"request:{rs[0]['id']}" for rs in recipients.values()]
    if no_share:
        return Result("R5", MISMATCH, "The policy says data is not shared, but the pages send requests to other companies.",
                      "Contacted: " + ", ".join(sorted(recipients)) + ".", all_ev, claim_id=no_share[0]["id"],
                      fix="Either stop loading these services, or say in the policy that data goes to them and why.",
                      legal=["disclosure"])
    if not facts.policy:
        return Result("R5", UNDISCLOSED, "The pages send data to other companies, and there is no policy that names them.",
                      "Contacted: " + ", ".join(sorted(recipients)) + ".", all_ev,
                      fix="Publish a privacy policy that names every company that receives visitor data.", legal=["disclosure"])
    missing = {e: rs for e, rs in recipients.items() if not _covered(e, rs[0]["category"], facts)}
    if missing:
        return Result("R5", UNDISCLOSED,
                      f"The pages contact {', '.join(sorted(missing))}, which the policy never names.",
                      "Contacted and not named: " + ", ".join(sorted(missing)) + ".",
                      [f"request:{rs[0]['id']}" for rs in missing.values()],
                      fix=f"Name {', '.join(sorted(missing))} in the policy and say what data it receives.", legal=["disclosure"])
    first = _covered(next(iter(recipients)), next(iter(recipients.values()))[0]["category"], facts)
    return Result("R5", CONSISTENT, "Every company contacted is named in the policy.",
                  "Contacted: " + ", ".join(sorted(recipients)) + ".", all_ev, claim_id=first["id"] if first else None)


def not_observable(facts: Facts) -> list[Result]:
    return [Result("NO", NOT_OBSERVABLE, "The policy makes a promise a browser cannot check.",
                   "For example, how long data is kept happens on the site's servers.", [f"claim:{c['id']}"], claim_id=c["id"])
            for c in _claims(facts, "retention")]


def run_all(facts: Facts) -> list[Result]:
    return [r1_policy_found(facts), r2_data_matches(facts), r3_consent_first(facts), r5_sharing_disclosed(facts),
            *not_observable(facts)]
