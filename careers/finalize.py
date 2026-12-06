#!/usr/bin/env python3
"""
Cabin Crew Diary - safety gates before the careers feed is published (last step of every run).

Picks the candidate (AI-extended feed if the AI step succeeded, else the re-verified feed from build_careers.py),
checks it against the schema the app parses (src/careers/careersData.ts) and publishes it to careers/careers.json
ONLY if it is well-formed, non-empty and has at least 50 % of the previous listing count. Listings for airlines on the verified-defunct blocklist (defunct_airlines.json) are dropped before those checks. Otherwise the previous
feed is kept unchanged (including its verifiedOn date, so the app never claims a fresh check that did not happen).
Every run is appended to careers/runs.log (one JSON line, newest last; no secrets, no personal data).
"""
import argparse, datetime as dt, json, re, sys
from pathlib import Path
HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import defunct as DF
REGIONS = {'europe', 'middleEast', 'africa', 'asia', 'americas', 'oceania', 'global'}
POSITIONS = {'cabin', 'senior', 'vip'}
# same cabin-crew-only rule as isCabinCrewOnly() in the app
EXCLUDE = re.compile(r'\b(pilot|pilots|captain|first\s*officer|f/o|cadet|flight\s*deck|cockpit|engineer|engineering|technician|mechanic|dispatch(er)?|ground\s*(staff|handling|crew|operations)|check-?in|loadmaster|atc|air\s*traffic|talent\s*pool)\b', re.I)
INCLUDE = re.compile(r'(cabin|flight\s*attendant|purser|steward|host|crew|flugbegleit|capo\s*cabina|tcp|pnc|personelu|nawat)', re.I)
POOL = re.compile(r'expression.of.interest|\beoi\b|talent.?pool|open.?application|spontaneous|register.(your.?)?interest|general.?application|candidate.?pool', re.I)

def norm_url(u):
    """Same posting = same host+path+query; keep a hash only when it identifies a specific vacancy (Helvetic, Emirates events)."""
    from urllib.parse import urlparse
    raw = u or ''
    keep_hash = 'emiratesgroupcareers' in raw or 'helvetic' in raw
    p = urlparse(raw if keep_hash else raw.split('#')[0])
    frag = ('#' + p.fragment) if (keep_hash and p.fragment) else ''
    return (p.netloc.lower().replace('www.', '') + p.path.rstrip('/').lower() + (('?' + p.query) if p.query else '') + frag)

def drop_bad(listings):
    """Drop talent-pool / EOI postings and exact URL duplicates. AI listings are also unique by org+title+location,
    and must have cabin-crew language in the URL so a model cannot relabel an office job."""
    out, seen_u, seen_k = [], set(), set()
    for l in listings:
        blob = ' '.join([str(l.get('title','')), str(l.get('url','')), str(l.get('location',''))]).replace('-', ' ')
        if POOL.search(blob):
            continue
        if l.get('source') == 'ai':
            path = str(l.get('url','')).replace('-', ' ')
            if not re.search(r'cabin|attendant|flight attendant|steward|purser|inflight|tripulante|flugbegleit|pnc|tcp', path, re.I):
                continue
        u = norm_url(l.get('url',''))
        k = (str(l.get('org','')).split()[0].lower(), str(l.get('title','')).strip().lower(), str(l.get('location','')).strip().lower())
        if not u or u in seen_u:
            continue
        if l.get('source') == 'ai' and k in seen_k:
            continue
        seen_u.add(u)
        if l.get('source') == 'ai':
            seen_k.add(k)
        out.append(l)
    return out

