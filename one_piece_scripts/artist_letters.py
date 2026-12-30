"""Read Latin credits from official PNGs using only rendered font glyphs."""

import argparse
import json
import re
import string
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache, partial
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

PUBLIC = Path(__file__).resolve().parents[1] / 'one_piece_app/public'
FONT = r'C:\Windows\Fonts\yugothm.ttc'
SECOND_FACE = r'C:\Windows\Fonts\arial.ttf'
ALPHABET = string.ascii_letters + string.digits + '-.,&'


@lru_cache(maxsize=3)
def glyphs(path=FONT, version=1):
    if version >= 5:
        # Reuse the same rasterization grid for both faces. Keep every width
        # and phase together so the decoder can compare glyphs slot by slot.
        primary, secondary = glyphs(path, 4), glyphs(SECOND_FACE, 4)
        merged = {}
        for width in sorted(primary.keys() | secondary.keys()):
            parts = [face[width] for face in (primary, secondary) if width in face]
            merged[width] = (
                [letter for letters, _ in parts for letter in letters],
                np.vstack([patterns for _, patterns in parts]),
            )
        return merged
    font = ImageFont.truetype(str(path), 40)
    groups = defaultdict(list)
    for ch in ALPHABET + ("!'_+@" if version > 1 else ''):
        advance = font.getlength(ch) / 4
        for phase in range(-2, 3):
            for baseline in (47, 49) if version == 1 else (46, 47, 48, 49):
                image = Image.new('L', (64, 64))
                ImageDraw.Draw(image).text((8 + phase, baseline), ch, 255, font, anchor='ls')
                pixels = cv2.resize(np.asarray(image), (16, 14), interpolation=cv2.INTER_AREA)
                pixels = cv2.GaussianBlur(pixels, (3, 3), 0.48)
                width = max(2, round(advance + phase / 4))
                if version == 1:
                    groups[width].append((ch, pixels[:, 2 : 2 + width]))
                    continue
                for w in range(max(2, int(advance)), int(np.ceil(advance)) + 1):
                    groups[w].append((ch, pixels[:, 2 : 2 + w]))
                if version >= 3 and advance >= 5:
                    # Some caps are narrower than the substitute face.
                    slim = cv2.resize(np.asarray(image), (15, 14), interpolation=cv2.INTER_AREA)
                    slim = cv2.GaussianBlur(slim, (3, 3), 0.48)
                    w = round(advance * 15 / 16 + phase / 4)
                    groups[w].append((ch, slim[:, 2 : 2 + w]))
    return {
        w: ([ch for ch, _ in items], unit(np.array([g.flatten() for _, g in items])))
        for w, items in groups.items()
    }


def unit(rows):
    rows = rows.astype(np.float32)
    return rows / np.maximum(1, np.linalg.norm(rows, axis=1, keepdims=True))


