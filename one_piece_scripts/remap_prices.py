#!/usr/bin/env python3
"""Measure artwork correspondence. No inferred links or labels are inputs here.

Produce a replayable table of measurements. A price build can then be performed
offline without downloading a photo, or inferring a new match from a missing one.
"""

import argparse
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np
import requests

from cardrush_names import (EVIDENCE, HERE, IMAGES, PHOTO_ROOT, VERSION, digest,
                            load_catalog, load_products, read_json, write_json)

CACHE = HERE / '.image_cache'
WIDTH, HEIGHT = 100, 140


def read_pixels(data):
    pixels = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if pixels is None or min(pixels.shape[:2]) < WIDTH:
        raise ValueError('missing or undersized image')
    return cv2.resize(pixels, (WIDTH, HEIGHT), interpolation=cv2.INTER_AREA)


def gray(image):
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def align(photo, reference):
    """Register on the illustration, away from repeated cost, title and rules."""
    template = reference[17:79, 15:85]
    best = -2
    aligned = None
    # Fixed scales and offsets. No keypoint sampling, random seeds or training.
    for scale in (1, .975, .95, 1.025, 1.05):
        w, h = round(WIDTH * scale), round(HEIGHT * scale)
        resized = cv2.resize(photo, (w, h))
        x, y = (w - WIDTH) // 2, (h - HEIGHT) // 2
        window = gray(resized)[y + 11:y + 85, x + 9:x + 91]
        response = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
        _, peak, _, (dx, dy) = cv2.minMaxLoc(response)
        if peak <= best:
            continue
        best = peak
        center = (x + dx - 6 + (WIDTH - 1) / 2, y + dy - 6 + (HEIGHT - 1) / 2)
        aligned = cv2.getRectSubPix(resized, (WIDTH, HEIGHT), center)
    return aligned


def correlation(a, b):
    # OpenCV treats a constant template as a perfect match. It has no evidence.
    if np.ptp(a) == 0 or np.ptp(b) == 0:
        return 0
    value = cv2.matchTemplate(a, b, cv2.TM_CCOEFF_NORMED)[0, 0]
    return round(max(0, float(value)) * 100, 1)


def regions(pixels):
    image = gray(pixels)
    # Separate strips capture artwork extending into the frame on full-art cards.
    frame = np.hstack((image[18:84, 3:16], image[18:84, -16:-3]))
    detail = image.astype(np.float32) - cv2.GaussianBlur(image, (0, 0), 1.5)
    return image[17:79, 15:85], detail[13:83, 8:-8], frame, image[86:-5, 6:-6]


def patch_agreement(photo, reference):
    """Median of nine local art comparisons, allowing two pixels of scan skew."""
    values = []
    for y in (18, 38, 58):
        for x in (17, 39, 61):
            tile = reference[y:y+20, x:x+20]
            window = photo[y-2:y+22, x-2:x+22]
            if np.std(tile) < 5:
                values.append(0)
            else:
                result = cv2.matchTemplate(window, tile, cv2.TM_CCOEFF_NORMED)
                values.append(max(0, float(result.max())))
    return round(sorted(values)[4] * 100, 1)


def measure(photo, official):
    aligned = align(photo, gray(official))
    art, detail, frame, lower = (correlation(a, b) for a, b in
                                 zip(regions(aligned), regions(official)))
    # Two prints can have the same line work in different colors.
    def chroma(image):
        return cv2.cvtColor(image, cv2.COLOR_BGR2YCrCb)[15:82, 5:-5, 1:]

    color_error = cv2.absdiff(chroma(aligned), chroma(official)).mean()
    return dict(art=art, detail=detail, frame=frame, lower=lower,
                patches=patch_agreement(gray(aligned), gray(official)),
                colorError=round(float(color_error), 1))


def photo_bytes(key, fetch):
    path = CACHE / f'{key}.webp'
    if path.is_file():
        return path.read_bytes()
    if not fetch:
        raise FileNotFoundError(path)
    # Only canonical numeric product IDs from the scraper reach this function.
    for delay in (1, 2, 4):
        response = requests.get(f'{PHOTO_ROOT}{key}.webp', timeout=20, allow_redirects=False)
        if response.status_code not in (403, 429, 503):
            break
        time.sleep(delay)
    response.raise_for_status()
    data = response.content
    read_pixels(data)
    CACHE.mkdir(exist_ok=True)
    temp = path.with_suffix('.tmp')
    temp.write_bytes(data)
    temp.replace(path)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch', action='store_true',
                        help='Download missing product photos into the ignored cache')
    parser.add_argument('--recompute', action='store_true',
                        help='Replace every measurement from source images')
    args = parser.parse_args()
    cv2.setNumThreads(1)
    catalog = load_catalog()
    products = load_products()
    old = read_json(EVIDENCE) if EVIDENCE.exists() else {}
    if args.recompute or old.get('version') != VERSION:
        old = {}
    groups = {}
    for key, product in sorted(products.items()):
        code = product.listing.code
        if code in catalog and key.isdecimal():
            groups.setdefault(code, []).append(key)

    def compare_family(code):
        files = {stem: (IMAGES / f'{stem}.png').read_bytes() for stem in sorted(catalog[code])}
        hashes = {stem: digest(data) for stem, data in files.items()}
        saved = old.get('families', {}).get(code, {})
        previous = saved.get('photos', {}) if saved.get('prints') == hashes else {}
        references = {}
        photos = {}
        for key in groups[code]:
            if key in previous and not (CACHE / f'{key}.webp').exists():
                photos[key] = previous[key]
                continue
            try:
                data = photo_bytes(key, args.fetch)
                sha = digest(data)
                if key in previous and previous[key]['sha256'] == sha:
                    photos[key] = previous[key]
                    continue
                photo = read_pixels(data)
            except (OSError, ValueError, cv2.error) as exc:
                print(f'Cannot measure product {key}: {exc}', file=sys.stderr)
                continue
            if not references:
                references = {stem: read_pixels(raw) for stem, raw in files.items()}
            scores = {stem: measure(photo, ref) for stem, ref in references.items()}
            photos[key] = dict(sha256=sha, scores=scores)
        return code, dict(prints=hashes, photos=photos)

    with ThreadPoolExecutor(max_workers=3) as workers:
        families = dict(workers.map(compare_family, sorted(groups)))
    measured = sum(len(f['photos']) for f in families.values())
    required = sum(map(len, groups.values()))
    if measured != required and (args.recompute or not args.fetch):
        raise SystemExit(f'Measured {measured}/{required}. Retry with --fetch. No file written.')
    if measured != required:
        print(f'{required - measured} unavailable photos will need review.', file=sys.stderr)
    write_json(EVIDENCE, dict(version=VERSION, families=families))
    print(f'Saved measurements for {measured} products in {len(groups)} families.')


if __name__ == '__main__':
    main()
