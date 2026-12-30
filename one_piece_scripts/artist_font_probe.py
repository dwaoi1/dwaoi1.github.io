#!/usr/bin/env python3
"""Probe: locate and fit the illustrator-credit text on official card PNGs.

Phases:
  localize  where is the credit (slot/orientation/presence) — placeholder font
  fit/fit2/fit3  SUPERSEDED diagnostics (their labels/objectives were flawed;
            kept for the record, do not build on them)
  verify    font+size fit against eyeball-verified printed credits — the
            valid result: Yu Gothic Medium @10px on the 600x838 canvas,
            credit in the top segment of the right-edge vertical line.

Ground truth for localize uses base-art CardRush listings carrying an
`illust:NAME` token.  NOTE: those tokens name special/parallel prints,
not the base print (verified by eye on 18 cards: 16/16 mismatch), so
localize's "ground truth" was unusable as labels — only its position
statistics are meaningful.  verify_phase uses directly-read credits.

Deterministic throughout: fixed candidate fonts, fixed grids, no ML.
Usage: python one_piece_scripts/artist_font_probe.py --phase localize|verify
Candidate fonts beyond the system set live in .fonts/ (gitignored;
downloaded from the google/fonts GitHub repo).
"""

import argparse
import collections
import glob
import json
import os
import random
import re
import statistics
import sys
import unicodedata

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
CARDS_JSON = os.path.join(SCRIPT_DIR, 'one_piece_cards.json')
PRICE_DIR = os.path.join(SCRIPT_DIR, 'cardrush_buying_prices')
IMAGES = os.path.join(REPO_ROOT, 'one_piece_app', 'public', 'images', 'cards')
OUT_JSON = os.path.join(SCRIPT_DIR, 'artist_probe_results.json')

VARIANT_WORDS = ('パラレル', '漫画', '金文字', 'SP', 'シリアル', '白黒版', 'カラー版',
                 'フルアート', 'アニメ', '未開封', '開封', '英語版', '中国版', 'Asia', 'ASIA')

SYSTEM_FONTS = [
    ('YuGothicR', r'C:\Windows\Fonts\yugothr.ttc'),
    ('YuGothicM', r'C:\Windows\Fonts\yugothm.ttc'),
    ('YuGothicB', r'C:\Windows\Fonts\yugothb.ttc'),
    ('Meiryo', r'C:\Windows\Fonts\meiryo.ttc'),
    ('MSGothic', r'C:\Windows\Fonts\msgothic.ttc'),
    ('BIZUDGothicR', r'C:\Windows\Fonts\biz-udgothicr.ttc'),
    ('BIZUDGothicB', r'C:\Windows\Fonts\biz-udgothicb.ttc'),
    ('NotoSansJPVF', r'C:\Windows\Fonts\notosansjp-vf.ttf'),
    ('Arial', r'C:\Windows\Fonts\arial.ttf'),
]


def normalize(s):
    return unicodedata.normalize('NFKC', s).strip()


def name_key(s):
    return re.sub(r'[\s“”"‘’\'「」『』]', '', normalize(s))


def split_name(name):
    depth = 0
    start = None
    for i, ch in enumerate(name):
        if ch in '(（':
            if depth == 0:
                start = i
            depth += 1
        elif ch in ')）':
            depth -= 1
            if depth == 0 and start is not None:
                return name[:start].strip(), name[start + 1:i].strip()
    return name.strip(), ''


def load_official():
    cards = json.load(open(CARDS_JSON, encoding='utf-8'))
    off = {}
    for c in cards:
        m = re.search(r'/([A-Z]+\d*-\d{3})(?:_p(\d+))?\.png', c.get('Picture', ''))
        if not m or m.group(2):
            continue
        base = m.group(1)
        if base not in off:
            off[base] = {'name': c.get('Character', ''), 'rarity': c.get('Rarity', '')}
    return off


def find_snapshot():
    files = sorted(glob.glob(os.path.join(PRICE_DIR, '*', '*.json')))
    for path in reversed(files):
        try:
            data = json.load(open(path, encoding='utf-8'))
        except (json.JSONDecodeError, OSError):
            continue
        if len(data) > 2000:
            return path, data
    raise SystemExit('no full snapshot found')