def decode(ink, groups, version=1, lattice=None, endpoints=None):
    # Each edge fills a variable-width slot. Dynamic programming selects the
    # best continuous run, allowing small gaps but charging for unexplained ink.
    n = ink.shape[1]
    edges = []
    for w, (letters, patterns) in groups.items():
        windows = np.lib.stride_tricks.sliding_window_view(ink, w, axis=1)
        patches = unit(windows.transpose(1, 0, 2).reshape(n - w + 1, -1))
        scores = np.einsum('ij,kj->ik', patches, patterns)
        if version > 1:
            # A faint vertical fragment should not win as a complete letter.
            scores -= np.array(
                [0.035 if c.isdigit() else 0.018 if c in 'lj' else 0 for c in letters], np.float32
            )
            scores -= np.clip((115 - windows.max(axis=(0, 2)).astype(float)) / 500, 0, 0.15)[:, None]
        if version >= 4:
            # Punctuation needs much less ink than letters, but a narrow
            # fragment of an adjacent capital is rarely punctuation.
            scores -= np.array([0.045 if ch in "!'_+@" else 0 for ch in letters], np.float32)
        if version >= 5:
            # A true terminal or hyphen occupies a fraction of the em box.
            scores += np.array([0.045 if c in '.-' else 0 for c in letters], np.float32)
            if 'Q' in letters:
                # At this resolution the Q tail may sit inside the bowl. Look
                # for a dark diagonal junction below the hollow centre.
                right = windows[9, :, w // 2 + 1 :].max(axis=1).astype(float)
                rim = windows[4:8].max(axis=(0, 2))
                tail = (right > rim * 1.17) & (windows[8, :, w // 2] > 24)
                if version == 6:
                    tail |= (right > rim * 1.12) & (windows[10, :, -2] > 32)
                scores[np.ix_(tail, np.array(letters) == 'Q')] += 0.055
            if version == 6 and 'L' in letters:
                # A genuine L has a foot. Otherwise a narrow i/I followed by
                # whitespace can be misread as one wide capital.
                foot = windows[9:11, :, -2:].max(axis=(0, 2))
                scores[np.ix_(foot < 58, np.array(letters) == 'L')] -= 0.11
        scores[windows.max(axis=(0, 2)) < (65 if version == 1 else 42)] = 0
        if lattice is not None:
            # Keep the strongest rasterization per character and width. No
            # product or artist text is available at this stage.
            for c in sorted(set(letters)):
                values = scores[:, np.array(letters) == c].max(axis=1)
                lattice.setdefault(c, []).append((w, values))
        indices = scores.argmax(axis=1)
        edges.append((w, letters, indices, scores[np.arange(len(indices)), indices]))
    return best_path(ink, edges, version, endpoints=endpoints)


def best_path(ink, edges, version, spaced=False, endpoints=None):
    n = ink.shape[1]
    dp = [0.0] * (n + 1)
    floor, cost = (0.81, 0.16) if version == 1 else (0.77, 0.29)
    prev = [None] * (n + 1)
    for i, strength in enumerate(ink.max(axis=0)):
        gap_cost = (0.06 if strength < 46 else 0.65) if version == 1 else (0.018 if strength < 52 else 0.45)
        if spaced and strength < 85:
            gap_cost = 0.01
        skip = dp[i] - gap_cost
        if skip > dp[i + 1]:
            dp[i + 1], prev[i + 1] = skip, (i, '', 0.0)
        for w, letters, indices, scores in edges:
            if i + w > n:
                continue
            score = float(scores[i])
            value = dp[i] + (score - floor) * w - cost
            if spaced and w <= 3:
                value += 0.075 if score > 0.92 else -0.08
            if value > dp[i + w]:
                dp[i + w], prev[i + w] = value, (i, letters[indices[i]], score)
    # Earlier prints have a pencil icon in the final 17px. Prefer the
    # shorter endpoint unless the extra slots are strongly letter-shaped.
    ends = [x + dx for x in (endpoints or (126, 143, 183)) for dx in range(-2, 3)]
    penalty = 0.45 if version == 1 else 0.95
    end = max(ends, key=lambda i: dp[i] - (penalty if i > 128 else 0))
    slots = []
    i = end
    while prev[i]:
        start, ch, score = prev[i]
        if ch:
            slots.append((start, i, ch, round(score, 4)))
        i = start
    slots.reverse()
    text = ''.join(
        (' ' if j and x - slots[j - 1][1] >= 2 else '') + ch for j, (x, _, ch, _) in enumerate(slots)
    )
    if version >= 4:
        # Some strips include production roles before the credit. Keep the
        # original slots for review; only strip explicit role boundaries.
        text = re.split(r'(?i)\b(?:ONE PIECE|Art Design|Art Director|Layout|Key Animation) ', text)[-1]
    result = {'text': text, 'fit': round(dp[end], 4), 'slots': slots}
    if version == 6 and not spaced and slots:
        other = best_path(ink, edges, version, spaced=True, endpoints=endpoints)
        if other['text'] != text:
            # Compare complete paths on the same scale, penalizing weak
            # fragments without awarding points for simply adding spaces.
            def quality(run):
                return sum((b - a) * (s - 0.82) for a, b, _, s in run['slots'])

            result, alternate = sorted((result, other), key=quality, reverse=True)
            result['alternate'] = alternate['text']
    return result


def enclosed_ink(g, version):
    # Reconstruct the background from the perimeter. Dark strokes inside
    # light outlines are isolated valleys; surrounding illustration is not.
    bg = g.copy()
    bg[1:-1, 1:-1] = 255
    cross = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
    for _ in range(24):
        updated = np.maximum(g, cv2.erode(bg, cross))
        if np.array_equal(updated, bg):
            break
        bg = updated
    # When a faint outline leaks into the artwork, recover stroke intensity
    # locally, bounded by the contrast of the enclosed component.
    depth = bg - g
    if version >= 4:
        # Restore faded antialiasing inside the outline without introducing
        # vertical strokes in the dark gaps between words.
        return np.minimum(255 - g, cv2.convertScaleAbs(depth, alpha=1.45))
    local = cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, np.ones((5, 5), np.uint8))
    return np.maximum(depth, np.minimum(local, cv2.convertScaleAbs(depth, alpha=1.8, beta=14)))


def read_credit(gray, groups, version=1):
    if gray.shape != (838, 600):
        gray = cv2.resize(gray, (600, 838))
    strip = cv2.rotate(gray[25:215, 578:592], cv2.ROTATE_90_CLOCKWISE)
    if version >= 7:
        from artist_line import read_line

        return read_line(strip, groups, refine=version >= 8, details=version >= 9, joint=version >= 10)
    return read_strip(strip, groups, version)


def read_strip(strip, groups, version):
    if version > 1:
        runs = []
        for inverted, g in enumerate((strip, 255 - strip)):
            ink = (
                enclosed_ink(g, version)
                if version >= 3
                else cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, np.ones((5, 5), np.uint8))
            )
            for shift in (0, -1, 1):
                aligned = np.roll(ink, shift, axis=0)
                aligned[:3] = 0
                aligned[12:] = 0
                run = decode(aligned, groups, version)
                runs.append(dict(run, inverted=bool(inverted), shift=shift))
        return max(runs, key=lambda r: r['fit'])

    def extract(g):
        # Highlight strokes surrounded by lighter pixels, including outlined type.
        ink = cv2.morphologyEx(g, cv2.MORPH_BLACKHAT, np.ones((5, 5), np.uint8))
        ink[:3] = 0
        ink[12:] = 0
        return decode(ink, groups)

    return max((extract(strip), extract(255 - strip)), key=lambda r: r['fit'])


def read_card(stem, font, version):
    image = cv2.imread(str(PUBLIC / 'images/cards' / (stem + '.png')), 0)
    return read_credit(image, glyphs(font, version), version)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stems', nargs='*')
    parser.add_argument('--font', default=FONT)
    parser.add_argument('--version', type=int, choices=range(1, 11), default=10)
    parser.add_argument('--workers', type=int, default=5)
    args = parser.parse_args()
    reader = partial(read_card, font=args.font, version=args.version)
    if args.stems:
        for stem in args.stems:
            result = reader(stem)
            print(stem, result['text'], result['fit'])
    else:
        stems = sorted(p.stem for p in (PUBLIC / 'images/cards').glob('*.png'))
        suffix = '' if args.version == 1 else f'_v{args.version}'
        output = Path(f'temp_artist_letters{suffix}.json')
        partial_file = output.with_suffix('.partial')
        results = {}
        with ProcessPoolExecutor(max_workers=args.workers) as pool:
            for stem, result in zip(stems, pool.map(reader, stems, chunksize=16)):
                results[stem] = result
                if len(results) % 500 == 0:
                    partial_file.write_text(json.dumps(results), encoding='utf8')
                    print(f'V{args.version}: {len(results)}/{len(stems)}', flush=True)
        partial_file.write_text(json.dumps(results), encoding='utf8')
        partial_file.replace(output)
        print(f'Wrote {len(results)} reads to {output}')
