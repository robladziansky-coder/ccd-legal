#!/usr/bin/env python3
"""
Cabin Crew Diary - AI discovery step for the careers feed (runs once a day on the temporary GitHub Actions runner).

Reads the airline career pages listed in ai_sources.json, asks an open-source language model running on the
runner (local HTTP API, nothing leaves the runner) to pick the links that are cabin crew / flight attendant
openings or recruitment days, and adds a listing ONLY when:
  * the link really exists on that career page (the model cannot invent URLs),
  * the title passes the same cabin-crew-only filter as the rest of the feed (no pilot / ground / engineering),
  * the link is a specific posting (not a generic careers portal or search page), and
  * the posting page itself verifies today: HTTP 2xx, cabin crew text, not closed, closing date not passed.
Input:  careers/careers.json (output of build_careers.py)   Output: careers/careers.ai.json + careers/ai_report.json
Never touches careers.json itself; finalize.py decides what gets published.
If an already-fetched career page talks about a cessation, administration or liquidation,
a suggestion is appended to defunct_suggestions.log for human review. Suggestions are never
applied automatically and cannot drop a live airline from the feed.
"""
import concurrent.futures as cf, datetime as dt, json, os, re, sys, time, urllib.parse, urllib.request
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import build_careers as B
import defunct as DF

MODEL = os.environ.get('CCD_MODEL', 'qwen2.5:1.5b')
API = os.environ.get('CCD_LLM_API', 'http://127.0.0.1:11434')
BUDGET_S = int(os.environ.get('CCD_AI_BUDGET_S', '1800'))       # hard time budget for the model calls
MAX_PAGES = int(os.environ.get('CCD_AI_MAX_PAGES', '50'))       # pages sent to the model each run (rotation covers the rest within 2–3 days)
MAX_LINKS = 50
T0 = time.time()

def llm(prompt):
    body = json.dumps({'model': MODEL, 'prompt': prompt, 'stream': False, 'format': 'json',
                       'options': {'temperature': 0, 'num_ctx': 6144, 'num_predict': 700}}).encode()
    req = urllib.request.Request(API + '/api/generate', data=body, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=240) as r:
        return json.loads(r.read().decode())['response']

def links_of(base, body):
    out, seen = [], set()
    for href, txt in re.findall(r'<a\s[^>]*?href=["\']([^"\'#][^"\']*)["\'][^>]*>([\s\S]*?)</a>', body, re.I):
        t = B.clean(txt)[:140]
        if not t or len(t) < 4: continue
        u = urllib.parse.urljoin(base, B.html.unescape(href)).split('#')[0]
        if not u.startswith('https://'): continue
        if re.search(r'facebook|instagram|linkedin|twitter|x\.com|youtube|tiktok|mailto:|javascript:|\.pdf$|\.jpg$|\.png$|privacy|cookie|login|signin|sign-in|/terms', u, re.I): continue
        if u in seen: continue
        seen.add(u); out.append((t, u))
    # rank links that look like job / recruitment pages first (the model still decides which are cabin crew openings)
    jobish = re.compile(r'job|vacanc|posting|offer|career|recruit|position|opening|apply|/o/|/j/|stelle|empleo|emploi|lavor|kariera', re.I)
    out.sort(key=lambda x: (not jobish.search(x[1] + ' ' + x[0]),))
    return out[:MAX_LINKS]

PROMPT = """You extract job openings from an airline careers web page.
Airline: {org}
Page: {url}
Page text (start): {text}

Links on the page (number | link text | url):
{links}

Task: return the links that are a SPECIFIC open job posting or a dated recruitment day / open day for CABIN CREW
(flight attendant, cabin attendant, steward/stewardess, purser, senior cabin crew, VIP cabin host).
Do NOT include pilots, captains, first officers, engineers, technicians, ground staff, airport, customer service,
office, management, trainers, internships, talent pools, general/open applications or generic careers/search pages.
If there are none, return an empty list. Use only numbers from the list above.
Answer as JSON: {{"jobs": [{{"n": <link number>, "title": "<job title>", "location": "<city, country or empty>", "kind": "posting" or "event"}}]}}"""

