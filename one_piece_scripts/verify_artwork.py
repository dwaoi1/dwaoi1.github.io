"""Exercise artwork matching on known official prints and unrelated controls.

This measures robustness to a fixed set of distortions. It cannot estimate
accuracy on unlabeled Cardrush listings or prove which print was sold.
"""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

from build_price_data import check_match, score
from cardrush_names import IMAGES, Listing, Product, load_catalog
from remap_prices import measure, read_pixels


def simulate_scan(png):
    image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    h, w = image.shape[:2]
    cropped = image[h//80:h-h//110, w//65:w-w//70]
    small = cv2.resize(cropped, (187, 260), interpolation=cv2.INTER_AREA)
    faded = cv2.convertScaleAbs(small, alpha=.78, beta=14)
    angle = cv2.getRotationMatrix2D((90, 130), .65, 1)
    tilted = cv2.warpAffine(faded, angle, (187, 260), borderMode=cv2.BORDER_REPLICATE)
    _, jpeg = cv2.imencode('.jpg', tilted, [cv2.IMWRITE_JPEG_QUALITY, 50])
    return read_pixels(jpeg.tobytes())


def verify(stem, family, unrelated):
    def png(key):
        return (IMAGES / f'{key}.png').read_bytes()

    photo = simulate_scan(png(stem))
    card = family[stem]
    label = Listing(stem.split('_')[0], card['name'], card['rarity'].removesuffix('カード'))
    product = Product(label, {label})

    def accepted(measurements):
        ranked = [dict(stem=k, score=score(m), **family[k]) for k, m in measurements.items()]
        ranked.sort(key=lambda c: -c['score'])
        if not check_match(product, ranked, family, measurements):
            return ranked[0]['stem']
        return None

    found = accepted({k: measure(photo, read_pixels(png(k))) for k in sorted(family)})
    # Retain the expected metadata and replace only the reference image.
    negative = accepted({stem: measure(photo, read_pixels(png(unrelated)))})
    return ('correct' if found == stem else 'wrong' if found else 'review', bool(negative))


def main():
    cv2.setNumThreads(1)
    catalog = load_catalog()
    codes = sorted(code for code in catalog if len(catalog[code]) > 1)
    neighbors = dict(zip(codes, codes[1:] + codes[:1]))
    sample = sorted(stem for code in codes for stem in catalog[code])[::7]

    def run(stem):
        code = stem.split('_')[0]
        return verify(stem, catalog[code], min(catalog[neighbors[code]]))

    with ThreadPoolExecutor(max_workers=3) as workers:
        results = list(workers.map(run, sample))
    counts = Counter(status for status, _ in results)
    false_matches = sum(negative for _, negative in results)
    print(f'{len(sample)} simulated scans: {counts["correct"]} correct, '
          f'{counts["review"]} for review, {counts["wrong"]} incorrect.')
    print(f'{false_matches} of {len(sample)} unrelated images accepted.')
    if counts['wrong'] or false_matches or not counts['correct']:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
