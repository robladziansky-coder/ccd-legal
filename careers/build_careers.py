#!/usr/bin/env python3
"""
Cabin Crew Diary - live careers feed builder (careers.json).

Runs daily in GitHub Actions (or by hand). Standard library only.
1. Pulls cabin crew openings straight from airline job systems (Workable, SmartRecruiters,
   SuccessFactors RSS, Teamtailor, iCIMS, Ryanair / Jet2 / TUI / Gulf Air / Vietjet lists, Emirates events).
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
                       r'spontan|open application|general application|candidature spontan|webinar|sme\b|developer', re.I)

def is_cabin(title):
    return bool(CABIN.search(title)) and not NOT_CABIN.search(title)

def positions(title):
    t = title.lower()
    p = []
    if re.search(r'purser|senior|supervisor|cabin manager|chief|sccm|\blead\b|capo cabina|direct entry', t): p.append('senior')
    if re.search(r'\bvip\b|business jet|private|corporate', t): p.append('vip')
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
                  r'posting (is )?closed|this position is closed|offer (has )?expired|stellenanzeige ist nicht mehr)', re.I)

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

# ───────────── curated specific postings (re-verified every run) ─────────────
# (org, iata, title, location, url, region, acmi, must_contain_regex)
CURATED = [
    # ACMI / wet-lease & charter operators
    ('Hi Fly', '5K', 'Cabin Crew Members (with or without attestation)', 'Lisbon, Portugal · worldwide ops', 'https://hifly.factorialhr.pt/job_posting/cabin-crew-members-253623', 'europe', True, r'cabin crew'),
    ('DAT Danish Air Transport', 'DX', 'Airbus Cabin Attendants (Copenhagen base)', 'Copenhagen, Denmark', 'https://dat.dk/corporate/careers/airbus-cabin-attendants-copenhagen/', 'europe', True, r'cabin attendant'),
    ('Enter Air', 'E4', 'Junior Cabin Crew (Młodszy Członek Personelu Pokładowego)', 'Warsaw · Katowice · Poznań · Wrocław · Gdańsk', 'https://fly.enterair.pl/kariera/cabin-crew/', 'europe', True, r'stewardes|personel'),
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
    if st != 200:
        return e, False, f'HTTP {st}'
    v = visible(b)
    if len(v) < 200 and e['source'] not in ('workable', 'smartrecruiters'):
        return e, False, 'empty page (bot wall / JS only)'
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
        ryanair_group, jet2, tui, gulf_air, vietjet, emirates, add_curated,
    ]
    with cf.ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda f: f(), jobs))
    # dedupe by URL (keep first)
    seen, uniq = set(), []
    for e in ENTRIES:
        k = e['url']; k2 = (e['org'].split()[0], e['title'].lower(), e['location'].lower())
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
    for i, e in enumerate(final):
        slug = re.sub(r'[^a-z0-9]+', '-', f"{e['org']}-{e['title']}".lower()).strip('-')[:60]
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
