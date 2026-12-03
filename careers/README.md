# Cabin Crew Diary – live careers feed

`careers.json` is read by the Careers (Kariéra) tab of Cabin Crew Diary:
https://robladziansky-coder.github.io/ccd-legal/careers/careers.json

`build_careers.py` (Python 3, standard library only) rebuilds it every day via
`.github/workflows/careers-feed.yml`: it pulls cabin crew openings straight from airline job systems
(Workable, SmartRecruiters, SuccessFactors RSS, Workday, Teamtailor, iCIMS, Ryanair/Jet2/TUI/Gulf Air/Vietjet
lists, Emirates open days), re-verifies a curated list of specific postings, and keeps only open cabin crew
roles and upcoming recruitment events. Pilot, ground, engineering, management roles, talent pools,
open/spontaneous applications and generic careers pages are never included. Entries of ACMI / wet-lease
operators carry `"category": "acmi"` and `"isAcmi": true`.

Run locally: `python3 careers/build_careers.py`
