"""Compare previously decoded credits to CardRush. Never edit price mappings."""

import argparse
import json
import re
import unicodedata
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path


def key(text):
    return ' '.join(unicodedata.normalize('NFKC', text).casefold().split())


def identify(credit, tokens):
    """Compare an already finished read with all current listing spellings."""
    text = key(credit['text'])
    if credit['fit'] < 2 or len(text) < 3:
        return None
    scores = sorted(
        ((SequenceMatcher(None, text, name, autojunk=False).ratio(), name) for name in tokens), reverse=True
    )
    if not scores:
        return None
    score, name = scores[0]
    margin = score - (scores[1][0] if len(scores) > 1 else 0.0)
    return {
        'artist': name if score >= 0.75 and margin >= 0.10 else None,
        'closest': name,
        'score': round(score, 5),
        'margin': round(margin, 5),
    }


def supported(text, name, scores):
    """Allow more raster error for punctuation, which can occupy a single pixel."""
    tolerance = 0.06 if re.search(r'[^\w ]', text + name) else 0.02
    return scores[name] + tolerance >= scores[text]


def match_names(rows, credits, verify_pixels=False):
    # No card number, existing mapping or family filter in name recognition.
    tokens = sorted({r['artist'] for r in rows})
    names = {stem: identify(read, tokens) for stem, read in credits.items()}
    if verify_pixels:
        from artist_verify import score_images

        # Remove the expected token only for the separate missing-name control.
        controls = {(r['existing'], r['artist']) for r in rows if r['existing']}
        missing = {(s, k): identify(credits[s], set(tokens) - {k}) for s, k in controls}
        trials = list(names.items()) + [(s, result) for (s, _), result in missing.items()]
        trials = [(s, z) for s, z in trials if z and z['artist'] and z['score'] < 1]
        pending = {}
        for stem, result in trials:
            pending.setdefault(stem, set()).update((key(credits[stem]['text']), result['closest']))
        scores = score_images(pending, credits)
        for stem, result in trials:
            text, name = key(credits[stem]['text']), result['closest']
            result['visual'] = scores[stem][name]
            result['decoded_visual'] = scores[stem][text]
            if not supported(text, name, scores[stem]):
                result['artist'] = None
        print(
            'Accepted with expected spelling removed:',
            sum(
                bool((missing[r['existing'], r['artist']] or {}).get('artist')) for r in rows if r['existing']
            ),
        )
    matches = [((names[r['existing']] or {}).get('artist'), r['artist']) for r in rows if r['existing']]
    print(
        'CardRush spellings:',
        len(tokens),
        'agree:',
        sum(a == b for a, b in matches),
        '/',
        len(matches),
        'disagree:',
        sum(a is not None and a != b for a, b in matches),
        'abstain:',
        sum(a is None for a, b in matches),
    )
    return names


def compare(products, credits):
    for product in products:
        name = key(product['name'])
        if re.search(r'ドン!*カード', name):
            continue
        tokens = re.findall(r'illust\s*:?\s*([^)/]+)', name)
        if len(tokens) != 1 or not tokens[0].strip():
            continue
        artist = tokens[0].strip()
        hits = []
        for candidate in product['candidates']:
            stem = candidate['stem']
            if stem.split('_')[0] != product['code']:
                continue
            credit = credits.get(stem)
            if credit and credit['fit'] >= 2 and key(credit['text']) == artist:
                hits.append(stem)
        yield {
            'id': product['id'],
            'model': product['model'],
            'artist': artist,
            'existing': product['match'],
            'hits': hits,
            'reason': product['reason'],
        }


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', type=int, choices=range(1, 11), default=10)
    version = parser.parse_args().version
    suffix = '' if version == 1 else f'_v{version}'
    public = Path(__file__).resolve().parents[1] / 'one_piece_app/public'
    products = json.loads((public / 'price_review.json').read_text(encoding='utf8'))['products']
    credits = json.loads(Path(f'temp_artist_letters{suffix}.json').read_text(encoding='utf8'))
    rows = list(compare(products, credits))
    if version >= 8:
        names = match_names(rows, credits, verify_pixels=version >= 9)
        Path(f'temp_artist_names{suffix}.json').write_text(json.dumps(names, indent=2), encoding='utf8')
    Path(f'temp_artist_join{suffix}.json').write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf8'
    )
    mapped = [r for r in rows if r['existing']]
    print(
        'Read',
        len(credits),
        'images; existing stem agrees:',
        sum(r['existing'] in r['hits'] for r in mapped),
        '/',
        len(mapped),
    )
    print(
        'Unmapped products by number of exact hits:',
        Counter(len(r['hits']) for r in rows if not r['existing']),
    )
