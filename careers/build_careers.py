#!/usr/bin/env python3
"""
Cabin Crew Diary - live careers feed builder (careers.json).

Runs daily in GitHub Actions (or by hand). Standard library only.
1. Pulls cabin crew openings straight from airline job systems (Workable, SmartRecruiters,
   SuccessFactors RSS, Teamtailor, iCIMS, Ryanair / Jet2 / TUI / Gulf Air / Vietjet lists, Emirates events).
1b. Takes leads from cabin-crew aggregators / agencies (The Crew Talk daily index, Cabin Crew Wings, CabinOpenings,
   MECCTI inflightcrewjobs.com) and re-verifies every lead on the EMPLOYER's own page.
2. Re-verifies a curated list of specific posting pages (HTTP 200 + cabin crew text + not "closed").
3. Keeps ONLY cabin crew roles: drops pilots, engineers, ground, management, talent pools,
   open/spontaneous applications and any event or posting whose date / closing date has passed.
Every entry links to ONE specific posting or recruitment event page - never a generic careers home.
"""
import concurrent.futures as cf, datetime as dt, html, json, re, sys, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

TODAY = dt.date.today()
UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36 CabinCrewDiaryFeed/1.0'
OUT = Path(__file__).with_name('careers.json')
LOG = []

def log(*a):
    LOG.append(' '.join(str(x) for x in a)); print(*a, file=sys.stderr)

def fetch(url, data=None, headers=None, timeout=30):
    for attempt in range(3):
        r = _fetch(url, data, headers, timeout)
        if r[0] not in (0, 429, 502, 503, 504): return r
        __import__('time').sleep(3 * (attempt + 1))
    return r

def _fetch(url, data=None, headers=None, timeout=30):
    h = {'User-Agent': UA, 'Accept': 'text/html,application/xhtml+xml,application/json,application/xml;q=0.9,*/*;q=0.8', 'Accept-Language': 'en-GB,en;q=0.9'}
    if headers: h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.geturl(), r.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.code, url, ''
    except Exception as e:
        return 0, url, ''

def visible(b):
    b = re.sub(r'<script[\s\S]*?</script>|<style[\s\S]*?</style>|<noscript[\s\S]*?</noscript>', ' ', b, flags=re.I)
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', b))).strip()

def clean(s):
    return re.sub(r'\s+', ' ', html.unescape(re.sub(r'<[^>]+>', ' ', s or ''))).strip()

# ───────────── role filter ─────────────
CABIN = re.compile(r'cabin crew|cabin attendant|flight attendant|steward|purser|cabin supervisor|cabin manager|cabin senior|'
                   r'flugbegleit|tripulante de cabina|\btcp\b|\bpnc\b|assistente di volo|personel[u]? pok[lł]adow|członek personelu|'
                   r'kabinsko osoblje|cabin crew member|cabin host|空中乘务员|tiếp viên|cabin crew recruitment|nawat', re.I)
NOT_CABIN = re.compile(r'pilot|captain|first officer|\bf/?o\b|cadet|engineer|technician|mechanic|cabinet|cabin modification|cabin interior|'
                       r'cabinemonteur|maintenance|instructor|trainer|training captain|examiner|manager|management|head of|director|'
                       r'intern(ship)?\b|planner|planning|controller|coordinator|recruiter|analyst|specialist|officer|agent|'
                       r'demand|roster|scheduler|ground|ramp|baggage|customer service|sales|talent pool|future opportunit|'
                       r'spontan|open application|general application|candidature spontan|webinar|sme\b|developer|lounge|cabin service|cleaning|cleaner|'
                       r'catering|appearance|groomer|hub lounges|demand|performance|cabin appearance|\bshift\b|airport cabin|overnight|'
                       r'expression of interest|\beoi\b|register (your )?interest|future openings|talent pool|candidate pool|\bpool\b', re.I)

def is_cabin(title):
    if re.search(r'cabin crew (instructor|trainer)|cabin (safety )?instructor', title, re.I) and not re.search(r'pilot|captain|first officer|type rating|engineer', title, re.I):
        return True
    return bool(CABIN.search(title)) and not NOT_CABIN.search(title)

def positions(title):
    t = title.lower()
    p = []
    if re.search(r'purser|senior|supervisor|cabin manager|chief|sccm|\blead\b|capo cabina|direct entry', t): p.append('senior')
    if re.search(r'\bv?vip\b|business jet|private|corporate|cabin host', t): p.append('vip')
    if not p or re.search(r'junior|member|attendant|cabin crew\b(?! manager)', t) and 'senior' not in p: p.insert(0, 'cabin')
    return sorted(set(p), key=['cabin', 'senior', 'vip'].index)

