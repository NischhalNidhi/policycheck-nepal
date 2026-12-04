"""Policy text: extraction from HTML, Unicode clean-up, language check, Preeti flag."""
from __future__ import annotations

import html as html_lib
import re
import unicodedata

# Zero-width characters that hide inside Nepali text and break exact matching.
_ZERO_WIDTH = dict.fromkeys(map(ord, "​‌‍⁠﻿"), None)

# Common words of Nepali typed in the old Preeti font, as they appear when read as Latin letters.
# e.g. "g]kfn" = नेपाल, "sf]" = को, "x'G5" = हुन्छ, "ul/G5" = गरिन्छ.
PREETI_TOKENS = ["sf]", "g]kfn", "x'G5", "ul/G5", "/x]sf]", "u/]sf]", "eg]", "lbg]", "ug{", "k|of]u", "dfkm{t", "cfjZos"]
# Only words of 3+ letters: short ones like "of" occur inside Preeti text too (e.g. "k|of]u" = प्रयोग).
ENGLISH_STOPWORDS = {"the", "and", "you", "your", "our", "for", "with", "that", "this", "are", "will", "from", "may"}


def clean(text: str) -> str:
    text = unicodedata.normalize("NFC", text or "").translate(_ZERO_WIDTH)
    text = re.sub(r"[ \t\r\f\v ]+", " ", text)
    text = re.sub(r" *\n[ \n]*", "\n", text)
    return text.strip()


def _strip_tags(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|template)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h[1-6]|tr|section|article|footer|header)>", "\n", html)
    return html_lib.unescape(re.sub(r"<[^>]+>", " ", html))


def extract_text(html: str) -> str:
    """Readable text from a policy page. trafilatura first; plain tag stripping if it drops too much."""
    html = (html or "")[:1_000_000]
    fallback = clean(_strip_tags(html))
    try:
        import trafilatura
        main = trafilatura.extract(html, favor_recall=True, include_comments=False, include_tables=True) or ""
    except Exception:
        main = ""
    main = clean(main)
    return main if len(main) >= 0.5 * len(fallback) else fallback


def devanagari_ratio(text: str) -> float:
    letters = [c for c in text if c.isalpha() or "ऀ" <= c <= "ॿ"]
    if not letters:
        return 0.0
    return sum("ऀ" <= c <= "ॿ" for c in letters) / len(letters)


def looks_preeti(text: str) -> bool:
    if devanagari_ratio(text) > 0.3:
        return False
    words = re.findall(r"[A-Za-z]+", text.lower())
    if len(words) < 5:
        return False
    stop_share = sum(w in ENGLISH_STOPWORDS for w in words) / len(words)
    hits = sum(text.count(tok) for tok in PREETI_TOKENS)
    return hits >= 3 and stop_share < 0.05


def detect_language(text: str) -> tuple[str, bool]:
    """Returns (label, is_preeti). Label: en | ne | mixed | preeti."""
    if looks_preeti(text):
        return "preeti", True
    ratio = devanagari_ratio(text)
    if ratio >= 0.6:
        return "ne", False
    if ratio <= 0.15:
        return "en", False
    return "mixed", False


LANG_LABELS = {"en": "English", "ne": "Nepali", "mixed": "English and Nepali mixed",
               "preeti": "Nepali in the old Preeti font (not converted in this version)"}
