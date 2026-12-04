"""Finding the privacy policy: links by their text or address, then common addresses as a fallback."""
from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

PRIVACY_LINK_RE = re.compile(r"privacy|गोपनीयता|data[\s_-]?protection|privacy[\s_-]?notice", re.I)
GUESS_PATHS = ["/privacy", "/privacy-policy", "/privacy.html", "/privacy-policy.html", "/policy/privacy"]


def same_site(url: str, base: str) -> bool:
    return (urlsplit(url).hostname or "").lower() == (urlsplit(base).hostname or "").lower()


def find_policy_links(anchors: list[dict], base_url: str) -> list[str]:
    """anchors: [{text, href, in_footer}]. Returns candidate policy URLs, best first."""
    scored = []
    for a in anchors:
        href = (a.get("href") or "").strip()
        text = (a.get("text") or "").strip()
        if not href or href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        url = urljoin(base_url, href).split("#", 1)[0]
        if urlsplit(url).scheme not in ("http", "https"):
            continue
        score = 0
        if PRIVACY_LINK_RE.search(text):
            score += 3
        if PRIVACY_LINK_RE.search(href):
            score += 2
        if score and a.get("in_footer"):
            score += 1
        if score:
            scored.append((score, url))
    seen, ordered = set(), []
    for _, url in sorted(scored, key=lambda s: -s[0]):
        if url not in seen:
            seen.add(url)
            ordered.append(url)
    return ordered


def guess_urls(base_url: str) -> list[str]:
    root = f"{urlsplit(base_url).scheme}://{urlsplit(base_url).netloc}"
    return [root + p for p in GUESS_PATHS]