def build_pairs(entries, off):
    """stem -> artist token for base-clean, name-matched, illust-carrying listings."""
    by_stem = collections.defaultdict(set)
    for e in entries:
        raw = e.get('model_number', '')
        m = re.match(r'^([A-Z]{2,3}\d{2}-\d{3}|[A-Z]-\d{3})', raw)
        if not m:
            continue
        stem = m.group(1)
        rec = off.get(stem)
        if not rec:
            continue
        prefix, ann = split_name(e.get('name', ''))
        if name_key(prefix) != name_key(rec['name']):
            continue
        if any(w in ann for w in VARIANT_WORDS):
            continue
        parts = [p.strip() for p in re.split(r'[/／]', ann) if p.strip()]
        illusts = [p[7:].strip() for p in parts if p.lower().startswith('illust:')]
        if len(illusts) != 1:
            continue
        rar = (e.get('rarity') or '').split('/')[0]
        if rar != rec['rarity']:
            continue
        img = os.path.join(IMAGES, stem + '.png')
        if os.path.isfile(img):
            by_stem[stem].add(illusts[0])
    pairs = {s: next(iter(t)) for s, t in by_stem.items() if len(t) == 1}
    return pairs


_font_cache = {}


def get_font(path, size):
    key = (path, size)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(path, size)
    return _font_cache[key]


def render_text(text, font_path, size, tracking=0.0, supersample=4):
    """Render text white-on-black with per-char tracking; return trimmed float32 array."""
    scale = supersample
    font = get_font(font_path, int(round(size * scale)))
    probe = Image.new('L', (8, 8), 0)
    d = ImageDraw.Draw(probe)
    w = 0.0
    for ch in text:
        w += d.textlength(ch, font=font) + tracking * scale
    h = int(size * scale * 1.6) + 8
    img = Image.new('L', (max(4, int(w) + 8), h), 0)
    d = ImageDraw.Draw(img)
    x = 4.0
    for ch in text:
        d.text((x, 2), ch, font=font, fill=255)
        x += d.textlength(ch, font=font) + tracking * scale
    arr = np.asarray(img)
    if scale > 1:
        arr = cv2.resize(arr, None, fx=1.0 / scale, fy=1.0 / scale,
                         interpolation=cv2.INTER_AREA)
    ys, xs = np.nonzero(arr > 32)
    if len(xs) == 0:
        return None
    return arr[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)


def best_match(crop_gray, template):
    """Max normalized correlation of template in crop, trying both polarities."""
    if template is None or crop_gray.shape[0] < template.shape[0] or crop_gray.shape[1] < template.shape[1]:
        return -1.0, (0, 0)
    best = (-1.0, (0, 0))
    for img_ in (crop_gray, 255.0 - crop_gray):
        res = cv2.matchTemplate(img_, template, cv2.TM_CCOEFF_NORMED)
        _mn, mx, _loc, loc = cv2.minMaxLoc(res)
        if mx > best[0]:
            best = (float(mx), loc)
    return best


def orient(template, mode):
    if mode == 'h':
        return template
    if mode == 'v_btt':   # text runs bottom-to-top (rotate reading 90 CW)
        return np.rot90(template, k=1)
    if mode == 'v_ttb':   # text runs top-to-bottom
        return np.rot90(template, k=-1)
    raise ValueError(mode)


