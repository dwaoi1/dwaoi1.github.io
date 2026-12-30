"""Build a local review queue from V10 reports without changing OCR or price data."""

import base64
import json
import re
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np
from artist_join import key
from artist_letters import FONT, PUBLIC, decode, enclosed_ink, glyphs
from artist_line import read_line

ROOT = PUBLIC.parents[1]


def preview(stem, read):
    gray = cv2.imread(str(PUBLIC / 'images/cards' / f'{stem}.png'), 0)
    if gray.shape != (838, 600):
        gray = cv2.resize(gray, (600, 838))
    strip = cv2.rotate(gray[20:405, 573:597], cv2.ROTATE_90_CLOCKWISE)
    result = {'strip': base64.b64encode(cv2.imencode('.png', strip)[1]).decode()}
    if re.search(r'(?i)[lij]ayout\b', read['raw']):
        result['line'] = extended_line(gray, read)
    return result


def extended_line(gray, read):
    """Keep both names when layout follows a longer animation credit."""
    strip = cv2.rotate(gray[25:395, 578:592], cv2.ROTATE_90_CLOCKWISE)
    ink = enclosed_ink(255 - strip if read['inverted'] else strip, 6)
    ink = np.roll(ink, read['shift'], axis=0)
    ink[:3] = 0
    ink[12:] = 0
    groups = glyphs(FONT, 6)
    run = decode(ink, groups, 6, endpoints=[395 - y for y in (89, 72, 32)])
    run.update(inverted=read['inverted'], shift=read['shift'])
    raw = read_line(strip, groups, run)['raw']
    return re.sub(r'(?i)\s+[lij]ayout\s+', ' · Layout: ', raw)


def queue(rows, credits, images):
    names = {}
    prints = []
    for row in rows:
        stem = row['existing']
        if not stem:
            continue
        listing = row['id']
        read = credits[stem]
        label = row['artist']
        if key(read['text']) != key(label) or read['fit'] < 2:
            item = names.setdefault(
                stem,
                {
                    'stem': stem,
                    'text': read['text'],
                    'lowConfidence': read['fit'] < 2,
                    'labels': [],
                    'listings': [],
                },
            )
            if label not in item['labels']:
                item['labels'].append(label)
            item['listings'].append(listing)
        if row['top'] != stem:
            prints.append(
                {
                    'stem': stem,
                    'id': listing,
                    'image': images[listing],
                    'top': row['suggestion'],
                    'label': label,
                }
            )
    return {'credit': list(names.values()), 'print': prints}


def packaging_key(product):
    """Remove only a standalone unopened tag, retaining all other edition metadata."""
    name = key(product['name'])
    name = re.sub(r'(?<=[(/])未開封/', '', name)
    name = name.replace('/未開封)', ')').replace('(未開封)', '')
    return product['code'], product['model'], product['rarity'], name


def suggestions(rows, credits, products, decisions, reviews=None):
    """Share a review only when packaging is the sole difference and the PNG agrees."""
    by_id = {p['id']: p for p in products}
    opened = defaultdict(list)
    for product in products:
        if product['group'] in ('base', 'asia'):
            opened[packaging_key(product)].append(product)
    mapped = {p['match'] for p in products if p['match']}
    pending = []
    for row in rows:
        stem = row['suggestion']
        review = (reviews or {}).get(row['id'])
        if review and review['proposed'] == row.get('artistPick'):
            stem = review['proposed']
        else:
            review = None
        if row['existing'] or not stem or row['id'] in decisions:
            continue
        product = by_id[row['id']]
        pending.append({
            'id': row['id'], 'stem': stem, 'name': product['name'], 'image': product['image'],
            'label': row['artist'], 'ocr': credits[stem]['text'], 'reason': row['reason'],
            'group': product['group'],
            'review': review, 'withheld': row.get('withheld'),
            'alreadyLinked': stem in mapped,
        })
    candidates = {item['id']: item for item in pending if not item['withheld']}
    for item in pending:
        if item['review'] or item['group'] not in ('sealed', 'sealedAsia'):
            continue
        matches = opened[packaging_key(by_id[item['id']])]
        if len(matches) != 1:
            continue
        other = matches[0]
        if other['group'] != ('asia' if item['group'] == 'sealedAsia' else 'base'):
            continue
        other_id = other['id']
        if decisions.get(other_id, other['match']) == item['stem']:
            item['linkedTo'] = other_id
        elif other_id in candidates and candidates[other_id]['stem'] == item['stem']:
            item['pairedWith'] = other_id
    return pending


if __name__ == '__main__':
    rows = json.loads((ROOT / 'temp_artist_verify_v10.json').read_text())
    credits = json.loads((ROOT / 'temp_artist_letters_v10.json').read_text())
    products = json.loads((PUBLIC / 'price_review.json').read_text(encoding='utf8'))['products']
    data = queue(rows, credits, {p['id']: p['image'] for p in products})
    decisions = json.loads(Path(__file__).with_name('manual_links.json').read_text(encoding='utf8'))
    reviews = json.loads(Path(__file__).with_name('artist_review_decisions.json').read_text(encoding='utf8'))
    data['suggestion'] = suggestions(rows, credits, products, decisions['links'], reviews['suggestion'])
    for item in data['credit']:
        item.update(preview(item['stem'], credits[item['stem']]))
        review = reviews['credit'].get(item['stem'])
        if review and review['original'] == item['text']:
            item['review'] = review
    for item in data['print']:
        review = reviews['print'].get(item['id'])
        if review and review['original'] == item['stem']:
            item['review'] = review
    template = Path(__file__).with_suffix('.html').read_text(encoding='utf8')
    page = template.replace('/*QUEUE*/', json.dumps(data).replace('<', r'\u003c'))
    (ROOT / 'temp_artist_review.html').write_text(page, encoding='utf8')
