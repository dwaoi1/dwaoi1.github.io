#!/usr/bin/env python3
"""Resolve Cardrush products to official filename stems, then price only those links."""

import json
from collections import Counter, defaultdict

from cardrush_names import (EVIDENCE, HERE, IMAGES, PHOTO_ROOT, PUBLIC, VERSION, digest,
                            load_catalog, load_products, name_key, normalize, price_group,
                            read_json, write_outputs)

# Similarities on a 0..100 scale, not probabilities. The illustration and its
# high-frequency detail must agree independently of the common card template.
MIN_SCORE = 58
MIN_GAP = 12


def score(metrics):
    return round(.35 * metrics['art'] + .20 * metrics['detail'] + .25 * metrics['patches'] +
                 .15 * metrics['frame'] + .05 * metrics['lower'], 1)


def load_scores(catalog):
    evidence = read_json(EVIDENCE)
    if evidence['version'] != VERSION:
        raise ValueError('Artwork comparison changed. Run remap_prices.py --fetch.')
    scores = {}
    for code, family in evidence['families'].items():
        hashes = {stem: digest((IMAGES / f'{stem}.png').read_bytes())
                  for stem in catalog.get(code, {})}
        if family['prints'] != hashes:
            raise ValueError(f'Official images changed for {code}. Run remap_prices.py --fetch.')
        for key, photo in family['photos'].items():
            if photo['scores'].keys() != hashes.keys():
                raise ValueError(f'Incomplete candidate measurements for {key}')
            scores[code, key] = photo['scores']
    return scores


def same_name(listing, official):
    # Parse annotations only after checking the entire official name. In
    # particular Mr.3(ギャルディーノ) can also appear as Mr.3 ギャルディーノ.
    label = name_key(listing)
    name = name_key(official)
    # Treatments can also precede the name, e.g. (鉛筆マークあり)ルフィ.
    if label.startswith('(') and ')' in label and not name.startswith('('):
        label = label.partition(')')[2]
    for alias in (name, name.replace('(', '').replace(')', '')):
        if alias and (label == alias or (label.startswith(alias + '(') and label.endswith(')'))):
            return True
    return False


def check_match(product, candidates, family, measurements):
    if not product.listing.code:
        return 'No recognized model number'
    if not candidates:
        return 'Model absent from the official catalog'
    if not measurements:
        return 'No product image comparison'
    best = candidates[0]
    stem = best['stem']
    metrics = measurements[stem]
    if (best['score'] < MIN_SCORE or metrics['art'] < 45 or
            metrics['detail'] < 30 or metrics['patches'] < 65):
        return 'Weak illustration match'
    if len(candidates) > 1 and round(best['score'] - candidates[1]['score'], 1) < MIN_GAP:
        return 'Similar official prints'
    if metrics['frame'] < 35 or metrics['lower'] < 30 or metrics['colorError'] > 25:
        return 'Frame, lower panel or colors differ'
    for label in sorted(product.aliases):
        if not same_name(label.name, family[stem]['name']):
            return 'Name differs from the official print'
        if label.release and label.release != best['release']:
            return 'Release differs or is unavailable'
        rarity = normalize(label.rarity)
        if rarity.partition('/')[0] != best['rarity'].removesuffix('カード'):
            return 'Rarity differs from the official print'
        if stem == label.code and (rarity.endswith(('/P', '/SP')) or
                                   any(t in label.name.lower() for t in
                                       ('パラレル', 'フルアート', 'foil', '★有', 'judge'))):
            return 'Special treatment resembles the base print'
    return None


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'Duplicate manual decision key: {key}')
        result[key] = value
    return result


def load_decisions(path):
    manual = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_keys)
    if not isinstance(manual, dict) or set(manual) != {'links'} or not isinstance(manual['links'], dict):
        raise ValueError('Expected manual_links.json with a links object')
    return manual['links']


def resolve(products, catalog, scores, decisions):
    unknown = decisions.keys() - products.keys()
    if unknown:
        raise ValueError(f'Unknown product IDs in manual_links.json: {sorted(unknown)}')
    rows = []
    claims = defaultdict(list)
    for key, product in sorted(products.items()):
        listing = product.listing
        code = listing.code
        identity = {(label.code, price_group(label.name)) for label in product.aliases}
        family = catalog.get(code, {}) if len(identity) == 1 else {}
        measurements = scores.get((code, key), {}) if family else {}
        candidates = [
            dict(stem=stem, rarity=card['rarity'], release=card['release'],
                 score=score(measurements[stem]) if measurements else None)
            for stem, card in sorted(family.items())
        ]
        candidates.sort(key=lambda c: -(c['score'] or 0))
        match = None
        if key in decisions:
            match = decisions[key]
            if match is not None and (not isinstance(match, str) or match not in family):
                raise ValueError(f'Invalid official print for product {key}: {match!r}')
            reason = 'Human selection' if match else 'Human exclusion'
        elif len(identity) != 1:
            reason = 'Inconsistent model or edition across snapshots'
        else:
            reason = check_match(product, candidates, family, measurements)
            if reason is None:
                match = candidates[0]['stem']
                reason = 'Artwork and metadata agree'
        image = f'{PHOTO_ROOT}{key}.webp' if key.isdecimal() else ''
        row = dict(id=key, code=code, model=listing.model, name=listing.name,
                   rarity=listing.rarity, image=image, reason=reason, match=match,
                   group=price_group(listing.name), candidates=candidates)
        rows.append(row)
        if match:
            claims[match, row['group']].append(row)

    # Different treatments of the same drawing (foil, logos, etc.) can compete
    # for one slot. Never pool such offers by accident or use price to pick one.
    for competing in claims.values():
        if len(competing) > 1:
            for row in competing:
                if row['id'] not in decisions:
                    row.update(match=None, reason='Multiple products claim this print and edition')
    rows.sort(key=lambda row: (not row['image'], row['code'], row['id']))
    return rows


def price_range(values):
    return dict(minPrice=min(values, default=None), maxPrice=max(values, default=None),
                count=len(values))


def compile_history(products, rows):
    prices = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    images = {}
    for row in rows:
        stem = row['match']
        if not stem:
            continue
        if row['image'] and (stem not in images or row['group'] == 'base'):
            images[stem] = row['image']
        for day, amount in products[row['id']].prices:
            prices[stem][day][row['group']].append(amount)
    history = {}
    for stem, days in sorted(prices.items()):
        points = []
        for day, groups in sorted(days.items()):
            point = dict(date=day, **price_range(groups.get('base', [])))
            for group, values in sorted(groups.items()):
                if group != 'base':
                    point[group] = price_range(values)
            points.append(point)
        history[stem] = dict(history=points, cardrushImage=images.get(stem, ''))
    return history


def main():
    catalog = load_catalog()
    decisions = load_decisions(HERE / 'manual_links.json')
    products = load_products(preserved=decisions)
    scores = load_scores(catalog)
    rows = resolve(products, catalog, scores, decisions)
    history = compile_history(products, rows)
    reasons = Counter(row['reason'] for row in rows)
    counts = dict(products=len(rows), mapped=sum(bool(row['match']) for row in rows),
                  pricedPrints=len(history),
                  matchedRows=sum(len(products[r['id']].prices) for r in rows if r['match']),
                  totalRows=sum(len(p.prices) for p in products.values()), reasons=dict(reasons))
    review = dict(summary=counts, products=rows, decisions=decisions)
    write_outputs({PUBLIC / 'price_review.json': review,
                   PUBLIC / 'cardrush_price_history.json': history})
    print(json.dumps(counts, indent=2))


if __name__ == '__main__':
    main()