# AI finds must point at ONE posting / event page: an ATS job path or a posting id in the URL.
# Airline "Flight Attendants" landing pages, careers homes and search pages are never accepted.
POSTING_URL = re.compile(r'(/jobs?/[^?]*\d{3,}|/job/[^/]+/|/jobs/[a-z0-9-]+-[0-9a-f]{6,}|/j/[A-Z0-9]{6,}|/o/[a-z0-9-]{6,}|/offers?/[a-z0-9-]*\d+|'
                         r'/vacanc(?:y|ies)/\d+|/job_posting/|/careers/\d+$|jobid=|jobad&id=\d+|[?&]id=\d+|requisition|/apply/\d+|_R-?\d{4,}|/\d{5,}(?:/|$)|'
                         r'/(?:jobs?|vacatures|vacancy|offres|stellen|aviation-jobs)/[^?#]*(?:cabin|attendant|crew|steward|purser|tcp|pnc))', re.I)

CABIN_IN_LINK = re.compile(r'cabin.?crew|cabin.?attendant|flight.?attendant|steward|purser|inflight|tripulante|flugbegleit|h[oô]tesse|personel.? pok|kabin|assistente di volo|\bPNC\b|\bTCP\b|nawat', re.I)
POOL = re.compile(r'expression.of.interest|\beoi\b|talent.?pool|open.?application|spontaneous|register.(your.?)?interest|general.?application|candidate.?pool', re.I)

# Prefer a city encoded in the posting slug over a location the model may have copied from another link.
CITY_IN_SLUG = [
    (re.compile(r'\bmelbourne\b', re.I), 'Melbourne, VIC, Australia'),
    (re.compile(r'\bbrisbane\b', re.I), 'Brisbane, QLD, Australia'),
    (re.compile(r'\badelaide\b', re.I), 'Adelaide, SA, Australia'),
    (re.compile(r'\bperth\b', re.I), 'Perth, WA, Australia'),
    (re.compile(r'\bsydney\b', re.I), 'Sydney, NSW, Australia'),
    (re.compile(r'\bcanberra\b', re.I), 'Canberra, ACT, Australia'),
]

def loc_from_url(url, fallback):
    path = urllib.parse.urlparse(url).path.replace('-', ' ')
    for rx, loc in CITY_IN_SLUG:
        if rx.search(path):
            return loc
    return fallback

def norm(u):
    p = urllib.parse.urlparse(u)
    return (p.netloc.lower().replace('www.', '') + p.path.rstrip('/').lower() + ('?' + p.query if p.query else ''))

