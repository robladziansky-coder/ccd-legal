#!/usr/bin/env python3
"""
Cabin Crew Diary — verified-defunct airline blocklist.

Used by finalize.py to drop listings that belong to airlines known to have
ceased operations (they must never reappear in the published feed).
Used by ai_discover.py only to write human-review suggestions when a career
page already fetched that day talks about a cessation, administration or
liquidation. Suggestions are never applied automatically.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
BLOCKLIST_PATH = HERE / "defunct_airlines.json"
SUGGESTIONS_PATH = HERE / "defunct_suggestions.log"

# Evidence phrases on a page the daily AI step has already fetched.
# Conservative on purpose: do not auto-remove, only suggest for review.
CEASED_RX = re.compile(
    r"ceased operations|has ceased flying|has ceased trading|has ceased\b|"
    r"stop(?:ped|s|ping) (?:all )?(?:commercial )?(?:operations|flying)|"
    r"no longer operating|wound up|winding[- ]up|"
    r"in (?:creditors'?\s*voluntary\s+)?liquidation|entered liquidation|"
    r"in administration|filed for (?:insolvency|bankruptcy)|declared bankrupt|"
    r"insolvency proceedings|vyhlásený konkurz|"
    r"surrender(?:ed|s|ing)? (?:its |their )?(?:UK )?AOC|"
    r"AOC (?:has been )?(?:surrendered|revoked|suspended)|"
    r"operating licence .{0,40}revoked|"
    r"managed wind-?down of operations|has collapsed",
    re.I,
)

_WS = re.compile(r"[^a-z0-9]+")


def norm(value: str) -> str:
    return _WS.sub(" ", (value or "").lower()).strip()


def load_blocklist(path: Path | None = None) -> list[dict]:
    raw = json.loads((path or BLOCKLIST_PATH).read_text(encoding="utf-8"))
    return list(raw.get("airlines") or [])


def _org_is_excluded(org_n: str, entry: dict) -> bool:
    for raw in entry.get("exclusions") or []:
        ex = norm(raw)
        if not ex:
            continue
        if org_n == ex or org_n.startswith(ex + " ") or f" {ex} " in f" {org_n} ":
            return True
    return False


def _name_match(org_n: str, entry: dict) -> bool:
    if not org_n:
        return False
    for raw in entry.get("names") or []:
        name = norm(raw)
        if not name:
            continue
        if org_n == name or org_n.startswith(name + " "):
            return True
    return False


def _codes(listing: dict) -> tuple[str, str]:
    iata = str(listing.get("iata") or "").strip().upper()
    icao = str(listing.get("icao") or "").strip().upper()
    return iata, icao


def _code_excluded(listing: dict, entry: dict) -> bool:
    iata, icao = _codes(listing)
    if iata and iata in {c.upper() for c in entry.get("exclude_iata") or []}:
        return True
    if icao and icao in {c.upper() for c in entry.get("exclude_icao") or []}:
        return True
    return False


def _code_and_name_match(listing: dict, entry: dict, org_n: str) -> bool:
    """IATA/ICAO only count when the organisation name also matches, so a
    later reissued designator cannot hide a live airline."""
    if _code_excluded(listing, entry):
        return False
    if not _name_match(org_n, entry):
        return False
    iata, icao = _codes(listing)
    if iata and iata in {c.upper() for c in entry.get("iata") or []}:
        return True
    if icao and icao in {c.upper() for c in entry.get("icao") or []}:
        return True
    return False


def _slug_match(url: str, entry: dict) -> bool:
    parsed = urlparse(url or "")
    hay = (parsed.netloc.lower().replace("www.", "") + "/" + parsed.path.lower()).strip("/")
    if not hay:
        return False
    blob = "/" + hay + "/"
    for sl in entry.get("exclude_url_slugs") or []:
        if sl and sl.lower() in hay:
            return False
    for sl in entry.get("url_slugs") or []:
        token = (sl or "").lower().strip("/")
        if token and re.search(rf"[/._-]{re.escape(token)}(?:[/._-]|$)", blob):
            return True
    return False


def matching_entry(listing: dict, entries: list[dict] | None = None) -> dict | None:
    entries = entries if entries is not None else load_blocklist()
    org_n = norm(str(listing.get("org") or ""))
    url = str(listing.get("url") or "")
    for entry in entries:
        if _org_is_excluded(org_n, entry) or _code_excluded(listing, entry):
            continue
        if _name_match(org_n, entry) or _code_and_name_match(listing, entry, org_n) or _slug_match(url, entry):
            return entry
    return None


def drop_defunct(listings: list, entries: list[dict] | None = None) -> tuple[list, list]:
    entries = entries if entries is not None else load_blocklist()
    kept, dropped = [], []
    for listing in listings:
        hit = matching_entry(listing, entries)
        if hit:
            dropped.append({"id": listing.get("id"), "org": listing.get("org"), "url": listing.get("url"), "blocked": hit.get("id")})
        else:
            kept.append(listing)
    return kept, dropped


def snippet(text: str, match: re.Match, width: int = 160) -> str:
    start = max(0, match.start() - width // 3)
    end = min(len(text), match.end() + width // 2)
    out = " ".join(text[start:end].split())
    return out[:280]


def scan_page_for_suggestion(org: str, url: str, text: str, entries: list[dict] | None = None) -> dict | None:
    """Return a review suggestion if already-fetched page text talks about a cessation.
    Never used to delete listings."""
    if not text:
        return None
    m = CEASED_RX.search(text)
    if not m:
        return None
    entries = entries if entries is not None else load_blocklist()
    already = bool(matching_entry({"org": org, "url": url}, entries))
    return {
        "org": org,
        "url": url,
        "reason": "career page language looks like a cessation or insolvency",
        "snippet": snippet(text, m),
        "alreadyBlocked": already,
        "status": "suggestion",
    }


def append_suggestions(rows: list[dict], path: Path | None = None, at: str | None = None) -> int:
    """Append new unique suggestions (org+url+reason). Returns how many were added."""
    if not rows:
        return 0
    path = path or SUGGESTIONS_PATH
    existing = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    seen = set()
    parsed = []
    for line in existing:
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        parsed.append(rec)
        seen.add((rec.get("org"), rec.get("url"), rec.get("reason")))
    added = 0
    for row in rows:
        key = (row.get("org"), row.get("url"), row.get("reason"))
        if key in seen:
            continue
        rec = dict(row)
        if at and "at" not in rec:
            rec["at"] = at
        parsed.append(rec)
        seen.add(key)
        added += 1
    if added:
        parsed = parsed[-200:]
        path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in parsed) + "\n", encoding="utf-8")
    return added


if __name__ == "__main__":
    raise SystemExit("This module is imported by finalize.py and ai_discover.py")
