# Cabin Crew Diary – live careers feed

`careers.json` is read by the Careers (Kariéra) tab of Cabin Crew Diary:
https://robladziansky-coder.github.io/ccd-legal/careers/careers.json

Automatic refresh (`.github/workflows/careers-feed.yml`, GitHub Actions, temporary runner discarded after each run):
- **3× a day** (04:00, 12:00, 20:00 UTC) `build_careers.py` re-verifies every listing and rebuilds the feed.
- **Once a day** (04:00 UTC run) `ai_discover.py` reads the airline career pages in `ai_sources.json` (Europe, Middle East,
  Asia-Pacific and US major / regional carriers) with an open-source language model on a server, and adds a new listing only
  if its link exists on that page, is a specific posting, and passes the same verification (HTTP 2xx + cabin crew text + not closed).
- `finalize.py` publishes only a well-formed, non-empty feed with at least 50 % of the previous count; otherwise the previous
  feed stays. Every run is recorded in `runs.log`.

`build_careers.py` (Python 3, standard library only): it pulls cabin crew openings straight from airline job systems
(Workable, SmartRecruiters, SuccessFactors RSS, Workday, Teamtailor, iCIMS, Ryanair/Jet2/TUI/Gulf Air/Vietjet
lists, Emirates open days), re-verifies a curated list of specific postings, and keeps only open cabin crew
roles and upcoming recruitment events. Pilot, ground, engineering, management roles, talent pools,
open/spontaneous applications and generic careers pages are never included. Entries of ACMI / wet-lease
operators carry `"category": "acmi"` and `"isAcmi": true`.

Run locally: `python3 careers/build_careers.py`

## Sources (since 3 Dec 2026)
Direct airline job systems (Workable, SmartRecruiters, SuccessFactors RSS, Workday, Teamtailor, iCIMS, Indigo – KM Malta Airlines,
Ryanair group incl. Buzz / Lauda Europe / Malta Air, Jet2, TUI, Gulf Air, Vietjet, Emirates events) **plus** leads from cabin-crew
aggregators and agencies, each re-verified on the employer's own page:
- The Crew Talk daily index (≈165 European airlines + private/VIP operators + Gulf, Americas, Asia-Pacific)
- Cabin Crew Wings job board
- CabinOpenings.com (US flight attendant tracker; only rows marked Open with a specific posting)
- MECCTI agency – inflightcrewjobs.com / mecabincrew.com (Kuwait Airways campaigns)

Quality gate: cabin crew / flight attendant / purser / senior / VIP / cabin crew instructor titles only; no pilots, engineers,
dispatchers, ground handlers (e.g. airport "cabin supervisor" cleaning roles), lounges, talent pools, expressions of interest,
open applications, generic careers or search pages, closed/filled postings or past dates. Dedupe by URL and by airline + role + location.
ACMI tag = operators whose core business is wet lease (Enter Air is a charter airline and is NOT tagged ACMI).
