"""Score complete spellings against independent PNG glyph lattices."""

import argparse
import json
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from difflib import SequenceMatcher
from pathlib import Path

import cv2
from artist_join import compare, key
from artist_letters import FONT, PUBLIC, glyphs
from artist_line import lattice, line_score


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
    row['suggestion'] = None
    if (
        row['top']
        and scores[order[0]] >= 0.9
        and (gap is None or gap >= 0.06)
        and plausible == {order[0]}
        and row['scores'][order[0]] >= 0.88
    ):
        row['suggestion'] = order[0]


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
