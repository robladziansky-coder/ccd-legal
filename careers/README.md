# Cabin Crew Diary – live careers feed

`careers.json` is read by the Careers (Kariéra) tab of Cabin Crew Diary:
https://robladziansky-coder.github.io/ccd-legal/careers/careers.json

Automatic refresh (`.github/workflows/careers-feed.yml`, GitHub Actions, temporary runner discarded after each run):
- **3× a day** (04:00, 12:00, 20:00 UTC) `build_careers.py` re-verifies every listing and rebuilds the feed.
- **Once a day** (04:00 UTC run) `ai_discover.py` reads a rotating batch of up to 50 pages from `ai_sources.json` (86 readable
  career sites across Europe, the Middle East, Africa, Asia, the Americas and Oceania) with an open-source language model on a
  server, and adds a new listing only if its link exists on that page, is a specific posting, and passes the same verification
  (HTTP 2xx + cabin crew text + not closed). At this size every source is visited at least every two days.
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

## Model licence notice
The daily AI step (`ai_discover.py`, set in `.github/workflows/careers-feed.yml`) downloads the open-source model
**qwen2.5:1.5b** (Qwen2.5 1.5B Instruct, Apache License 2.0, © Alibaba Cloud) and the Ollama runtime (MIT License) onto
the temporary GitHub runner only; nothing is redistributed. Do not switch to qwen2.5:3b or 72b – those use the
non-commercial Qwen Research / Qwen licence and this app is paid. Licence: https://www.apache.org/licenses/LICENSE-2.0