def problems(feed, today):
    p = []
    if not isinstance(feed, dict): return ['not an object']
    if not isinstance(feed.get('version'), int): p.append('version')
    if not re.match(r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$', str(feed.get('generatedAt', ''))): p.append('generatedAt')
    if not re.match(r'^\d{4}-\d\d-\d\d$', str(feed.get('verifiedOn', ''))): p.append('verifiedOn')
    L = feed.get('listings')
    if not isinstance(L, list) or not L: return p + ['listings empty']
    ids = set()
    for i, l in enumerate(L):
        miss = [k for k in ('id', 'org', 'title', 'location', 'url', 'region', 'positions', 'category', 'isAcmi', 'kind', 'verified') if k not in l]
        if miss: p.append(f'listing {i} missing {miss}'); continue
        if not str(l['url']).startswith('https://'): p.append(f'listing {i} url')
        if l['region'] not in REGIONS: p.append(f'listing {i} region {l["region"]}')
        if not l['positions'] or not set(l['positions']) <= POSITIONS: p.append(f'listing {i} positions')
        if l['kind'] not in ('posting', 'event'): p.append(f'listing {i} kind')
        if not isinstance(l['isAcmi'], bool): p.append(f'listing {i} isAcmi')
        if l['id'] in ids: p.append(f'listing {i} duplicate id')
        ids.add(l['id'])
    if feed.get('count') != len(L): p.append('count mismatch')
    if feed.get('acmiCount') != sum(1 for l in L if l.get('isAcmi')): p.append('acmiCount mismatch')
    return p

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prev', required=True)
    ap.add_argument('--build', default='success')
    ap.add_argument('--ai', default='skipped')
    ap.add_argument('--event', default='manual')
    a = ap.parse_args()
    today = dt.date.today().isoformat()
    prev = json.loads(Path(a.prev).read_text(encoding='utf-8'))
    prev_n = len(prev.get('listings') or [])
    out = HERE / 'careers.json'
    rec = {'at': dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace('+00:00', 'Z'), 'event': a.event,
           'reverify': a.build, 'ai': a.ai, 'prevCount': prev_n}
    cand, reason = None, ''
    if a.build != 'success':
        reason = 'verification run failed'
    else:
        src = HERE / 'careers.ai.json'
        if a.ai == 'success' and src.exists():
            rec['candidate'] = 'reverified+ai'
        else:
            src = out; rec['candidate'] = 'reverified'
            if a.ai not in ('skipped', 'success'): rec['aiNote'] = 'AI step failed - its results were discarded'
        try:
            cand = json.loads(src.read_text(encoding='utf-8'))
        except Exception as e:
            reason = 'candidate is not valid JSON'
        if cand is not None:
            # drop anything the app would hide anyway, then recount
            cand['listings'] = drop_bad([l for l in cand.get('listings') or [] if INCLUDE.search(str(l.get('title', '')))
                                and not EXCLUDE.search(str(l.get('title', ''))) and not EXCLUDE.search(re.sub(r'[-_/]', ' ', str(l.get('url', ''))))])
            cand['listings'], dropped_defunct = DF.drop_defunct(cand['listings'])
            if dropped_defunct:
                rec['defunctDropped'] = len(dropped_defunct)
                rec['defunctIds'] = sorted({d['blocked'] for d in dropped_defunct if d.get('blocked')})
            cand['count'] = len(cand['listings']); cand['acmiCount'] = sum(1 for l in cand['listings'] if l.get('isAcmi'))
            pr = problems(cand, today)
            if pr: reason = 'schema problems: ' + '; '.join(pr[:5])
            elif cand['verifiedOn'] != today: reason = f'candidate verifiedOn {cand["verifiedOn"]} is not today'
            elif cand['count'] < 15 or cand['count'] < 0.5 * prev_n: reason = f'count {cand["count"]} below 50% of previous {prev_n}'
    if reason:
        out.write_text(json.dumps(prev, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        rec.update(result='kept-previous', reason=reason, count=prev_n, verifiedOn=prev.get('verifiedOn'))
    else:
        cand['note'] = ('Only currently open cabin crew postings and upcoming recruitment events, each verified on verifiedOn. '
                        'Re-verified automatically three times a day; new openings found daily with the help of an open-source language model on a server. '
                        'No pilot, ground or engineering roles. No generic careers portals.')
        out.write_text(json.dumps(cand, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        rec.update(result='published', count=cand['count'], acmiCount=cand['acmiCount'], verifiedOn=cand['verifiedOn'],
                   aiAdded=sum(1 for l in cand['listings'] if l.get('source') == 'ai'))
    rep = HERE / 'ai_report.json'
    if rep.exists() and a.ai != 'skipped':
        try:
            r = json.loads(rep.read_text(encoding='utf-8'))
            rec['aiPagesRead'] = sum(1 for s in r['sources'] if s.get('read'))
            rec['aiNewFound'] = len(r.get('added', []))
            rec['aiUnreadable'] = sorted({s['org'] for s in r['sources'] if not s.get('read')})
            rec['aiSeconds'] = r.get('seconds')
        except Exception:
            pass
    logf = HERE / 'runs.log'
    lines = logf.read_text(encoding='utf-8').splitlines() if logf.exists() else []
    lines = (lines + [json.dumps(rec, ensure_ascii=False)])[-500:]
    logf.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps(rec, ensure_ascii=False))

if __name__ == '__main__':
    main()
