"""Who owns each domain a page contacts: first party, infrastructure, a known tracker, a Nepal service, or unknown."""
from __future__ import annotations

from functools import lru_cache
from urllib.parse import urlsplit

import tldextract
import yaml

from app.config import ROOT

TRACKER_CATEGORIES = {"analytics", "advertising", "social"}
# Offline: use the public-suffix list bundled with tldextract, never download it.
_extract = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)


@lru_cache(maxsize=1)
def entities() -> list[dict]:
    trackers = yaml.safe_load((ROOT / "data" / "trackers_starter.yaml").read_text(encoding="utf-8"))
    nepal = yaml.safe_load((ROOT / "data" / "nepal_entities.yaml").read_text(encoding="utf-8"))
    out = [{**t, "nepal": False} for t in trackers["trackers"]]
    out += [{**e, "nepal": True} for e in nepal["entities"]]
    return out


@lru_cache(maxsize=1)
def infrastructure() -> list[str]:
    data = yaml.safe_load((ROOT / "data" / "trackers_starter.yaml").read_text(encoding="utf-8"))
    return data["infrastructure"]


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def etld1(host: str) -> str:
    """The owner's web address: www.google-analytics.com -> google-analytics.com."""
    host = host.lower().rstrip(".")
    ext = _extract(host)
    registered = getattr(ext, "top_domain_under_public_suffix", None) or ext.registered_domain
    if registered:
        return registered
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def classify(url: str, site_etld1: str) -> dict:
    host = host_of(url)
    owner = etld1(host) if host else ""
    if not host or owner == site_etld1:
        return {"etld1": owner, "category": "first_party", "entity": "", "nepal": False}
    for ent in entities():
        if any(_matches(host, d) for d in ent["domains"]):
            return {"etld1": owner, "category": ent["category"], "entity": ent["entity"], "nepal": ent["nepal"]}
    if any(_matches(host, d) for d in infrastructure()):
        return {"etld1": owner, "category": "infrastructure", "entity": owner, "nepal": False}
    return {"etld1": owner, "category": "third_party", "entity": owner, "nepal": False}


def is_tracker(category: str) -> bool:
    return category in TRACKER_CATEGORIES


def is_recipient(category: str) -> bool:
    """Data goes to another company (not the site itself, not plain infrastructure)."""
    return category not in ("first_party", "infrastructure", "")


def entity_names(entity: str) -> list[str]:
    for ent in entities():
        if ent["entity"] == entity:
            return [ent["entity"], *ent.get("names", [])]
    return [entity]
