"""Privacy redaction helpers for simulator text, prompts, traces, and persistence.

Note: These deterministic regex scrubbers provide baseline defense-in-depth for
synthetic simulator workflows and are NOT a comprehensive healthcare / HIPAA
de-identification solution.
"""

import re

from app.observability.logging import redact_sensitive_text

_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"
)
_ADDRESS_RE = re.compile(
    r"\b(?:"
    r"P\.?\s*O\.?\s*Box\s+\d+|"
    r"\d{1,6}[A-Za-z]?(?:-\d{1,4})?\s+(?:[NSEW]\.?\s+)?[A-Za-z0-9.'-]+(?:\s+[A-Za-z0-9.'-]+){0,3}\s+"
    r"(?:Street|St|Avenue|Ave|Road|Rd|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way|"
    r"Place|Pl|Terrace|Square|Sq|Crescent|Parkway|Pkwy|Circle|Cir)\.?"
    r"(?:,?\s*(?:Apt|Flat|Unit|Suite|Ste|#)\s*[A-Za-z0-9-]+)?"
    r")\b",
    re.I,
)
_POSTAL_RE = re.compile(r"\b(?:[A-Z]{1,2}\d[A-Z\d]?\s*\d[A-Z]{2}|[A-Z]\d[A-Z]\s*\d[A-Z]\d)\b")
# Case-sensitive proper-name patterns after explicit identity cues so lowercase
# operational words like "I am available" or "I am unsure" are preserved cleanly.
_CONTEXT_NAME_RE = re.compile(
    r"(\b(?:[Mm]y\s+name\s+is|[Tt]his\s+is|[Cc]all\s+me|[Cc]lient|[Pp]atient|"
    r"[Cc]aregiver|I\s+am)\s+)([A-Z][a-z]{1,24}(?:\s+[A-Z][a-z]{1,24}){0,2})\b"
)
_TITLE_NAME_RE = re.compile(
    r"\b(?:Dr|Mr|Mrs|Ms|Mx)\.?\s+[A-Z][a-z]{1,24}(?:\s+[A-Z][a-z]{1,24})?\b"
)
_HEALTH_DETAIL_RE = re.compile(
    r"\b(?:diabetes|diabetic|insulin|metformin|lisinopril|atorvastatin|ibuprofen|"
    r"oxycodone|hydrocodone|morphine|gabapentin|prednisone|warfarin|antibiotics?|"
    r"inhaler|prescriptions?|medications?|meds|diagnosis|diagnosed|surgery|chemo|"
    r"chemotherapy|dialysis|hypertension|asthma|asthmatic|cancer|oncology|"
    r"depression|anxiety|ptsd|bipolar|schizophrenia|epilepsy|seizures?|"
    r"alzheimer'?s?|dementia|parkinson'?s?|stroke|heart\s+(?:attack|failure|condition)|"
    r"cardiac|copd|pneumonia|arthritis|osteoporosis|biopsy|mri|x-?ray|flu|covid|"
    r"migraines?|hospitalized|hospitalization|physical\s+therapy|rehab|blood\s+pressure|"
    r"painkillers|infections?|pregnant|pregnancy|allerg(?:y|ies)|allergic|catheter|hospice|"
    r"psychiatr(?:y|ic))\b",
    re.I,
)


def sanitize_simulator_text(raw_text: str) -> tuple[str, list[str]]:
    """Redact credentials, phones, emails, SSNs, addresses, names, & health details.

    Returns `(scrubbed_text, redacted_categories)` in deterministic sorted order.
    """
    scrubbed = redact_sensitive_text(raw_text).strip()
    categories: set[str] = set()

    if _SSN_RE.search(scrubbed):
        categories.add("ssn")
        scrubbed = _SSN_RE.sub("[REDACTED_SSN]", scrubbed)

    if _EMAIL_RE.search(scrubbed):
        categories.add("email")
        scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)

    if _PHONE_RE.search(scrubbed):
        categories.add("phone")
        scrubbed = _PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)

    if _ADDRESS_RE.search(scrubbed) or _POSTAL_RE.search(scrubbed):
        categories.add("address")
        scrubbed = _ADDRESS_RE.sub("[REDACTED_ADDRESS]", scrubbed)
        scrubbed = _POSTAL_RE.sub("[REDACTED_ADDRESS]", scrubbed)

    if _TITLE_NAME_RE.search(scrubbed):
        categories.add("name")
        scrubbed = _TITLE_NAME_RE.sub("[REDACTED_NAME]", scrubbed)

    if _CONTEXT_NAME_RE.search(scrubbed):
        categories.add("name")
        scrubbed = _CONTEXT_NAME_RE.sub(r"\1[REDACTED_NAME]", scrubbed)

    if _HEALTH_DETAIL_RE.search(scrubbed):
        categories.add("health_detail")
        scrubbed = _HEALTH_DETAIL_RE.sub("[REDACTED_HEALTH_DETAIL]", scrubbed)

    return scrubbed, sorted(categories)


def sanitize_simulator_text_list(
    items: list[str],
    *,
    max_length: int = 200,
) -> tuple[list[str], list[str]]:
    """Scrub a list of free-text strings and return `(scrubbed_items, categories)`."""
    scrubbed_items: list[str] = []
    categories: set[str] = set()
    for item in items:
        scrubbed, item_cats = sanitize_simulator_text(item)
        if scrubbed:
            scrubbed_items.append(scrubbed[:max_length])
        categories.update(item_cats)
    return scrubbed_items, sorted(categories)
