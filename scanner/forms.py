"""Finding the personal data a page's forms ask for (English and Nepali labels)."""
from __future__ import annotations

import re

# Runs inside the page. Collects every visible input with the text that describes it.
FIELDS_JS = r"""
() => {
  const out = [];
  const els = document.querySelectorAll('input, select, textarea');
  for (const el of els) {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden','submit','button','reset','image','checkbox','radio','file'].includes(type)) continue;
    let label = '';
    if (el.id) { const l = document.querySelector('label[for="' + CSS.escape(el.id) + '"]'); if (l) label = l.innerText; }
    if (!label) { const l = el.closest('label'); if (l) label = l.innerText; }
    const sel = el.id ? el.tagName.toLowerCase() + '#' + el.id
              : el.name ? el.tagName.toLowerCase() + '[name="' + el.name + '"]' : el.tagName.toLowerCase();
    out.push({type, name: el.name || '', id: el.id || '', placeholder: el.getAttribute('placeholder') || '',
              autocomplete: el.getAttribute('autocomplete') || '', aria: el.getAttribute('aria-label') || '',
              label: (label || '').trim().slice(0, 120), selector: sel});
  }
  return out;
}
"""

KIND_PATTERNS = [
    ("email", re.compile(r"e-?mail|इमेल|ईमेल|इ-मेल", re.I)),
    ("phone", re.compile(r"phone|mobile|tel\b|contact number|फोन|मोबाइल|सम्पर्क नम्बर", re.I)),
    ("dob", re.compile(r"birth|dob|जन्म", re.I)),
    ("address", re.compile(r"address|street|city|ठेगाना", re.I)),
    ("name", re.compile(r"name|नाम|naam", re.I)),
]
IGNORED_TYPES = {"password", "search"}


def classify_field(field: dict) -> str | None:
    """Returns email | phone | dob | address | name, or None if the field is not personal data we track."""
    ftype = (field.get("type") or "").lower()
    if ftype in IGNORED_TYPES:
        return None
    if ftype == "email":
        return "email"
    if ftype == "tel":
        return "phone"
    text = " ".join(str(field.get(k) or "") for k in ("label", "name", "id", "placeholder", "autocomplete", "aria"))
    for kind, pattern in KIND_PATTERNS:
        if pattern.search(text):
            return kind
    return None
