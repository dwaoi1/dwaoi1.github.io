"""Score complete spellings against independent PNG glyph lattices."""

import argparse
import json
import re
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

import cv2
from artist_join import compare, key
from artist_letters import FONT, PUBLIC, glyphs
from artist_line import lattice, line_score
from build_price_data import MIN_GAP, load_decisions, load_scores, same_name, score
from cardrush_names import HERE, Listing, load_catalog


def rank(row, credits):
    scores = {}
    plausible = set()
    for stem, visual in row['scores'].items():
        text = key(credits[stem]['text'])
        similarity = SequenceMatcher(None, text, row['artist'], autojunk=False).ratio()
        if visual >= 0.88 or similarity >= 0.8 or (len(text) >= 6 and len(set(text)) <= 0.4 * len(text)):
            plausible.add(stem)
        scores[stem] = round((visual + 0.2 * similarity) / 1.2, 6)
    order = sorted(scores, key=lambda s: (-scores[s], s))
    row['ranking'] = {s: scores[s] for s in order}
    gap = scores[order[0]] - scores[order[1]] if len(order) > 1 else None
    row['margin'] = round(gap, 6) if gap is not None else None
    row['top'] = order[0] if order and gap != 0 else None
    # A rank is diagnostic. Reject cases with two plausible same-artist prints.
    row['artistPick'] = None
    if (
        row['top']
        and scores[order[0]] >= 0.9
        and (gap is None or gap >= 0.06)
        and plausible == {order[0]}
        and row['scores'][order[0]] >= 0.88
    ):
        row['artistPick'] = order[0]


def print_check(product, family, measurements, artist_pick):
    """Require independent edition and artwork evidence before accepting OCR support."""
    listing = Listing(product['model'], product['name'], product['rarity'])
    code = listing.code
    if not code or code != product['code'] or not family:
        return None, 'No exact card number'
    name = key(listing.name)
    # The catalog cannot establish extra finishes, event logos or error versions.
    tags = {tag.strip() for group in re.findall(r'\(([^()]*)\)', name) for tag in group.split('/')}
    rarity = key(listing.rarity)
    for tag in tags:
        if tag == 'sp' and rarity not in ('sp',) and not rarity.endswith('/sp'):
            return None, 'Unverified treatment'
        if not tag.startswith('illust') and tag not in ('未開封', 'asia', 'パラレル', 'sp'):
            return None, 'Unverified treatment'
    parallel = bool(tags & {'パラレル', 'sp'}) or rarity.endswith(('/p', '/sp'))
    eligible = []
    for c in product['candidates']:
        stem = c['stem']
        if stem.split('_')[0] != code or stem not in family or (parallel and stem == code):
            continue
        card = family[stem]
        if listing.release and listing.release != card['release']:
            continue
        if rarity.partition('/')[0] != key(card['rarity']).removesuffix('カード'):
            continue
        if same_name(listing.name, card['name']):
            eligible.append(stem)
    if not eligible:
        return None, 'No compatible edition'
    if not product['image'] or not measurements:
        return None, 'Missing artwork comparison'
    # Even an incompatible visual leader is evidence against a forced match.
    order = sorted(measurements, key=lambda s: -score(measurements[s]))
    best = order[0]
    m = measurements[best]
    if best not in eligible:
        return None, 'Artwork conflicts with edition'
    if len(order) > 1 and round(score(m) - score(measurements[order[1]]), 1) < MIN_GAP:
        return None, 'Ambiguous artwork'
    # Review thresholds are intentionally less strict than automatic pricing.
    if (score(m) < 45 or m['art'] < 35 or m['detail'] < 20 or m['patches'] < 50
            or m['frame'] < 25 or m['lower'] < 25 or m['colorError'] > 30):
        return None, 'Insufficient artwork or frame agreement'
    if artist_pick != best:
        return None, 'Artist does not uniquely support artwork'
    return best, None


def select_prints(rows, products, catalog, measurements, decisions):
    claims = defaultdict(set)
    for pid, p in products.items():
        stem = decisions.get(pid, p['match'])
        if stem:
            claims[stem, p['group']].add(pid)
    for row in rows:
        pid = row['id']
        p = products[pid]
        stem, reason = print_check(p, catalog.get(p['code']), measurements.get((p['code'], pid)), row['artistPick'])
        if pid in decisions:
            stem, reason = None, 'Manual decision'
        row['suggestion'], row['withheld'] = stem, reason
        if stem and not row['existing']:
            claims[stem, p['group']].add(pid)
    for row in rows:
        pid, stem = row['id'], row['suggestion']
        if stem and claims[stem, products[pid]['group']] - {pid}:
            row['suggestion'], row['withheld'] = None, 'Competing listing for print and edition'


def verify(job):
    stem, names, inverted, shift = job
    gray = cv2.imread(str(PUBLIC / 'images/cards' / (stem + '.png')), 0)
    if gray.shape != (838, 600):
        gray = cv2.resize(gray, (600, 838))
    strip = cv2.rotate(gray[25:215, 578:592], cv2.ROTATE_90_CLOCKWISE)
    ink, edges = lattice(strip, glyphs(FONT, 6), inverted, shift)
    return stem, {name: line_score(ink, edges, name) for name in names}


def score_images(pending, credits):
    jobs = [(s, sorted(names), credits[s]['inverted'], credits[s]['shift']) for s, names in pending.items()]
    with ProcessPoolExecutor(6) as pool:
        return dict(pool.map(verify, jobs, chunksize=16))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', type=int, choices=(8, 9, 10), default=10)
    version = parser.parse_args().version
    products = json.loads((PUBLIC / 'price_review.json').read_text(encoding='utf8'))['products']
    credits = json.loads(Path(f'temp_artist_letters_v{version}.json').read_text())
    names = json.loads(Path(f'temp_artist_names_v{version}.json').read_text())
    pending = defaultdict(set)
    rows = list(compare(products, credits))
    by_id = {p['id']: p for p in products}
    for r in rows:
        p = by_id[r['id']]
        for c in p['candidates']:
            if c['stem'].split('_')[0] == p['code']:
                pending[c['stem']].add(r['artist'])
    scores = score_images(pending, credits)
    for r in rows:
        p = by_id[r['id']]
        r['scores'] = {
            c['stem']: scores[c['stem']][r['artist']]
            for c in p['candidates']
            if c['stem'].split('_')[0] == p['code']
        }
        rank(r, credits)
    catalog = load_catalog()
    select_prints(rows, by_id, catalog, load_scores(catalog), load_decisions(HERE / 'manual_links.json'))
    Path(f'temp_artist_verify_v{version}.json').write_text(json.dumps(rows, indent=2), encoding='utf8')
    mapped = [r for r in rows if r['existing']]
    identified = {stem: (result or {}).get('artist') for stem, result in names.items()}
    distinct = {(r['existing'], r['artist']) for r in mapped}
    print(
        'Distinct PNG/name pairs:',
        len(distinct),
        'spelling agrees:',
        sum(identified[s] == artist for s, artist in distinct),
    )
    print(
        'Both spelling and print agree:',
        sum(identified[r['existing']] == r['artist'] and r['top'] == r['existing'] for r in mapped),
        '/',
        len(mapped),
    )
    for field in ('top', 'suggestion'):
        correct = sum(r[field] == r['existing'] for r in mapped)
        print(
            field,
            'agree:',
            correct,
            '/',
            len(mapped),
            'disagree:',
            sum(bool(r[field]) for r in mapped) - correct,
        )
    print('Unmapped suggestions:', sum(bool(r['suggestion']) for r in rows if not r['existing']))