def main():
    feed = json.loads((HERE / 'careers.json').read_text(encoding='utf-8'))
    srcs = json.loads((HERE / 'ai_sources.json').read_text(encoding='utf-8'))['sources']
    # Rotate the start and take a fixed daily batch, so every source is visited at least every 2–3 days
    # without blowing the 30-minute model budget (~21 s/page on the first run).
    k = dt.date.today().toordinal() % len(srcs)
    srcs = srcs[k:] + srcs[:k]
    srcs = srcs[:MAX_PAGES]
    have = {norm(l['url']) for l in feed['listings']}
    have_t = {(l['org'].split()[0].lower(), l['title'].lower()) for l in feed['listings']}
    report = {'model_calls': 0, 'sources': [], 'added': [], 'rejected': 0, 'defunctSuggestions': []}
    pages = {}
    with cf.ThreadPoolExecutor(8) as ex:
        for s, r in zip(srcs, ex.map(lambda s: B.fetch(s['url'], timeout=25), srcs)):
            pages[s['url']] = r
    cands = []
    for s in srcs:
        st, final, body = pages[s['url']]
        v = B.visible(body) if st and 200 <= st < 300 else ''
        lk = links_of(final, body) if v else []
        rec = {'org': s['org'], 'url': s['url'], 'http': st, 'read': False, 'found': 0}
        report['sources'].append(rec)
        if v:
            sug = DF.scan_page_for_suggestion(s['org'], s['url'], v)
            if sug:
                report['defunctSuggestions'].append(sug)
        if len(v) < 150 or not lk:
            rec['why'] = f'HTTP {st}' if not (st and 200 <= st < 300) else 'page needs a browser (JS only / bot wall)'
            continue
        if time.time() - T0 > BUDGET_S:
            rec['why'] = 'time budget used up (read first tomorrow)'; continue
        prompt = PROMPT.format(org=s['org'], url=final, text=v[:1500],
                               links='\n'.join(f'{i}| {t} | {u}' for i, (t, u) in enumerate(lk)))
        try:
            ans = json.loads(llm(prompt)); report['model_calls'] += 1
        except Exception as e:
            rec['why'] = 'model error: ' + type(e).__name__; continue
        rec['read'] = True
        jobs = ans.get('jobs') if isinstance(ans, dict) else None
        for j in jobs if isinstance(jobs, list) else []:
            try: n = int(j.get('n'))
            except Exception: continue
            if not (0 <= n < len(lk)): continue          # model may only choose links that exist on the page
            anchor, url = lk[n]
            blob = f"{anchor} {url}"
            # Visible link text or the URL must already be a cabin-crew posting. Never let the model relabel another job.
            if not CABIN_IN_LINK.search(blob):
                report['rejected'] += 1; continue
            if POOL.search(blob.replace('-', ' ')):
                report['rejected'] += 1; continue
            title = anchor if B.is_cabin(anchor) else str(j.get('title') or '')[:120]
            if not B.is_cabin(title) or re.search(r'pilot|captain|first officer|engineer', title + ' ' + url, re.I):
                report['rejected'] += 1; continue
            if len(title) > 100 or not POSTING_URL.search(url):
                report['rejected'] += 1; continue
            if not B.is_specific(url) or norm(url) in have or (s['org'].split()[0].lower(), B.clean(title).lower()) in have_t:
                continue
            kind = 'event' if (j.get('kind') == 'event' or re.search(r'recruitment day|open day|assessment|event', title, re.I)) else 'posting'
            loc = loc_from_url(url, B.clean(str(j.get('location') or ''))[:80])
            cands.append(dict(org=s['org'], iata=s.get('iata'), title=title, location=loc, url=url,
                              region=s['region'], acmi=bool(s.get('acmi')), kind=kind, source='ai', posted=None, closes=None, check=True,
                              must=r'cabin crew|cabin attendant|flight attendant|steward|purser|inflight crew|cabin host|flugbegleit|tripulante|\bPNC\b|\bTCP\b'))
            have.add(norm(url))
            rec['found'] += 1
    added = []
    seen_loc = set()
    with cf.ThreadPoolExecutor(8) as ex:
        for e, ok, why in ex.map(B.verify, cands):
            if ok and not B.expired_by_title(e['title']):
                loc_key = (e['org'].split()[0].lower(), B.clean(e['title']).lower(), B.clean(e.get('location') or '').lower())
                if loc_key in seen_loc:
                    report['rejected'] += 1; continue
                seen_loc.add(loc_key)
                added.append(e)
            else:
                report['rejected'] += 1
    used = {l['id'] for l in feed['listings']}
    kept_added = []
    for e in added:
        if DF.matching_entry({'org': e.get('org'), 'iata': e.get('iata'), 'url': e.get('url')}):
            report['rejected'] += 1
            report['defunctSuggestions'].append({
                'org': e.get('org'), 'url': e.get('url'),
                'reason': 'new AI listing matches the verified-defunct blocklist; not added',
                'status': 'suggestion', 'alreadyBlocked': True,
            })
            continue
        kept_added.append(e)
    added = kept_added
    for e in added:
        loc = e['location'] or '—'
        slug = re.sub(r'[^a-z0-9]+', '-', f"{e['org']}-{e['title']}".lower()).strip('-')[:60]
        if slug in used: slug = (slug + '-' + re.sub(r'[^a-z0-9]+', '-', loc.lower()).strip('-'))[:80]
        n = 2
        while slug in used: slug = f"{slug.rsplit('~', 1)[0]}~{n}"; n += 1
        used.add(slug)
        feed['listings'].append({k: v for k, v in dict(
            id=slug, org=e['org'], iata=e['iata'], title=e['title'], location=loc, url=e['url'],
            region=B.region_for(loc, e['region']), positions=B.positions(e['title']),
            category='acmi' if e['acmi'] else 'airline', isAcmi=e['acmi'], kind=e['kind'], closes=e.get('closes'),
            verified=B.TODAY.isoformat(), source='ai').items() if v is not None})
        report['added'].append({'org': e['org'], 'title': e['title'], 'url': e['url']})
    feed['count'] = len(feed['listings'])
    feed['acmiCount'] = sum(1 for l in feed['listings'] if l.get('isAcmi'))
    at = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z')
    DF.append_suggestions(report['defunctSuggestions'], at=at)
    (HERE / 'careers.ai.json').write_text(json.dumps(feed, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    report['seconds'] = round(time.time() - T0)
    (HERE / 'ai_report.json').write_text(json.dumps(report, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(f"AI: {report['model_calls']} pages read, {len(added)} new listings added, {report['rejected']} rejected, {report['seconds']} s", file=sys.stderr)
    if report['model_calls'] == 0:
        sys.exit('AI step read no page - treating as failed')

if __name__ == '__main__':
    main()
