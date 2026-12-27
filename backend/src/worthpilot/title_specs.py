"""Spec extraction from affiliate listing titles (Pinduoduo, Taobao Union).

Affiliate APIs expose only free-text titles, so RAM and storage are read only
from explicit labels (GB followed by the Chinese memory label, or GB/TB followed by the
storage label) or an explicit memory+storage
pair (``16G+512G``). Conflicting values for a field leave that field unset.
"""

import re

from worthpilot.adapters import capacity

RAM_LABELED = (
    re.compile(r"(?<![0-9A-Za-z])(\d{1,3})\s*(?:GB|G)\s*(?:内存|RAM)(?![A-Za-z])", re.IGNORECASE),
    re.compile(r"(?<![A-Za-z])RAM\s*[:：]?\s*(\d{1,3})\s*(?:GB|G)(?![A-Za-z])", re.IGNORECASE),
    re.compile(r"内存\s*[:：]\s*(\d{1,3})\s*(?:GB|G)(?![A-Za-z])", re.IGNORECASE),
)
STORAGE_LABELED = (
    re.compile(
        r"(?<![0-9A-Za-z])(\d{1,4})\s*(GB|G|TB|T)\s*(?:固态硬盘|固态|SSD|硬盘|存储)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:固态硬盘|固态|SSD|硬盘|存储容量|存储)\s*[:：]?\s*(\d{1,4})\s*(GB|G|TB|T)",
        re.IGNORECASE,
    ),
)
PAIR = re.compile(
    r"(?<![0-9A-Za-z])(\d{1,3})\s*(GB|G)\s*[+＋]\s*(\d{1,4})\s*(GB|G|TB|T)", re.IGNORECASE
)


def _capacity(number: str, unit: str) -> int | None:
    return capacity(f"{number}{'TB' if unit.upper() == 'T' else 'GB'}")


def title_specs(title: object) -> tuple[dict, dict, dict]:
    """Return (facts, field_sources, source_excerpts) derived from the listing title."""
    facts: dict[str, int | None] = {"ram_gb": None, "storage_gb": None}
    sources: dict[str, str] = {}
    excerpts: dict[str, str] = {}
    if not isinstance(title, str) or not title:
        return facts, sources, excerpts
    found: dict[str, dict[int, str]] = {"ram_gb": {}, "storage_gb": {}}
    for pattern in RAM_LABELED:
        for match in pattern.finditer(title):
            value = capacity(f"{match.group(1)}GB")
            if value is not None and value <= 1024:
                found["ram_gb"].setdefault(value, match.group(0))
    for pattern in STORAGE_LABELED:
        for match in pattern.finditer(title):
            value = _capacity(match.group(1), match.group(2))
            if value is not None:
                found["storage_gb"].setdefault(value, match.group(0))
    for match in PAIR.finditer(title):
        ram = capacity(f"{match.group(1)}GB")
        storage = _capacity(match.group(3), match.group(4))
        if ram is not None and ram <= 1024 and storage is not None:
            found["ram_gb"].setdefault(ram, match.group(0))
            found["storage_gb"].setdefault(storage, match.group(0))
    for field, values in found.items():
        if len(values) == 1:
            value, excerpt = next(iter(values.items()))
            facts[field] = value
            sources[field] = "listing title (explicit label or specs pair)"
            excerpts[field] = f"title: {excerpt}"[:200]
    return facts, sources, excerpts