def localize(pairs, limit):
    stems = sorted(pairs)
    random.Random(42).shuffle(stems)
    stems = stems[:limit]
    placeholder = r'C:\Windows\Fonts\yugothr.ttc'
    rows = []
    for stem in stems:
        artist = pairs[stem]
        img = cv2.imread(os.path.join(IMAGES, stem + '.png'), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        h, w = img.shape
        gray = img.astype(np.float32)
        variants = [artist]
        if re.fullmatch(r'[ -~]+', artist):
            variants.append(artist.upper())
        right = gray[:, int(w * 0.85):]
        bottom = gray[int(h * 0.86):, :]
        best = None
        for text in variants:
            for size in range(7, 17):
                tpl0 = render_text(text, placeholder, size)
                if tpl0 is None:
                    continue
                for mode in ('h', 'v_btt', 'v_ttb'):
                    tpl = orient(tpl0, mode)
                    crop, region = (right if mode != 'h' else bottom), ('right' if mode != 'h' else 'bottom')
                    if mode == 'h':
                        score, loc = best_match(crop, tpl)
                        xy = (loc[0], int(h * 0.86) + loc[1])
                    else:
                        score, loc = best_match(crop, tpl)
                        xy = (int(w * 0.85) + loc[0], loc[1])
                    if best is None or score > best['score']:
                        best = {'score': score, 'x': xy[0] / w, 'y': xy[1] / h,
                                'size': size, 'mode': mode, 'region': region,
                                'case': 'upper' if text == artist.upper() and text != artist else 'asis'}
        if best:
            best['stem'] = stem
            best['artist'] = artist
            rows.append(best)

    def frac(thr):
        return sum(1 for r in rows if r['score'] >= thr) / max(1, len(rows))

    print(f'localized {len(rows)} pairs; hit rates: >=0.4: {frac(0.4):.2%}, '
          f'>=0.6: {frac(0.6):.2%}, >=0.75: {frac(0.75):.2%}')
    by_mode = collections.Counter(r['mode'] for r in rows if r['score'] >= 0.6)
    print('modes @>=0.6:', dict(by_mode))
    hits = [r for r in rows if r['score'] >= 0.6]
    if hits:
        for mode in ('h', 'v_btt', 'v_ttb'):
            sub = [r for r in hits if r['mode'] == mode]
            if sub:
                print(f"  {mode}: median x={statistics.median(r['x'] for r in sub):.3f} "
                      f"y={statistics.median(r['y'] for r in sub):.3f} "
                      f"size={statistics.median(r['size'] for r in sub)} n={len(sub)}")
    return rows


def build_family_tokens(entries):
    """stem -> set of illust tokens across ALL its listings (base + variants)."""
    fam = collections.defaultdict(set)
    for e in entries:
        m = re.match(r'^([A-Z]{2,3}\d{2}-\d{3}|[A-Z]-\d{3})', e.get('model_number', ''))
        if not m:
            continue
        for mm in re.finditer(r'illust:([^/)]+)', e.get('name', '')):
            fam[m.group(1)].add(mm.group(1).strip())
    return fam


def score_at(gray, text, font_path, size, tracking, mode, region):
    tpl0 = render_text(text, font_path, size, tracking)
    if tpl0 is None:
        return -1.0
    tpl = orient(tpl0, mode)
    h, w = gray.shape
    crop = gray[:, int(w * 0.85):] if region == 'right' else gray[int(h * 0.86):, :]
    score, _loc = best_match(crop, tpl)
    return score


def fit_phase(pairs, entries):
    prev = json.load(open(OUT_JSON, encoding='utf-8'))
    rows = prev['rows']
    train = [r for r in rows if r['score'] >= 0.55]
    print(f'train pairs (localize >=0.55): {len(train)}')
    if len(train) < 10:
        raise SystemExit('too few train pairs; run localize with a bigger limit first')

    grays = {}
    def gray_of(stem):
        if stem not in grays:
            img = cv2.imread(os.path.join(IMAGES, stem + '.png'), cv2.IMREAD_GRAYSCALE)
            grays[stem] = img.astype(np.float32) if img is not None else None
        return grays[stem]

    sizes = [6.0 + 0.5 * i for i in range(17)]  # 6.0 .. 14.0
    results = []
    for font_name, font_path in SYSTEM_FONTS:
        if not os.path.isfile(font_path):
            print(f'  skip missing font {font_name}')
            continue
        for case in ('asis', 'upper'):
            for tracking in (0.0, 1.0):
                for size in sizes:
                    scores = []
                    for r in train:
                        g = gray_of(r['stem'])
                        if g is None:
                            continue
                        text = r['artist'] if case == 'asis' else r['artist'].upper()
                        scores.append(score_at(g, text, font_path, size, tracking, 'v_btt', 'right'))
                    if scores:
                        results.append({
                            'font': font_name, 'path': font_path, 'size': size,
                            'tracking': tracking, 'case': case,
                            'median': statistics.median(scores),
                            'mean': statistics.mean(scores), 'n': len(scores),
                        })
        results.sort(key=lambda c: -c['median'])
        print(f'  {font_name}: best median so far {results[0]["median"]:.3f} '
              f'({results[0]["font"]} size={results[0]["size"]} track={results[0]["tracking"]} case={results[0]["case"]})')

    results.sort(key=lambda c: -c['median'])
    print('\nTop-8 configs (v_btt, right strip):')
    for c in results[:8]:
        print(f"  {c['font']:14s} size={c['size']:5.1f} track={c['tracking']} case={c['case']:5s} "
              f"median={c['median']:.3f} mean={c['mean']:.3f} n={c['n']}")

    # control: garbage string of similar length under the winning config
    top = results[0]
    ctrl = []
    for r in train:
        g = gray_of(r['stem'])
        fake = 'ZQX' * max(1, len(r['artist']) // 3 + 1)
        text = fake if top['case'] == 'asis' else fake.upper()
        ctrl.append(score_at(g, text, top['path'], top['size'], top['tracking'], 'v_btt', 'right'))
    print(f"control fake-name median under winner: {statistics.median(ctrl):.3f} (n={len(ctrl)})")

    # hold-out discrimination: family candidates, true artist must rank first
    train_stems = {r['stem'] for r in train}
    fam = build_family_tokens(entries)
    holdout = [s for s in sorted(pairs) if s not in train_stems]
    random.Random(7).shuffle(holdout)
    holdout = holdout[:80]
    res = {'correct': 0, 'tried': 0, 'margins': [], 'true_scores': []}
    for stem in holdout:
        cands = sorted(fam.get(stem, set()))
        true_tok = pairs[stem]
        if true_tok not in cands or len(cands) < 2:
            continue
        g = gray_of(stem)
        if g is None:
            continue
        scored = []
        for cand in cands:
            text = cand if top['case'] == 'asis' else cand.upper()
            scored.append((score_at(g, text, top['path'], top['size'], top['tracking'], 'v_btt', 'right'), cand))
        scored.sort(reverse=True)
        res['tried'] += 1
        if scored[0][1] == true_tok:
            res['correct'] += 1
        ts = dict((c, s) for s, c in scored)[true_tok]
        res['true_scores'].append(ts)
        others = [s for s, c in scored if c != true_tok]
        if others:
            res['margins'].append(ts - max(others))
    print(f"hold-out discrimination: {res['correct']}/{res['tried']} correct "
          f"top1 = {res['correct'] / max(1, res['tried']):.1%}")
    if res['margins']:
        print(f"  true-artist margin: median {statistics.median(res['margins']):.3f}, "
              f"min {min(res['margins']):.3f}")
    if res['true_scores']:
        print(f"  true-artist score: median {statistics.median(res['true_scores']):.3f}")

    out = dict(prev)
    out['fit'] = {
        'top_configs': results[:8],
        'control_median': statistics.median(ctrl),
        'holdout': res,
    }
    with open(OUT_JSON, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f'wrote {OUT_JSON}')
    return out


def score_region(gray, text, font_path, size, tracking, region):
    tpl0 = render_text(text, font_path, size, tracking)
    if tpl0 is None:
        return -1.0
    tpl = orient(tpl0, 'v_btt')
    h, w = gray.shape
    if region == 'right_top':
        crop = gray[:int(h * 0.5), int(w * 0.85):]
    else:
        crop = gray[:, int(w * 0.85):]
    score, _loc = best_match(crop, tpl)
    return score


def sweep(pairs_subset, grays, configs, region='right'):
    scored = []
    for font_name, font_path, size, tracking in configs:
        scores = []
        for stem, artist in pairs_subset:
            g = grays.get(stem)
            if g is None:
                continue
            scores.append(score_region(g, artist, font_path, size, tracking, region))
        if scores:
            scored.append({'font': font_name, 'path': font_path, 'size': size,
                           'tracking': tracking, 'region': region,
                           'median': statistics.median(scores),
                           'mean': statistics.mean(scores), 'n': len(scores)})
    scored.sort(key=lambda c: -c['median'])
    return scored


def fit2_phase(pairs, entries):
    prev = json.load(open(OUT_JSON, encoding='utf-8'))
    train0 = [(r['stem'], r['artist']) for r in prev['rows'] if r['score'] >= 0.6]
    print(f'round-0 train (localize>=0.6): {len(train0)}')

    grays = {}
    def gray_of(stem):
        if stem not in grays:
            img = cv2.imread(os.path.join(IMAGES, stem + '.png'), cv2.IMREAD_GRAYSCALE)
            grays[stem] = img.astype(np.float32) if img is not None else None
        return grays[stem]
    for stem, _a in list(pairs.items()):
        gray_of(stem)
    grays = {s: g for s, g in grays.items() if g is not None}
    print(f'loaded {len(grays)} card grayscales')

    pool = [(n, p) for n, p in SYSTEM_FONTS if os.path.isfile(p)]
    dl = os.path.join(SCRIPT_DIR, '.fonts')
    for name, fn in [('MPLUSRounded1cR', 'MPLUSRounded1c-Regular.ttf'),
                     ('MPLUSRounded1cM', 'MPLUSRounded1c-Medium.ttf'),
                     ('ZenKakuGothicNew', 'ZenKakuGothicNew-Regular.ttf'),
                     ('NotoSansJPdl', 'NotoSansJP-Regular.ttf')]:
        p = os.path.join(dl, fn)
        if os.path.isfile(p):
            pool.append((name, p))
    print(f'font pool: {len(pool)}')

    sizes_coarse = [5.0 + 0.5 * i for i in range(17)]
    configs = [(n, p, s, 0.0) for n, p in pool for s in sizes_coarse]
    coarse = sweep(train0, grays, configs)
    print('coarse top-5:')
    for c in coarse[:5]:
        print(f"  {c['font']:16s} size={c['size']:5.1f} med={c['median']:.3f}")

    # rescore ALL pairs with top-3; round-1 train = strong scorers
    all_pairs = sorted(pairs.items())
    top3 = coarse[:3]
    train1 = []
    all_scores = {}
    for stem, artist in all_pairs:
        best = -1.0
        for c in top3:
            s = score_region(grays[stem], artist, c['path'], c['size'], c['tracking'], 'right')
            best = max(best, s)
        all_scores[stem] = best
        if best >= 0.65:
            train1.append((stem, artist))
    print(f'round-1 train (>=0.65 under top-3): {len(train1)}')

    # refine around top-3 fonts
    refine_cfgs = []
    seen_fonts = []
    for c in top3:
        if c['font'] in seen_fonts:
            continue
        seen_fonts.append(c['font'])
        for ds in (-1.5, -1.25, -1.0, -0.75, -0.5, -0.25, 0.0, 0.25, 0.5, 0.75, 1.0, 1.25, 1.5):
            for trk in (0.0, 0.3, 0.6, 1.0):
                refine_cfgs.append((c['font'], c['path'], max(3.5, c['size'] + ds), trk))
    refined = sweep(train1, grays, refine_cfgs)
    print('refined top-8:')
    for c in refined[:8]:
        print(f"  {c['font']:16s} size={c['size']:5.2f} track={c['tracking']} med={c['median']:.3f} mean={c['mean']:.3f} n={c['n']}")
    winner = refined[0]

    # control under winner
    ctrl = []
    for stem, artist in train1:
        fake = 'ZQX' * max(1, len(artist) // 3 + 1)
        ctrl.append(score_region(grays[stem], fake, winner['path'], winner['size'], winner['tracking'], 'right'))
    ctrl_med = statistics.median(ctrl) if ctrl else 0.0
    print(f'control fake-name median: {ctrl_med:.3f}')

    # presence estimate over all pairs at winner
    pres_scores = [score_region(grays[s], a, winner['path'], winner['size'], winner['tracking'], 'right')
                   for s, a in all_pairs]
    pres = {thr: round(sum(1 for x in pres_scores if x >= thr) / len(pres_scores), 3)
            for thr in (0.55, 0.6, 0.65, 0.7)}
    print(f'winner presence rates over {len(pres_scores)} pairs: {pres}')

    # hold-out discrimination (winner, unrestricted vs top-restricted)
    train_stems = {s for s, _ in train1}
    fam = build_family_tokens(entries)
    holdout = [s for s in sorted(pairs) if s not in train_stems]
    random.Random(7).shuffle(holdout)
    holdout = holdout[:120]

    def discriminate(region):
        correct = tried = 0
        margins = []
        for stem in holdout:
            cands = sorted(fam.get(stem, set()))
            true_tok = pairs[stem]
            if true_tok not in cands or len(cands) < 2:
                continue
            scored = [(score_region(grays[stem], cand, winner['path'], winner['size'],
                                     winner['tracking'], region), cand) for cand in cands]
            scored.sort(reverse=True)
            tried += 1
            if scored[0][1] == true_tok:
                correct += 1
            others = [s for s, c in scored if c != true_tok]
            if others:
                margins.append(dict((c, s) for s, c in scored)[true_tok] - max(others))
        return {'correct': correct, 'tried': tried,
                'accuracy': round(correct / max(1, tried), 3),
                'margin_median': round(statistics.median(margins), 3) if margins else None}

    disc_full = discriminate('right')
    disc_top = discriminate('right_top')
    print(f"hold-out discrimination (right): {disc_full}")
    print(f"hold-out discrimination (right_top): {disc_top}")

    out = dict(prev)
    out['fit2'] = {
        'coarse_top': coarse[:5],
        'refined_top': refined[:8],
        'winner': winner,
        'control_median': ctrl_med,
        'presence_rates': pres,
        'holdout_right': disc_full,
        'holdout_right_top': disc_top,
        'train1_size': len(train1),
    }
    with open(OUT_JSON, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f'wrote {OUT_JSON} (fit2)')
    return out


def fit3_phase(pairs, entries):
    """Fit by discrimination margin: for each config, how much does the true
    artist outscore the best wrong candidate, over every evaluable card."""
    fam = build_family_tokens(entries)
    evaluable = [(s, t) for s, t in sorted(pairs.items())
                 if len(fam.get(s, set())) >= 2 and t in fam[s]]
    print(f'evaluable pairs (family has >=2 candidates): {len(evaluable)}')
    grays = {}
    for stem, _t in evaluable:
        img = cv2.imread(os.path.join(IMAGES, stem + '.png'), cv2.IMREAD_GRAYSCALE)
        if img is not None:
            grays[stem] = img.astype(np.float32)
    evaluable = [(s, t) for s, t in evaluable if s in grays]
    print(f'with images: {len(evaluable)}')

    pool = [(n, p) for n, p in SYSTEM_FONTS if os.path.isfile(p)]
    dl = os.path.join(SCRIPT_DIR, '.fonts')
    for name, fn in [('MPLUSRounded1cR', 'MPLUSRounded1c-Regular.ttf'),
                     ('MPLUSRounded1cM', 'MPLUSRounded1c-Medium.ttf'),
                     ('ZenKakuGothicNew', 'ZenKakuGothicNew-Regular.ttf'),
                     ('NotoSansJPdl', 'NotoSansJP-Regular.ttf')]:
        p = os.path.join(dl, fn)
        if os.path.isfile(p):
            pool.append((name, p))

    cache = {}
    def tpl(text, fp, size, trk):
        key = (text, fp, size, trk)
        if key not in cache:
            t0 = render_text(text, fp, size, trk)
            cache[key] = orient(t0, 'v_btt') if t0 is not None else None
        return cache[key]

    def score(stem, text, fp, size, trk):
        t = tpl(text, fp, size, trk)
        if t is None:
            return -1.0
        g = grays[stem]
        _h, w = g.shape
        s, _loc = best_match(g[:, int(w * 0.87):], t)
        return s

    sizes = (7.5, 8.0, 8.5, 9.0, 9.5, 10.0, 10.5, 11.0, 12.0)
    results = []
    for font_name, fp in pool:
        for size in sizes:
            for trk in (0.0, 0.5):
                margins, correct = [], 0
                for stem, true_tok in evaluable:
                    cand_scores = {c: score(stem, c, fp, size, trk) for c in fam[stem]}
                    ts = cand_scores[true_tok]
                    others = max(v for k, v in cand_scores.items() if k != true_tok)
                    margins.append(ts - others)
                    if max(cand_scores, key=cand_scores.get) == true_tok:
                        correct += 1
                results.append({'font': font_name, 'path': fp, 'size': size, 'tracking': trk,
                                'margin_median': statistics.median(margins),
                                'margin_mean': statistics.mean(margins),
                                'accuracy': correct / len(evaluable), 'n': len(evaluable)})
        results.sort(key=lambda c: -c['margin_median'])
        print(f"  {font_name}: best margin so far {results[0]['margin_median']:.3f} "
              f"({results[0]['font']} size={results[0]['size']} acc={results[0]['accuracy']:.2f})")

    results.sort(key=lambda c: -c['margin_median'])
    print('\nTop-8 by discrimination margin:')
    for c in results[:8]:
        print(f"  {c['font']:16s} size={c['size']:5.1f} track={c['tracking']} "
              f"margin_med={c['margin_median']:+.3f} acc={c['accuracy']:.2f} n={c['n']}")
    winner = results[0]

    # presence + control under winner, over ALL pairs (not just evaluable)
    true_scores, ctrl_scores = [], []
    for stem, artist in sorted(pairs.items()):
        img = cv2.imread(os.path.join(IMAGES, stem + '.png'), cv2.IMREAD_GRAYSCALE)
        if img is None:
            continue
        g = img.astype(np.float32)
        _h, w = g.shape
        t = tpl(artist, winner['path'], winner['size'], winner['tracking'])
        if t is not None:
            s, _ = best_match(g[:, int(w * 0.87):], t)
            true_scores.append(s)
        fake = 'ZQX' * max(1, len(artist) // 3 + 1)
        tf = tpl(fake, winner['path'], winner['size'], winner['tracking'])
        if tf is not None:
            s, _ = best_match(g[:, int(w * 0.87):], tf)
            ctrl_scores.append(s)
    pres = {thr: round(sum(1 for x in true_scores if x >= thr) / max(1, len(true_scores)), 3)
            for thr in (0.55, 0.6, 0.65, 0.7)}
    print(f"winner presence over {len(true_scores)} pairs: {pres}; "
          f"control median={statistics.median(ctrl_scores):.3f} p90={sorted(ctrl_scores)[int(0.9*len(ctrl_scores))]:.3f}")

    prev = json.load(open(OUT_JSON, encoding='utf-8')) if os.path.isfile(OUT_JSON) else {}
    prev['fit3'] = {'top': results[:8], 'winner': winner, 'presence': pres,
                    'control_median': statistics.median(ctrl_scores),
                    'control_p90': sorted(ctrl_scores)[int(0.9 * len(ctrl_scores))],
                    'evaluable_n': len(evaluable)}
    with open(OUT_JSON, 'w', encoding='utf-8') as f:
        json.dump(prev, f, ensure_ascii=False, indent=1)
    print(f'wrote {OUT_JSON} (fit3)')
    return prev


def verify_phase():
    """Fit fonts/sizes against eyeball-verified printed credits.

    CardRush base-listing `illust:` tokens proved unreliable as labels
    (they name special/parallel prints, not the base print), so these
    19 (stem -> printed credit) pairs were read directly from the PNGs.
    """
    verified = {
        'OP11-041': 'Akiko Sugizono', 'OP09-034': 'Yuu Shimotsuki',
        'EB02-026': 'Akiko Sugizono', 'OP02-004': 'tatsuya',
        'OP05-102': 'Nekobayashi', 'OP06-025': 'Koushi Rokushiro',
        'EB02-054': 'Zhiguang Liu', 'OP03-112': 'Hashimoto Q',
        'OP07-040': 'Koushi Rokushiro', 'OP01-006': 'Hagane Tsurugi',
        'PRB02-005': 'Bashikou', 'OP07-064': 'Nijihayashi',
        'EB02-003': 'Ou Jyunce', 'OP08-110': 'Hatori Kyoka',
        'OP08-106': 'Sunohara', 'P-113': 'BISAI', 'EB02-019': 'Midori Matsuda',
        'P-111': 'BISAI', 'P-112': 'BISAI',
    }
    grays = {}
    for stem in verified:
        img = cv2.imread(os.path.join(IMAGES, stem + '.png'), cv2.IMREAD_GRAYSCALE)
        if img is not None:
            grays[stem] = img.astype(np.float32)
    print(f'verified pairs with images: {len(grays)}')

    pool = [(n, p) for n, p in SYSTEM_FONTS if os.path.isfile(p)]
    dl = os.path.join(SCRIPT_DIR, '.fonts')
    for name, fn in [('MPLUSRounded1cR', 'MPLUSRounded1c-Regular.ttf'),
                     ('MPLUSRounded1cM', 'MPLUSRounded1c-Medium.ttf'),
                     ('ZenKakuGothicNew', 'ZenKakuGothicNew-Regular.ttf'),
                     ('NotoSansJPdl', 'NotoSansJP-Regular.ttf')]:
        p = os.path.join(dl, fn)
        if os.path.isfile(p):
            pool.append((name, p))

    def vscore(stem, text, fp, size):
        t0 = render_text(text, fp, size, 0.0)
        if t0 is None:
            return -1.0
        t = orient(t0, 'v_btt')
        g = grays[stem]
        h, w = g.shape
        s, _ = best_match(g[:int(h * 0.55), int(w * 0.87):], t)
        return s

    results = []
    for name, fp in pool:
        for size in (8.0, 8.5, 9.0, 9.5, 10.0, 10.5, 11.0):
            sc = [vscore(s, t, fp, size) for s, t in verified.items() if s in grays]
            results.append((statistics.median(sc), statistics.mean(sc), name, size))
    results.sort(reverse=True)
    print('top verified-fit configs:')
    for med, mean, name, size in results[:8]:
        print(f'  {name:16s} size={size:4.1f} median={med:.3f} mean={mean:.3f}')
    return {'median': results[0][0], 'font': results[0][2], 'size': results[0][3]}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--phase', choices=['localize', 'fit', 'fit2', 'fit3', 'verify'], default='localize')
    ap.add_argument('--snapshot', default=None, help='explicit snapshot JSON (default: newest full)')
    ap.add_argument('--limit', type=int, default=220)
    args = ap.parse_args()

    off = load_official()
    if args.snapshot:
        snap_path = args.snapshot
        entries = json.load(open(snap_path, encoding='utf-8'))
    else:
        snap_path, entries = find_snapshot()
    pairs = build_pairs(entries, off)
    print(f'snapshot: {os.path.basename(snap_path)} ({len(entries)} rows)')
    print(f'ground-truth pairs (unambiguous artist): {len(pairs)}')
    latin = sum(1 for t in pairs.values() if re.fullmatch(r'[ -~]+', t))
    print(f'  latin-only tokens: {latin}, JP/other: {len(pairs) - latin}')

    if args.phase == 'fit':
        fit_phase(pairs, entries)
        return
    if args.phase == 'fit2':
        fit2_phase(pairs, entries)
        return
    if args.phase == 'fit3':
        fit3_phase(pairs, entries)
        return
    if args.phase == 'verify':
        best = verify_phase()
        prev = json.load(open(OUT_JSON, encoding='utf-8')) if os.path.isfile(OUT_JSON) else {}
        prev['verified_fit'] = best
        with open(OUT_JSON, 'w', encoding='utf-8') as f:
            json.dump(prev, f, ensure_ascii=False, indent=1)
        print(f'wrote {OUT_JSON} (verified_fit)')
        return

    rows = localize(pairs, args.limit)
    out = {'snapshot': os.path.basename(snap_path), 'pairs_total': len(pairs), 'rows': rows}
    with open(OUT_JSON, 'w', encoding='utf-8') as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(f'wrote {OUT_JSON}')


if __name__ == '__main__':
    main()
