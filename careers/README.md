# Cabin Crew Diary – live careers feed

`careers.json` is read by the Careers (Kariéra) tab of Cabin Crew Diary:
https://robladziansky-coder.github.io/ccd-legal/careers/careers.json

Automatic refresh (`.github/workflows/careers-feed.yml`, GitHub Actions, temporary runner discarded after each run):
- **3× a day** at 04:17, 12:17 and 20:17 UTC (05:17, 13:17 and 21:17 Europe/Bratislava in winter; one hour later in summer)
  `build_careers.py` re-verifies every listing and rebuilds the feed. Each slot has +1h and +2h backups. Runs start at
  minute 17 so GitHub is less likely to skip them than jobs scheduled on the hour. A backup exits in seconds, with no
  commit, when the feed was already refreshed in the last 4 hours.
- **Once a day** (04:17 UTC morning slot, or a backup if that run did not succeed) `ai_discover.py` reads a rotating batch of
  up to 50 pages from `ai_sources.json` (86 readable
  career sites across Europe, the Middle East, Africa, Asia, the Americas and Oceania) with an open-source language model on a
  server, and adds a new listing only if its link exists on that page, is a specific posting, and passes the same verification
  (HTTP 2xx + cabin crew text + not closed). At this size every source is visited at least every two days.
- `finalize.py` publishes only a well-formed, non-empty feed with at least 50 % of the previous count (and never an empty
  one); otherwise the previous feed stays, so a partial failure cannot wipe the live list. Every run is recorded in `runs.log`.
  Airlines on the verified-defunct blocklist (`defunct_airlines.json`, checked in `finalize.py` by name, aliases, IATA/ICAO
  together with a name match, or URL slug) are removed and cannot reappear. The daily AI step may only append a human-review
  suggestion to `defunct_suggestions.log` when an already-fetched career page looks like a cessation; it never auto-removes
  a listing.
- A weekly Sunday 03:17 UTC keepalive writes a timestamp only if `main` has had no commit for 30 days, so GitHub does not
  auto-disable scheduled workflows after 60 days of repository inactivity. Successful refresh runs already commit often
  enough that this is only a fallback.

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

## Model licence notice
The daily AI step (`ai_discover.py`, set in `.github/workflows/careers-feed.yml`) downloads the open-source model
**qwen2.5:1.5b** (Qwen2.5 1.5B Instruct, Apache License 2.0, © Alibaba Cloud) and the Ollama runtime (MIT License) onto
the temporary GitHub runner only; nothing is redistributed. Do not switch to qwen2.5:3b or 72b – those use the
non-commercial Qwen Research / Qwen licence and this app is paid. Licence: https://www.apache.org/licenses/LICENSE-2.0
