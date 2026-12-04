"""T15: every rule, with inputs for every status it can return."""
from app import rules as R

POLICY = {"id": 1, "url": "http://x.test/privacy", "found_via": "link", "text_ok": True}
EMAIL = {"id": 1, "kind": "email", "label": "Email", "page_url": "http://x.test/", "page_links_policy": True}
PHONE = {"id": 2, "kind": "phone", "label": "Phone", "page_url": "http://x.test/", "page_links_policy": True}
GA_EARLY = {"id": 1, "visit": "none", "url": "http://www.google-analytics.com/a.js", "category": "analytics",
            "entity": "Google Analytics", "etld1": "google-analytics.com", "before_choice": True, "t_ms": 410}
KHALTI = {"id": 2, "visit": "none", "url": "http://checkout.khalti.com/k.js", "category": "payment",
          "entity": "Khalti", "etld1": "khalti.com", "before_choice": True, "t_ms": 300}
C_EMAIL = {"id": 1, "category": "collects", "subject": "email", "condition": "", "quote": "q"}
C_AFTER = {"id": 2, "category": "tracking", "subject": "tracking", "condition": "after_consent", "quote": "q"}
C_DISCLOSED = {"id": 3, "category": "tracking", "subject": "tracking", "condition": "disclosed", "quote": "q"}
C_GA = {"id": 4, "category": "shares_with", "subject": "Google Analytics", "condition": "", "quote": "q"}
C_NOSHARE = {"id": 5, "category": "sharing", "subject": "third_parties", "condition": "none_shared", "quote": "q"}
C_KEEP = {"id": 6, "category": "retention", "subject": "retention", "condition": "", "quote": "q"}
C_PAYMENT = {"id": 7, "category": "sharing", "subject": "payment", "condition": "shared", "quote": "q"}
WORKING = {"accept": True, "reject": True}


def F(**kw):
    base = dict(policy=POLICY, fields=[EMAIL], claims=[C_EMAIL], requests=[], banner_a="found", clicks=WORKING,
                visit_ids={"none": 1, "accept": 2, "reject": 3})
    base.update(kw)
    return R.Facts(**base)


def test_r1_statuses():
    assert R.r1_policy_found(F()).status == R.CONSISTENT
    assert R.r1_policy_found(F(policy=None)).status == R.NOT_FOUND
    assert R.r1_policy_found(F(policy={**POLICY, "text_ok": False})).status == R.UNCLEAR
    assert R.r1_policy_found(F(fields=[{**EMAIL, "page_links_policy": False}])).status == R.MISMATCH


def test_r2_statuses():
    assert R.r2_data_matches(F()).status == R.CONSISTENT
    assert R.r2_data_matches(F(fields=[])).status == R.NOT_FOUND
    r = R.r2_data_matches(F(fields=[EMAIL, PHONE]))
    assert r.status == R.UNDISCLOSED and "phone number" in r.title and "form_field:2" in r.evidence
    assert R.r2_data_matches(F(policy=None, claims=[])).status == R.UNDISCLOSED


def test_r3_statuses():
    assert R.r3_consent_first(F()).status == R.CONSISTENT
    r = R.r3_consent_first(F(requests=[GA_EARLY], claims=[C_AFTER]))
    assert r.status == R.MISMATCH and r.claim_id == 2 and "request:1" in r.evidence
    assert R.r3_consent_first(F(requests=[GA_EARLY], claims=[], banner_a="none")).status == R.NOT_FOUND
    assert R.r3_consent_first(F(requests=[GA_EARLY], claims=[], clicks={"accept": False, "reject": False})).status == R.UNCLEAR
    assert R.r3_consent_first(F(requests=[GA_EARLY], claims=[], banner_a="unclear")).status == R.UNCLEAR
    assert R.r3_consent_first(F(requests=[GA_EARLY], claims=[])).status == R.UNDISCLOSED
    assert R.r3_consent_first(F(requests=[GA_EARLY], claims=[C_DISCLOSED])).status == R.CONSISTENT
    # a payment service is not a tracker
    assert R.r3_consent_first(F(requests=[KHALTI], claims=[])).status == R.CONSISTENT
    # a tracker after a confirmed choice does not count as early
    assert R.r3_consent_first(F(requests=[{**GA_EARLY, "before_choice": False}], claims=[C_AFTER])).status == R.CONSISTENT


def test_r5_statuses():
    assert R.r5_sharing_disclosed(F()).status == R.CONSISTENT
    assert R.r5_sharing_disclosed(F(requests=[GA_EARLY], claims=[C_GA])).status == R.CONSISTENT
    assert R.r5_sharing_disclosed(F(requests=[GA_EARLY], claims=[C_NOSHARE])).status == R.MISMATCH
    r = R.r5_sharing_disclosed(F(requests=[GA_EARLY, KHALTI], claims=[C_GA]))
    assert r.status == R.UNDISCLOSED and "Khalti" in r.title
    assert R.r5_sharing_disclosed(F(requests=[KHALTI], claims=[C_PAYMENT])).status == R.CONSISTENT
    assert R.r5_sharing_disclosed(F(requests=[GA_EARLY], policy=None, claims=[])).status == R.UNDISCLOSED


def test_not_observable_from_retention_claim():
    out = R.not_observable(F(claims=[C_KEEP]))
    assert len(out) == 1 and out[0].status == R.NOT_OBSERVABLE and out[0].claim_id == 6


def test_review_fix_unreadable_policy_is_unclear_never_undisclosed():
    unreadable = {**POLICY, "text_ok": False}
    assert R.r1_policy_found(F(policy=unreadable)).status == R.UNCLEAR
    assert R.r2_data_matches(F(policy=unreadable, claims=[])).status == R.UNCLEAR
    assert R.r3_consent_first(F(policy=unreadable, claims=[], requests=[GA_EARLY])).status == R.UNCLEAR
    assert R.r5_sharing_disclosed(F(policy=unreadable, claims=[], requests=[GA_EARLY])).status == R.UNCLEAR