MONTHS = {m: i + 1 for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'])}
def dates_in(text):
    """Dates mentioned in a title / close-date text (event day or closing date)."""
    out = []
    for d, m, y in re.findall(r'\b(\d{1,2})(?:st|nd|rd|th)?[\s\-\.]+([A-Za-z]{3,9})\.?,?[\s\-]+(20\d\d)\b', text):
        mm = MONTHS.get(m[:3].lower())
        if mm:
            try: out.append(dt.date(int(y), mm, int(d)))
            except ValueError: pass
    for m, d, y in re.findall(r'\b([A-Za-z]{3,9})\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(20\d\d)\b', text):
        mm = MONTHS.get(m[:3].lower())
        if mm:
            try: out.append(dt.date(int(y), mm, int(d)))
            except ValueError: pass
    return out

def expired_by_title(title):
    ds = dates_in(title)
    return bool(ds) and max(ds) < TODAY

CLOSE_RE = re.compile(r'(?:closing date|close date|close:|closes?|deadline|apply by|applications close)[^0-9A-Za-z]{0,20}'
                      r'(\d{1,2}[-/. ]\w{2,9}[-/. ,]+20\d\d|\w{3,9} \d{1,2},? 20\d\d)', re.I)
def close_date(text):
    m = CLOSE_RE.search(text)
    if not m: return None
    s = m.group(1)
    mm = re.match(r'(\d{1,2})[/.](\d{1,2})[/.](20\d\d)', s)
    if mm:
        try: return dt.date(int(mm.group(3)), int(mm.group(2)), int(mm.group(1)))
        except ValueError: return None
    ds = dates_in(s.replace('-', ' '))
    return ds[0] if ds else None

GONE = re.compile(r'(job (is )?(no longer|not) (available|found)|requested job could not be found|position (has been )?(filled|closed)|'
                  r'has been filled|vacancy (has )?(expired|closed)|this job has expired|job has expired|no longer accepting applications|'
                  r'applications? (are|is) (now )?closed|recruitment (is )?closed|page (not found|no longer available)|error 404|'
                  r'posting (is )?closed|this position is closed|offer (has )?expired|stellenanzeige ist nicht mehr|no longer accepting responses|'
                  r'don.t have any open days planned|no open days planned|all our positions are currently filled|no current vacancies|'
                  r'there are no (open|current) (positions|vacancies))', re.I)

# ───────────── helpers to build entries ─────────────
ENTRIES = []
def add(org, title, location, url, region, iata=None, acmi=False, kind='posting', source='', posted=None, closes=None, check=True):
    title = clean(title); location = clean(location)
    url = re.sub(r'\?feedId=[^#]*', '', url)
    location = re.sub(r',\s*(20\d\d|[A-Z0-9]{2,4}\s?[0-9][A-Z0-9 ]{1,4}|\d{3,6})$', '', location).strip(' ,')
    m = re.search(r'\(([^()]+)\)\s*$', title)
    if (not location or len(location) <= 3) and m: location = m.group(1)
    if not location and '|' in title: location = title.split('|')[-1].strip()
    location = location or ('Riyadh' if 'NAWAT' in title else '—')
    ENTRIES.append(dict(org=org, iata=iata, title=title, location=location, url=url, region=region,
                        acmi=acmi, kind=kind, source=source, posted=posted, closes=closes, check=check))

def sf_rss(host, org, region, iata=None, acmi=False, kw='cabin', path_prefix='', org_from=None):
    """SAP SuccessFactors Career Site RSS (Wizz Air, Aegean, KLM, SAS, Singapore Airlines, Air India...)."""
    st, _, b = fetch(f'https://{host}/services/rss/job/?locale=en_GB&keywords=({urllib.parse.quote(kw)})')
    if st != 200 or '<rss' not in b: log('WARN rss', host, st); return
    root = ET.fromstring(b.encode('utf-8'))
    for it in root.iter('item'):
        t = (it.findtext('title') or '').strip(); link = (it.findtext('link') or '').strip()
        loc = ''
        m = re.match(r'(.*)\(([^()]*)\)\s*$', t)
        if m: t, loc = m.group(1).strip(), m.group(2)
        if is_cabin(t) and not expired_by_title(t):
            add(org_from(t) if org_from else org, t, loc, link, region, iata, acmi, 'event' if 'recruitment day' in t.lower() else 'posting', 'successfactors')

def workable(slug, org, region, iata=None, acmi=False):
    st, _, b = fetch(f'https://apply.workable.com/api/v3/accounts/{slug}/jobs', b'{}', {'Content-Type': 'application/json', 'Accept': 'application/json'})
    if st != 200: log('WARN workable', slug, st); return
    for x in json.loads(b).get('results', []):
        if x.get('state') == 'published' and is_cabin(x['title']):
            loc = ' · '.join(dict.fromkeys(l.get('city') or l.get('country') for l in x.get('locations') or [x.get('location', {})]))
            add(org, x['title'], loc, f"https://apply.workable.com/{slug}/j/{x['shortcode']}/", region, iata, acmi, source='workable', posted=(x.get('published') or '')[:10])

def smartrecruiters(company, org, region, iata=None, acmi=False):
    st, _, b = fetch(f'https://api.smartrecruiters.com/v1/companies/{company}/postings?limit=100', headers={'Accept': 'application/json'})
    if st != 200: log('WARN sr', company, st); return
    for x in json.loads(b).get('content', []):
        if is_cabin(x['name']) and not expired_by_title(x['name']):
            loc = ', '.join(v for v in [x['location'].get('city'), x['location'].get('country', '').upper()] if v)
            add(org, x['name'], loc, f"https://jobs.smartrecruiters.com/{company}/{x['id']}", region, iata, acmi, source='smartrecruiters', posted=(x.get('releasedDate') or '')[:10])

def workday(host, tenant, site, q, org, region, iata=None, acmi=False):
    """Workday CXS public job search API (Finnair, Scoot, Breeze...)."""
    body = json.dumps({'appliedFacets': {}, 'limit': 20, 'offset': 0, 'searchText': q}).encode()
    st, _, b = fetch(f'https://{host}/wday/cxs/{tenant}/{site}/jobs', body, {'Content-Type': 'application/json', 'Accept': 'application/json'})
    if st != 200: log('WARN workday', host, st); return
    for x in json.loads(b).get('jobPostings', []):
        t = x.get('title', '')
        if is_cabin(t) and not expired_by_title(t):
            add(org, t, x.get('locationsText', ''), f"https://{host}/en-US/{site}{x['externalPath']}", region, iata, acmi, source='workday', check=False)

def teamtailor(base, org, region, iata=None, acmi=False):
    st, _, b = fetch(base)
    if st != 200: log('WARN teamtailor', base, st); return
    seen = set()
    for href, inner in re.findall(r'<a[^>]+href="(https://[^"]+/jobs/\d+-[^"]+)"[^>]*>([\s\S]*?)</a>', b):
        if href in seen: continue
        seen.add(href); t = clean(inner).split(' Crew · ')[0]
        t = clean(re.sub(r'<span[\s\S]*', '', inner)) or t
        if is_cabin(t): add(org, t, '', href, region, iata, acmi, source='teamtailor')

def icims(base, org, region, iata=None, acmi=False, kw='', vip=False):
    st, _, b = fetch(f'{base}/jobs/search?ss=1&in_iframe=1&pr=0' + (f'&searchKeyword={urllib.parse.quote(kw)}' if kw else ''))
    if st != 200: log('WARN icims', base, st); return
    for href, inner in re.findall(r'<a[^>]+href="(https://[^"]+/jobs/\d+/[^"]+/job)\?in_iframe=1"[^>]*>([\s\S]*?)</a>', b):
        t = clean(inner)
        t = re.sub(r'^Title\s*', '', t).replace('Cabin Host/ess', 'Cabin Host / Hostess')
        if t and is_cabin(t) and not expired_by_title(t):
            loc = t.split('|')[-1].strip() if '|' in t else ('Dallas-Fort Worth (DFW)' if 'envoy' in base else '')
            add(org, t + (' · VIP' if vip and 'vip' not in t.lower() else ''), loc or ('Europe' if 'Europe' in t else 'United States' if 'america' in base else ''), href, region, iata, acmi, 'event' if 'event' in t.lower() else 'posting', 'icims')

def ryanair_group():
    seen = set()
    for page in range(1, 6):
        st, _, b = fetch(f'https://careers.ryanair.com/jobs/?search=cabin+crew' + (f'&page={page}' if page > 1 else ''))
        if st != 200: break
        links = re.findall(r'href="(https://careers.ryanair.com/jobs/([a-z0-9-]*cabin-crew[a-z0-9-]*)/)"', b)
        new = [l for l in links if l[0] not in seen]
        if not new: break
        for url, slug in new:
            seen.add(url)
    for url in sorted(seen):
        slug = url.rstrip('/').split('/')[-1]
        st, final, b = fetch(url)
        if st != 200: continue
        m = re.search(r'class="wp-block-post-title[^"]*">([\s\S]*?)</h2>', b) or re.search(r'<title>([\s\S]*?)</title>', b)
        t = clean(m.group(1)).replace(' – Careers', '').strip() if m else slug.replace('-', ' ').title()
        if not is_cabin(t) or expired_by_title(t) or GONE.search(visible(b)[:20000]): continue
        org = 'Buzz' if t.lower().startswith('buzz') else 'Lauda Europe' if t.lower().startswith('lauda') else 'Malta Air' if t.lower().startswith('malta air') else 'Ryanair'
        iata = {'Ryanair': 'FR', 'Buzz': 'RR', 'Lauda Europe': 'OE', 'Malta Air': 'AL'}[org]
        parts = [x.strip() for x in re.split(r'\s[–-]\s', t)]
        loc = parts[1] if len(parts) > 1 else ''
        add(org, t, loc, url, 'europe', iata, False, 'event' if 'recruitment day' in t.lower() else 'posting', 'ryanair', check=False)

def jet2():
    st, _, b = fetch('https://jet2careers.com/careers-with-us/airline/cabin-crew/')
    if st != 200: log('WARN jet2', st); return
    for vid in sorted(set(re.findall(r'href="/vacancy/(\d+)/?"', b))):
        url = f'https://jet2careers.com/vacancy/{vid}/'
        st, _, p = fetch(url)
        if st != 200: continue
        m = re.search(r'<h1[^>]*>([\s\S]*?)</h1>', p); t = clean(m.group(1)) if m else ''
        if t and is_cabin(t):
            loc = t.split(' - ', 1)[1] if ' - ' in t else ''
            add('Jet2', t, loc, url, 'europe', 'LS', source='jet2', check=False)

def tui():
    st, _, b = fetch('https://careers.tuigroup.com/en/category/airline-jobs/2743/32173952/1')
    if st != 200: log('WARN tui', st); return
    for path, city, slug in sorted(set(re.findall(r'href="(/en/job/([a-z\-]+)/([a-z0-9\-]+)/\d+/\d+)"', b))):
        t = slug.replace('-', ' ').title().replace('Tui', 'TUI')
        if is_cabin(t) and 'student' not in t.lower():
            add('TUI fly Belgium' if city == 'zaventem' else 'TUI Airways', t, city.title(), 'https://careers.tuigroup.com' + path, 'europe', 'TB' if city == 'zaventem' else 'BY', source='tui')

def gulf_air():
    st, _, b = fetch('https://gulfairgroup.sniperhire.net/')
    if st != 200: log('WARN gulfair', st); return
    t = visible(re.sub(r'<a[^>]+href="/vacancy/(\d+)"[^>]*>', r' @@\1@@ ', b))
    for vid, chunk in re.findall(r'@@(\d+)@@([^@]*)', t):
        m = re.search(r'(CABIN CREW[^“"]*?)(?:“|"|Company|$)', chunk)
        if m:
            title = m.group(1).strip().title().replace('Uae', 'UAE')
            if not is_cabin(title): continue
            add('Gulf Air', title, title.split(' - ')[-1], f'https://gulfairgroup.sniperhire.net/vacancy/{vid}', 'middleEast', 'GF', source='sniperhire')

def vietjet():
    st, _, b = fetch('https://jobs.vietjetair.com/Jobs/Category/2')
    if st != 200: log('WARN vietjet', st); return
    for vid in sorted(set(re.findall(r'href="/Jobs/Vacancy/(\d+)"', b))):
        url = f'https://jobs.vietjetair.com/Jobs/Vacancy/{vid}'
        st, _, p = fetch(url)
        if st != 200: continue
        v = visible(p)
        m = re.search(r'Close:\s*\S*\s*(\d{2}/\d{2}/20\d\d)\s+(.*?)\s+Job Overview', v)
        if not m: continue
        d, mo, y = map(int, m.group(1).split('/'))
        if dt.date(y, mo, d) < TODAY: continue
        t = m.group(2).strip()
        if is_cabin(t) or 'cabin crew' in t.lower():
            add('Vietjet', t, 'Vietnam', url, 'asia', 'VJ', kind='event' if 'day' in t.lower() or 'interview' in t.lower() else 'posting', source='vietjet', closes=f'{y:04d}-{mo:02d}-{d:02d}', check=False)

def emirates():
    st, _, b = fetch('https://www.emiratesgroupcareers.com/cabin-crew/')
    if st != 200: log('WARN emirates', st); return
    by_region = {}
    for m in re.finditer(r'class="cc_events_item"\s+data-eventtype="([^"]+)"\s+data-region="([^"]*)"\s+data-country="([^"]*)"([\s\S]*?)(?=class="cc_events_item"|$)', b):
        etype, reg, country, body = m.groups()
        city = clean((re.search(r'class="_country">([\s\S]*?)</div>', body) or [None, ''])[1])
        date = clean((re.search(r'class="_date[^"]*">\s*<span[^>]*>([\s\S]*?)</span>', body) or [None, ''])[1])
        if not city or not date: continue
        try:
            d = dt.datetime.strptime(f'{date} {TODAY.year}', '%d %b %Y').date()
            if d < TODAY - dt.timedelta(days=60): d = d.replace(year=TODAY.year + 1)
        except ValueError: continue
        if d < TODAY: continue
        by_region.setdefault(reg or 'Other', []).append((d, city.split(',')[0], etype))
    rmap = {'Europe': 'europe', 'Africa': 'africa', 'Asia': 'asia', 'Americas': 'americas', 'North America': 'americas', 'South America': 'americas',
            'Australasia': 'oceania', 'Oceania': 'oceania', 'Middle East': 'middleEast', 'GCC': 'middleEast'}
    for reg, evs in sorted(by_region.items()):
        evs = sorted(set(evs))
        nxt = ' · '.join(f"{c} {d.strftime('%d %b')}" for d, c, _ in evs[:6])
        add('Emirates', f'Cabin Crew Open Days & Assessments – {reg} ({len(evs)} upcoming)', nxt + (' …' if len(evs) > 6 else ''),
            'https://www.emiratesgroupcareers.com/cabin-crew/#' + re.sub(r'[^a-z]+', '-', reg.lower()), rmap.get(reg, 'global'), 'EK', kind='event', source='emirates-events',
            closes=evs[-1][0].isoformat(), check=False)

# ───────────── broad sources: aggregators + agencies (every lead re-verified at the employer) ─────────────
CC_REGION = {}
for _r, _cs in {
    'europe': 'AL AD AM AT AZ BA BE BG BY CH CY CZ DE DK EE ES FI FO FR GB GE GI GR HR HU IE IS IT LI LT LU LV MC MD ME MK MT NL NO PL PT RO RS RU SE SI SK SM TR UA UK XK',
    'middleEast': 'AE BH IL IQ IR JO KW LB OM QA SA SY YE',
    'asia': 'AF BD BN BT CN HK ID IN JP KG KH KR KZ LA LK MM MN MO MV MY NP PH PK SG TH TJ TL TM TW UZ VN',
    'oceania': 'AU FJ NC NZ PF PG WS TO VU',
    'africa': 'AO BF BI BJ BW CD CF CG CI CM CV DJ DZ EG ER ET GA GH GM GN GQ GW KE KM LR LS LY MA MG ML MR MU MW MZ NA NE NG RE RW SC SD SL SN SO SS ST SZ TD TG TN TZ UG ZA ZM ZW',
    'americas': 'AG AR AW BB BO BR BS BZ CA CL CO CR CU CW DM DO EC GD GT GY HN HT JM KN KY LC MX NI PA PE PR PY SR SV TC TT US UY VC VE VG VI',
}.items():
    for _c in _cs.split(): CC_REGION[_c] = _r
TCT_REGION = {'Europe': 'europe', 'Amérique du Nord': 'americas', 'Amérique latine': 'americas', 'Afrique': 'africa', 'Asie-Pacifique': 'asia', 'Golfe': 'middleEast'}

# Airlines / operators whose main business is ACMI (wet lease: aircraft + crew for other airlines).
ACMI_ORG = re.compile(r'^(hi ?fly|dat\b|danish air transport|asl airlines|helvetic|avion express|smartlynx|airexplore|heston|getjet|'
                      r'wamos|titan airways|air atlanta|jettime|electra|klasjet|privilege style|fly2sky|carpatair|air horizont|maleth|'
                      r'swiftair|albastar|fly4|universal air|nordic aviation|xfly|go2sky|aerovista|bluebird nordic|amelia)', re.I)
NOT_ACMI_ORG = re.compile(r'^enter air', re.I)
GROUND_ORG = re.compile(r'unifi|\babm\b|swissport|menzies|dnata|worldwide flight|\bwfs\b|g2 secure|atlantic aviation|signature aviation|prospect airport|aviator|goodwin', re.I)   # Enter Air = tour-operator charter airline, not ACMI

SEARCHY = re.compile(r'/search|search\.ftl|moresearch|job%20category|job category|/content/events|searchjobs|job-requisitions|/jobs/?\?|careercenter|candidateportal|jobboard/[^/]+/?$', re.I)
GENERIC_PATH = re.compile(r'^/(?:[a-z]{2}(?:[-_][a-z]{2})?/)?(?:[a-z-]*careers?|jobs?|vacanc(?:y|ies)|cabin-?crew|karriere|kariera|kariyer|'
                          r'empleo|recrutement|work-with-us|join-us|offres?)?/?$', re.I)
def is_specific(url):
    """A lead must point at ONE posting / event page, never a careers home or a generic department page."""
    p = urllib.parse.urlparse(url)
    p = p._replace(query='&'.join(x for x in p.query.split('&') if x and not re.match(r'(gclid|fbclid|utm_|_ga|mc_)', x, re.I)))
    if not p.scheme.startswith('http'): return False
    if re.search(r'/careers-with-us/|/cabin-crew/?$|/cabincrew/?$', p.path, re.I) and not p.query: return False
    if SEARCHY.search(p.path + ('?' + p.query if p.query else '')) and not re.search(r'jobid=|opportunityid=|[?&]id=\d', p.query, re.I): return False
    if GENERIC_PATH.match(p.path or '/') and not re.search(r'\d{3,}|jobid|job_?id|id=', p.query, re.I): return False
    return True

def norm_org(o):
    o = {'TUI Airline': 'TUI', 'Vista Global (VistaJet, XO, Jet Edge)': 'VistaJet', 'TUI fly Nederland': 'TUI fly Netherlands'}.get(o, o)
    return re.sub(r'\s*\([^()]*\)\s*$', '', o).strip() or o

LOC_REGION = [(re.compile(r'dubai|abu dhabi|sharjah|doha|riyadh|jeddah|dammam|kuwait|muscat|bahrain|manama|\bUAE\b|, AE\b|, QA\b|, SA\b', re.I), 'middleEast'),
              (re.compile(r'tashkent|almaty|hong kong|kowloon|singapore|kuala lumpur|bangkok|tokyo|seoul|shanghai|beijing|manila|jakarta|delhi|mumbai|, (HK|SG|MY|JP|KR|CN|IN|UZ|KZ)\b', re.I), 'asia'),
              (re.compile(r'sydney|melbourne|brisbane|perth|auckland|darwin|adelaide|, (AU|NZ)\b', re.I), 'oceania'),
              (re.compile(r'johannesburg|cape town|nairobi|lagos|cairo|casablanca|addis|, (ZA|KE|NG|EG|MA|ET)\b', re.I), 'africa'),
              (re.compile(r'toluca|mexico|miami|new york|los angeles|van nuys|, (US|CA|MX|BR)\b|united states', re.I), 'americas')]
def region_for(loc, region):
    for rx, r in LOC_REGION:
        if rx.search(loc or ''): return r
    return region

def lead(org, title, loc, url, region, source, vip=False, iata=None, agg_ok=False, kind=None):
    region = region_for(f'{title} {loc}', region)
    if not url or not is_specific(url) or not is_cabin(title) or expired_by_title(title) or GROUND_ORG.search(org): return
    org = norm_org(org)
    if org.startswith('Alaska Airlines, Hawaiian'): org = 'Hawaiian Airlines' if title.lower().startswith('hawaiian') else 'Horizon Air' if 'horizon' in title.lower() else 'Alaska Airlines'
    acmi = bool(ACMI_ORG.search(org)) and not NOT_ACMI_ORG.search(org)
    if kind is None: kind = 'event' if re.search(r'recruitment day|open day|assessment day|recruitment event|open house', title, re.I) else 'posting'
    add(org, title + (' · VIP' if vip and not re.search(r'\bv?vip\b', title, re.I) else ''), loc, url, region, iata, acmi, kind, source)
    ENTRIES[-1]['agg_ok'] = agg_ok

def _employer_link(page_url, pattern):
    st, _, b = fetch(page_url, timeout=25)
    if st != 200: return None
    m = re.search(pattern, b)
    return html.unescape(m.group(1)) if m else None

def thecrewtalk():
    """The Crew Talk reads ~165 European + private-aviation operators' career pages every morning and drops a job as soon
    as it closes at the employer. We take its cabin-crew index, resolve each job to the EMPLOYER's own page, and verify it there."""
    items = []
    for sect, private in (('crew-commercial-airlines', False), ('crew-private-aviation', True)):
        st, _, b = fetch(f'https://thecrewtalk.com/en/jobs/{sect}/index.json')
        if st != 200: log('WARN thecrewtalk', sect, st); continue
        d = json.loads(b)
        for a in d['a']:
            if a[8] != 'cabine': continue
            org, title, loc = d['ops'][a[3]], a[1], d['lieux'][a[4]]
            if not is_cabin(title) or expired_by_title(title) or org.lower().startswith('emirates'): continue  # Emirates: own fetcher
            reg = CC_REGION.get(a[6]) or TCT_REGION.get(d['regions'][a[7]], 'global')
            loc = re.sub(r'^(Grèce|Australie|Allemagne|Espagne|Italie|Pays-Bas|Belgique|Suisse|Autriche|Danemark|Suède|Norvège|Royaume-Uni|Irlande|Pologne|Hongrie|Roumanie|Croatie|Chypre|Malte|Portugal|France), ([A-Z]{2})$',
                         lambda m: {'Grèce': 'Greece', 'Australie': 'Australia', 'Allemagne': 'Germany', 'Espagne': 'Spain', 'Italie': 'Italy', 'Pays-Bas': 'Netherlands', 'Belgique': 'Belgium', 'Suisse': 'Switzerland', 'Autriche': 'Austria', 'Danemark': 'Denmark', 'Suède': 'Sweden', 'Norvège': 'Norway', 'Royaume-Uni': 'United Kingdom', 'Irlande': 'Ireland', 'Pologne': 'Poland', 'Hongrie': 'Hungary', 'Roumanie': 'Romania', 'Croatie': 'Croatia', 'Chypre': 'Cyprus', 'Malte': 'Malta'}.get(m.group(1), m.group(1)), loc)
            if loc == 'Remote job': loc = 'Flexible / home-based'
            items.append((org, title, loc, 'https://thecrewtalk.com' + d['bases'][a[13]] + a[0] + '/', reg, private))
    def res(it):
        u = _employer_link(it[3], r'href="(https?://[^"]+)"[^>]*>\s*See and apply at the (?:employer|operator)')
        return it, u
    with cf.ThreadPoolExecutor(6) as ex:
        for (org, title, loc, page, reg, private), u in ex.map(res, items):
            if u: lead(org, title, loc, u, reg, 'thecrewtalk', vip=private, agg_ok=True)
    log('thecrewtalk leads', len(items))

def cabincrewwings():
    """Cabin Crew Wings job board (UK-focused) - each job page links to the airline's apply page."""
    links = []
    for p in range(1, 6):
        st, _, b = fetch('https://jobs.cabincrewwings.com/?feed=job_feed' + (f'&paged={p}' if p > 1 else ''))
        if st != 200 or '<item>' not in b: break
        root = ET.fromstring(b.encode('utf-8'))
        links += [((it.findtext('title') or '').strip(), (it.findtext('link') or '').strip()) for it in root.iter('item')]
    def res(x):
        return x, _employer_link(x[1], r'href="(https?://(?!jobs\.cabincrewwings|www\.cabincrewwings)[^"]+)"[^>]*>\s*Apply\b')
    with cf.ThreadPoolExecutor(4) as ex:
        for (t, _), u in ex.map(res, links):
            t = html.unescape(t)
            parts = [s.strip() for s in re.split(r'\s[–-]\s', t, 1)]
            org = re.sub(r'\s*(Cabin Crew|Flight Attendants?).*$', '', parts[0], flags=re.I).strip() or parts[0]
            # airlines we already read straight from their own job system are skipped here (CCW links there are often stale)
            if u and not re.match(r'(jet2|emirates|etihad|wizz|ryanair|tui|riyadh|qantas|virgin australia)', org, re.I):
                lead(org, t, parts[1] if len(parts) > 1 else '', u, 'europe', 'cabincrewwings')
    log('cabincrewwings leads', len(links))

def cabinopenings():
    """CabinOpenings.com (US/Canada flight attendant hiring tracker) - we take the 'evidence' link of rows marked Open."""
    st, _, b = fetch('https://cabinopenings.com/')
    if st != 200: log('WARN cabinopenings', st); return
    for row in re.findall(r'<li class="mrow mr-open"[\s\S]*?</li>', b):
        name = re.search(r'class="aname-t">([^<]+)<', row)
        ev = re.search(r'<a href="(https?://[^"]+)"[^>]*>evidence</a>', row)
        note = re.search(r'class="mr-n"[^>]*>([\s\S]*?)</p>', row)
        if not (name and ev): continue
        t = 'Flight Attendant'
        m = re.search(r'&quot;([^&]*(?:flight attendant|cabin)[^&]*)&quot;', note.group(1) if note else '', re.I)
        if m: t = clean(m.group(1))
        loc = ''
        lm = re.search(r'\bat ([A-Z][^,]{2,60}?\([A-Z]{3}\))', clean(note.group(1)) if note else '')
        if lm: loc = lm.group(1)
        lead(clean(name.group(1)), t, loc or 'United States', html.unescape(ev.group(1)), 'americas', 'cabinopenings')

def meccti():
    """MECCTI cabin crew recruitment agency (mecabincrew.com / inflightcrewjobs.com) - Kuwait Airways & partner campaigns."""
    st, _, b = fetch('https://www.inflightcrewjobs.com/api/jobs?limit=100', headers={'Accept': 'application/json'})
    if st != 200: log('WARN meccti', st); return
    for x in json.loads(b).get('items', []):
        if x.get('category') != 'cabin-crew': continue
        org = (x.get('employer') or '').strip() or 'MECCTI (for a Kuwait-based airline)'
        t = x['title'] + (f" ({x['summary']})" if x.get('summary') else '')
        loc = x.get('location') or 'Kuwait'
        add(org, t, loc, x['applyUrl'], 'middleEast', 'KU' if 'kuwait airways' in org.lower() else None, False, 'posting', 'meccti',
            posted=(x.get('postedOn') or '')[:10])
        ENTRIES[-1]['must'] = r'cabin crew'

def indigo(sub, org, region, iata=None, acmi=False):
    """Indigo ATS career pages (KM Malta Airlines...)."""
    st, _, b = fetch(f'https://{sub}.indigo.jobs/')
    if st != 200: log('WARN indigo', sub, st); return
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>([\s\S]*?)</script>', b)
    if not m: return
    found = {}
    def walk(o):
        if isinstance(o, dict):
            if 'title' in o and 'id' in o and o.get('status') == 'active' and isinstance(o.get('id'), int): found[o['id']] = o
            for v in o.values(): walk(v)
        elif isinstance(o, list):
            for v in o: walk(v)
    walk(json.loads(m.group(1)))
    for jid, o in found.items():
        t = o['title']
        if is_cabin(t) and not expired_by_title(t):
            slug = re.sub(r'[^a-z0-9]+', '-', t.lower()).strip('-')
            add(org, t, 'Luqa, Malta' if 'malta' in sub else '', f'https://{sub}.indigo.jobs/jobs/{slug}-{jid}', region, iata, acmi, source='indigo',
                posted=(o.get('original_publish_date') or '')[:10])

# ───────────── curated specific postings (re-verified every run) ─────────────
# (org, iata, title, location, url, region, acmi, must_contain_regex)
CURATED = [
    # ACMI / wet-lease operators (Enter Air below = charter airline, NOT ACMI)
    ('Hi Fly', '5K', 'Cabin Crew Members (with or without attestation)', 'Lisbon, Portugal · worldwide ops', 'https://hifly.factorialhr.pt/job_posting/cabin-crew-members-253623', 'europe', True, r'cabin crew'),
    ('DAT Danish Air Transport', 'DX', 'Airbus Cabin Attendants (Copenhagen base)', 'Copenhagen, Denmark', 'https://dat.dk/corporate/careers/airbus-cabin-attendants-copenhagen/', 'europe', True, r'cabin attendant'),
    ('Enter Air', 'E4', 'Junior Cabin Crew (Młodszy Członek Personelu Pokładowego)', 'Warsaw · Katowice · Poznań · Wrocław · Gdańsk', 'https://fly.enterair.pl/kariera/cabin-crew/', 'europe', False, r'stewardes|personel'),
    ('ASL Airlines France', '5O', 'CQP PNC – Cabin Crew (trainee)', 'Paris CDG, France', 'https://careers.aslairlines.com/offer/275', 'europe', True, r'PNC|CQP'),
    ('Sunclass Airlines', 'DK', 'Cabin Crew – Stockholm Arlanda & Gothenburg', 'Stockholm · Gothenburg', 'https://career.sunclassairlines.dk/jobs/8657835-sunclass-airlines-soker-cabin-crew-till-arlanda-och-landvetter', 'europe', False, r'cabin crew'),
    # (Helvetic Airways above is tagged ACMI: most of its fleet flies on wet-lease for SWISS.)
    # Europe – scheduled / leisure
    ('FLYONE Armenia', '3F', 'Flight Attendant', 'Yerevan, Armenia', 'https://flyone.eu/en/About-FLYONE/Careers#FlightAttendant', 'europe', False, r'FLYONE ARMENIA invites you to join its professional team of Flight Attendants'),
    ('Lufthansa City Airlines', 'VL', 'Cabin Crew Member – without flying experience', 'Munich · Frankfurt', 'https://apply.lufthansagroup.careers/index.php?ac=jobad&id=129246', 'europe', False, r'cabin crew'),
    ('Lufthansa City Airlines', 'VL', 'Cabin Crew Member – with flying experience', 'Munich · Frankfurt', 'https://apply.lufthansagroup.careers/index.php?ac=jobad&id=129898', 'europe', False, r'cabin crew'),
    ('SWISS', 'LX', 'Cabin Crew Member Base Zürich (100%)', 'Zürich, Switzerland', 'https://apply.lufthansagroup.careers/index.php?ac=jobad&id=133802', 'europe', False, r'cabin crew'),
    ('Eurowings', 'EW', 'Cabin Crew Member – with flying experience', 'Stuttgart, Germany', 'https://apply.lufthansagroup.careers/index.php?ac=jobad&id=137149', 'europe', False, r'cabin crew'),
    ('Eurowings', 'EW', 'Cabin Crew Member – without flying experience', 'Stuttgart, Germany', 'https://apply.lufthansagroup.careers/index.php?ac=jobad&id=137147', 'europe', False, r'cabin crew'),
    ('Helvetic Airways', '2L', 'Cabin Attendant', 'Zurich, Switzerland', 'https://career.helvetic.com/vacancies#bmsrij', 'europe', True, r'cabin attendant'),
    ('Helvetic Airways', '2L', 'Direct Entry Senior Cabin Attendant', 'Zurich, Switzerland', 'https://career.helvetic.com/vacancies#wfycpm', 'europe', True, r'senior cabin attendant'),
    ('SKY express', 'GQ', 'Cabin Crew Member (no EASA attestation required)', 'Athens, Greece', 'https://eforms.skyexpress.aero/eforms/ccto_03/224/', 'europe', False, r'cabin crew'),
    ('SKY express', 'GQ', 'Senior Cabin Crew Member', 'Athens, Greece', 'https://eforms.skyexpress.aero/eforms/fops_sccm/292/', 'europe', False, r'senior cabin crew'),
    ('La Compagnie', 'B0', 'Purser (Capo Cabina)', 'Milan, Italy', 'https://careers.werecruit.io/fr/la-compagnie/offres/purser-capo-cabina-70d62e', 'europe', False, r'purser'),
    # Middle East
    ('Emirates', 'EK', 'Cabin Crew – apply online (rolling recruitment)', 'Dubai (DXB)', 'https://www.emiratesgroupcareers.com/search-and-apply/267/', 'middleEast', False, r'cabin crew'),
    # Asia-Pacific
    ('Cathay Pacific', 'CX', 'Flight Attendant (Based in Hong Kong)', 'Hong Kong (HKG)', 'https://careers.cathaypacific.com/en/careers/jobs/hong-kong/flight-attendant-based-in-hong-kong-hong-kong-recruitment-29373', 'asia', False, r'flight attendant'),
    ('HK Express', 'UO', 'Flight Attendant', 'Hong Kong (HKG)', 'https://careers.hkexpress.com/cw/en/job/498117', 'asia', False, r'flight attendant'),
    ('HK Express', 'UO', 'Flight Attendant – Chinese Mainland recruitment (Hong Kong base)', 'Chinese Mainland → HKG', 'https://careers.hkexpress.com/cw/en/job/498141', 'asia', False, r'flight attendant'),
    ('Virgin Australia', 'VA', 'Cabin Crew – Perth', 'Perth, WA, Australia', 'https://careers.virginaustralia.com/jobs/cabin-crew-perth-wa-australia-6eb698cf-3c4a-416c-8865-6a79421024f0', 'oceania', False, r'cabin crew'),
    # Americas
    ('Envoy Air', 'MQ', 'Flight Attendant', 'Dallas-Fort Worth (DFW), USA', 'https://careers-envoyair.icims.com/jobs/12624/flight-attendant/job', 'americas', False, r'flight attendant'),
    ('Porter Airlines', 'PD', 'Bilingual Flight Attendant – Ottawa Base (YOW)', 'Ottawa, Canada', 'https://careers.flyporter.com/jobs/5453?lang=en-us', 'americas', False, r'flight attendant'),
]

def add_curated():
    for org, iata, title, loc, url, region, acmi, must in CURATED:
        e = dict(org=org, iata=iata, title=title, location=loc, url=url, region=region, acmi=acmi, kind='posting', source='curated',
                 posted=None, closes=None, check=True, must=must)
        ENTRIES.append(e)

# ───────────── verification ─────────────
def verify(e):
    if not e.get('check'):
        return e, True, 'listed by employer job system'
    st, final, b = fetch(e['url'].split('#')[0])
    if st in (404, 410):
        return e, False, f'HTTP {st}'
    v = visible(b) if st == 200 else ''
    if st != 200 or (len(v) < 200 and e['source'] not in ('workable', 'smartrecruiters', 'meccti')):
        # employer page is behind a bot wall / JS-only: accept ONLY if a daily aggregator confirmed it open this morning
        if e.get('agg_ok'):
            return e, True, f'employer page unreadable (HTTP {st}); confirmed open by The Crew Talk daily read'
        return e, False, f'HTTP {st}' if st != 200 else 'empty page (bot wall / JS only)'
    if e['source'] != 'curated' and not is_specific(final):
        return e, False, f'redirects to a generic page ({final})'
    if GONE.search(v[:20000]):
        return e, False, 'page says closed / filled'
    must = e.get('must') or r'cabin|flight attendant|crew|purser|steward'
    if e['source'] not in ('workable', 'smartrecruiters') and not re.search(must, v, re.I):
        return e, False, 'no cabin crew text on page'
    cd = close_date(v)
    if cd and cd < TODAY:
        return e, False, f'closing date {cd} passed'
    if cd: e['closes'] = cd.isoformat()
    return e, True, 'HTTP 200 + cabin crew text'

def main():
    jobs = [
        lambda: workable('marabu', 'Marabu Airlines', 'europe', 'DI'),
        lambda: sf_rss('careers.wizzair.com', 'Wizz Air', 'europe', 'W6'),
        lambda: sf_rss('jobs.aegeanair.com', 'Aegean Airlines', 'europe', 'A3'),
        lambda: sf_rss('vacancy.klm.com', 'KLM Cityhopper', 'europe', 'WA'),
        lambda: sf_rss('careers.sasgroup.net', 'SAS', 'europe', 'SK'),
        lambda: sf_rss('careers.singaporeair.com', 'Singapore Airlines', 'asia', 'SQ'),
        lambda: sf_rss('careers.airindia.com', 'Air India', 'asia', 'AI'),
        lambda: smartrecruiters('EtihadAirways5', 'Etihad Airways', 'middleEast', 'EY'),
        lambda: smartrecruiters('qantasgroup', 'Qantas Group · Jetconnect', 'oceania', 'QF'),
        lambda: icims('https://cabincrew-riyadhair.icims.com', 'Riyadh Air', 'middleEast', 'RX'),
        lambda: teamtailor('https://career.sunclassairlines.dk/departments/cabin-crew', 'Sunclass Airlines', 'europe', 'DK'),
        lambda: workday('finnair.wd103.myworkdayjobs.com', 'finnair', 'finnair2', 'cabin crew', 'Finnair', 'europe', 'AY'),
        lambda: workday('flyscoot.wd102.myworkdayjobs.com', 'flyscoot', 'ScootExternalCareers', 'cabin crew', 'Scoot', 'asia', 'TR'),
        lambda: workday('flybreeze.wd503.myworkdayjobs.com', 'flybreeze', 'Breeze_Airways', 'flight attendant', 'Breeze Airways', 'americas', 'MX'),
        lambda: icims('https://careers-vistaglobal.icims.com', 'VistaJet', 'europe', kw='cabin', vip=True),
        lambda: icims('https://careers-vistaamerica.icims.com', 'VistaJet · Vista America', 'americas', kw='cabin', vip=True),
        lambda: indigo('km-malta-airlines-limited', 'KM Malta Airlines', 'europe', 'KM'),
        ryanair_group, jet2, tui, gulf_air, vietjet, emirates, meccti, add_curated,
        thecrewtalk, cabincrewwings, cabinopenings,
    ]
    with cf.ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda f: f(), jobs))
    # dedupe by URL (keep first)
    AGG = {'thecrewtalk': 3, 'cabincrewwings': 4, 'cabinopenings': 5}
    ENTRIES.sort(key=lambda e: AGG.get(e['source'], 0))
    def nurl(u):
        p = urllib.parse.urlparse(u.split('#')[0] if 'emiratesgroupcareers' not in u and 'helvetic' not in u else u)
        q = '&'.join(x for x in sorted(p.query.split('&')) if x and not re.match(r'(utm_|feedid|source|lang|language|in_iframe)', x, re.I))
        return (p.netloc.lower().replace('www.', '') + p.path.rstrip('/').lower() + ('?' + q if q else '') + ('#' + p.fragment if p.fragment else ''))
    seen, uniq = set(), []
    for e in ENTRIES:
        org0 = e['org'].split()[0].lower()
        toks = frozenset(w for w in re.findall(r'\w+', e['title'].lower()) if w not in set(re.findall(r'\w+', e['org'].lower())) | {'m', 'f', 'd', 'w', 'all', 'genders', 'vip', 'base', 'based', 'in'})
        loc0 = (re.findall(r'[a-zà-ž]{3,}', e['location'].lower()) or [''])[0]
        k = nurl(e['url']); k2 = (org0, toks, loc0)
        if k in seen or k2 in seen: continue
        seen.add(k); seen.add(k2); uniq.append(e)
    kept, dropped = [], []
    with cf.ThreadPoolExecutor(10) as ex:
        for e, ok, why in ex.map(verify, uniq):
            (kept if ok else dropped).append((e, why))
    # carry-over: a listing from the previous feed that this run did not see (source hiccup) stays only if its page
    # still verifies open today (HTTP 200 + cabin crew text + no closed text + no passed date)
    have = {e['url'] for e, _ in kept}
    try:
        prev = json.loads(OUT.read_text(encoding='utf-8')).get('listings', [])
    except Exception:
        prev = []
    carry = []
    for pl in prev:
        if pl['url'] in have or expired_by_title(pl['title']) or (pl.get('closes') and pl['closes'] < TODAY.isoformat()):
            continue
        carry.append(dict(org=pl['org'], iata=pl.get('iata'), title=pl['title'], location=pl['location'], url=pl['url'], region=pl['region'],
                          acmi=pl.get('isAcmi', False), kind=pl.get('kind', 'posting'), source=pl.get('source', 'carry'), posted=pl.get('posted'),
                          closes=pl.get('closes'), check=True))
    with cf.ThreadPoolExecutor(8) as ex:
        for e, ok, why in ex.map(verify, carry):
            if ok and 'emirates-events' != e['source']: kept.append((e, 'carried over: ' + why)); log('  carry:', e['org'], e['title'][:60])
    # final hard guards
    final = []
    for e, why in kept:
        t = e['title']
        if NOT_CABIN.search(t) and e['source'] != 'curated' and e['source'] != 'emirates-events':
            dropped.append((e, 'non-cabin title')); continue
        if re.search(r'pilot|captain|first officer|engineer', t, re.I):
            dropped.append((e, 'pilot/engineer')); continue
        final.append(e)
    final.sort(key=lambda e: (not e['acmi'], ['europe', 'middleEast', 'asia', 'oceania', 'africa', 'americas', 'global'].index(e['region']), e['org'], e['title']))
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    out = {
        'version': 1,
        'generatedAt': now.isoformat().replace('+00:00', 'Z'),
        'verifiedOn': TODAY.isoformat(),
        'note': 'Only currently open cabin crew postings and upcoming recruitment events, each verified on verifiedOn. No pilot, ground or engineering roles. No generic careers portals.',
        'count': len(final),
        'acmiCount': sum(1 for e in final if e['acmi']),
        'listings': [],
    }
    used = set()
    for i, e in enumerate(final):
        slug = re.sub(r'[^a-z0-9]+', '-', f"{e['org']}-{e['title']}".lower()).strip('-')[:60]
        if slug in used: slug = (slug + '-' + re.sub(r'[^a-z0-9]+', '-', e['location'].lower()).strip('-'))[:80]
        n = 2
        while slug in used: slug = f"{slug.rsplit('~', 1)[0]}~{n}"; n += 1
        used.add(slug)
        out['listings'].append({k: v for k, v in dict(
            id=slug, org=e['org'], iata=e['iata'], title=e['title'], location=e['location'], url=e['url'], region=e['region'],
            positions=positions(e['title']), category='acmi' if e['acmi'] else 'airline', isAcmi=bool(e['acmi']),
            kind=e['kind'], posted=e.get('posted') or None, closes=e.get('closes') or None, verified=TODAY.isoformat(), source=e['source'],
        ).items() if v is not None})
    log(f'KEPT {len(final)} (ACMI {out["acmiCount"]}), DROPPED {len(dropped)}')
    for e, why in dropped: log('  drop:', e['org'], '|', e['title'][:70], '|', why)
    if len(final) < 15:
        log('ERROR: suspiciously few listings - refusing to overwrite a good feed with a broken run')
        sys.exit(1)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')

if __name__ == '__main__':
    main()
