"""Turning policy sentences into claims.

The MVP uses a built-in pattern reader (English and Nepali keywords), so it works with no key
and no internet. Gemini can be plugged into extract_claims() later. Whatever produces a claim,
it is kept only if its quote appears word for word in the cleaned policy text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app import classify
from app.text import clean

MODEL_NAME = "patterns-v1"


@dataclass
class ClaimDraft:
    category: str          # collects | tracking | shares_with | sharing | retention
    subject: str
    condition: str
    quote: str
    offset: int = -1


SENTENCE_RE = re.compile(r"[^.!?।\n]+[.!?।]?")

COLLECT_VERB = re.compile(r"collect|gather|ask (you )?for|request|obtain|receive|record|सङ्कलन|संकलन|लिन्छ|माग्छ|माग्छौं", re.I)
DATA_PATTERNS = {
    "name": re.compile(r"(?<![\w-])names?\b|नाम", re.I),
    "email": re.compile(r"e-?mail|इमेल|ईमेल|इ-मेल", re.I),
    "phone": re.compile(r"phone|mobile|telephone|contact number|फोन|मोबाइल", re.I),
    # "IP address", "internet protocol address", "web address" and "email address" (इमेल ठेगाना) are not postal addresses.
    "address": re.compile(r"(?<!email )(?<!e-mail )(?<!ip )(?<!protocol )(?<!web )(?<!mac )\b(postal |home |delivery )?address(es)?\b"
                          r"|(?<!इमेल )(?<!ईमेल )(?<!इ-मेल )ठेगाना", re.I),
    "dob": re.compile(r"date of birth|birthday|जन्म मिति", re.I),
}
TRACK_WORDS = re.compile(r"cookies?|analytics|tracking|pixels?|कुकी|विश्लेषण|एनालिटिक्स", re.I)
WE_USE = re.compile(r"\b(we|our (site|website|shop))\b.*\b(use|uses|place|places|set|sets)\b|प्रयोग गर्छौं|प्रयोग गर्दछौं|प्रयोग गरिन्छ", re.I)
AFTER_CONSENT = re.compile(r"only after|after you (give|have given|provide)|with your (consent|permission)|"
                           r"only if you (accept|agree)|once you (accept|agree)|सहमति पछि|सहमतिपछि|सहमति पश्चात|स्वीकृति पछि", re.I)
NO_SHARING = re.compile(r"\b(do not|don't|never|will not|won't)\s+(share|disclose|pass on)|साझा गर्दैनौं|साझा गर्दैन|बाँड्दैनौं", re.I)
GENERAL_SHARING = re.compile(r"\bshare\w*\b.*\bwith\b.*\b(partners|third parties|third-party|service providers|"
                             r"advertisers|advertising partners|analytics providers|payment (providers|partners))\b|तेस्रो पक्ष", re.I)
SHARING_SCOPE = [("advertis", "advertising"), ("analytics", "analytics"), ("payment", "payment")]
NEGATED_COLLECT = re.compile(r"\b(never|not|don't|do not|will not|won't)\s+(\w+\s+){0,2}(collect|ask|request|gather)|सङ्कलन गर्दैनौं|सङ्कलन गर्दैन", re.I)
EXCEPTION = re.compile(r"\b(except|other than|unless|apart from|besides)\b|बाहेक", re.I)
MAX_SENTENCE = 1000
RETENTION = re.compile(r"\b(delete|erase|retain|keep|store|remove)\w*\b.*\b(\d+|one|two|three|four|five|six|seven|ten|twelve)\s+"
                       r"(years?|months?|days?)\b|(मेटाइन्छ|मेटाउँछौं|राखिन्छ|राख्छौं).*(वर्ष|महिना|दिन)|"
                       r"(वर्ष|महिना|दिन).*(मेटाइन्छ|मेटाउँछौं|हटाइन्छ|राखिन्छ|राख्छौं)", re.I)   # Nepali puts the time first


def _name_re(name: str) -> re.Pattern:
    return re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I)


def sentences(text: str) -> list[str]:
    # Very long "sentences" are skipped: real policy sentences are short, and it keeps hostile text cheap to read.
    return [m.group(0).strip() for m in SENTENCE_RE.finditer(text) if m.group(0).strip() and len(m.group(0)) <= MAX_SENTENCE]


def _from_patterns(text: str) -> list[ClaimDraft]:
    out: list[ClaimDraft] = []
    names = [(ent["entity"], _name_re(n)) for ent in classify.entities() for n in [ent["entity"], *ent.get("names", [])]]
    for s in sentences(text):
        if COLLECT_VERB.search(s) and not NEGATED_COLLECT.search(s):
            for kind, pattern in DATA_PATTERNS.items():
                if pattern.search(s):
                    out.append(ClaimDraft("collects", kind, "", s))
        if TRACK_WORDS.search(s) and (WE_USE.search(s) or AFTER_CONSENT.search(s)):
            out.append(ClaimDraft("tracking", "tracking", "after_consent" if AFTER_CONSENT.search(s) else "disclosed", s))
        seen = set()
        for entity, pattern in names:
            if entity not in seen and pattern.search(s):
                seen.add(entity)
                out.append(ClaimDraft("shares_with", entity, "", s))
        if NO_SHARING.search(s) and not EXCEPTION.search(s):
            out.append(ClaimDraft("sharing", "third_parties", "none_shared", s))
        elif GENERAL_SHARING.search(s):
            scopes = [cat for word, cat in SHARING_SCOPE if word in s.lower()] or ["third_parties"]
            for scope in scopes:
                out.append(ClaimDraft("sharing", scope, "shared", s))
        if RETENTION.search(s):
            out.append(ClaimDraft("retention", "retention", "", s))
    return out


def quote_offset(quote: str, text: str) -> int:
    """Where the quote sits in the cleaned text, or -1 if it is not there word for word."""
    q = clean(quote)
    return clean(text).find(q) if q else -1


def extract_claims(text: str, lang: str | None = None, drafts: list[ClaimDraft] | None = None) -> list[ClaimDraft]:
    """Claims from a policy. `drafts` lets another reader (later: Gemini) supply candidates;
    every candidate must pass the exact-quote check, so an invented quote is dropped."""
    text = clean(text)
    candidates = drafts if drafts is not None else _from_patterns(text)
    kept = []
    for c in candidates:
        off = quote_offset(c.quote, text)
        if off >= 0:
            kept.append(ClaimDraft(c.category, c.subject, c.condition, clean(c.quote), off))
    return kept
