"""Source identities shared by the image comparison and the price compiler."""

import hashlib
import json
import os
import re
import tempfile
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
PUBLIC = HERE.parent / 'one_piece_app' / 'public'
IMAGES = PUBLIC / 'images' / 'cards'
EVIDENCE = HERE / 'artwork_scores.json'
VERSION = 2
PHOTO_ROOT = 'https://files.cardrush.media/onepiece/ocha_products/'
CODE = r'(?:[A-Z]{2,}[0-9]{2,}|P)-[0-9]{3}'
MODEL = re.compile(rf'({CODE})(?:\[([A-Z]+[0-9]+)\]|\(([A-Z]+[0-9]+)版\))?')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8'))


def write_json(path, data):
    write_outputs({path: data})


def write_outputs(outputs):
    """Validate and stage the whole build before replacing any file."""
    staged = {}
    try:
        for path, data in outputs.items():
            if path.exists():
                read_json(path)
            with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, encoding='utf-8',
                                             delete=False) as tmp:
                staged[path] = Path(tmp.name)
                tmp.write(json.dumps(data, ensure_ascii=False, allow_nan=False,
                                     separators=(',', ':')) + '\n')
        for path, temp in staged.items():
            os.replace(temp, path)
    finally:
        for temp in staged.values():
            temp.unlink(missing_ok=True)


def normalize(text):
    return unicodedata.normalize('NFKC', text).strip()


def name_key(name):
    # Parentheses in the official name (e.g. aliases) are significant.
    return re.sub(r'[\s“”"‘’\'「」『』]', '', normalize(name))


def price_group(name):
    name = normalize(name).lower()
    asia = any(word in name for word in ('asia', 'アジア', '英語版', '中国版', '韓国版'))
    if '未開封' in name:
        return 'sealedAsia' if asia else 'sealed'
    if asia:
        return 'asia'
    return 'goldText' if '金文字' in name else 'base'


class Listing(NamedTuple):
    model: str
    name: str
    rarity: str

    @property
    def code(self):
        result = MODEL.fullmatch(normalize(self.model))
        return result[1] if result else ''

    @property
    def release(self):
        result = MODEL.fullmatch(normalize(self.model))
        return (result[2] or result[3] or '') if result else ''


@dataclass
class Product:
    listing: Listing
    aliases: set[Listing] = field(default_factory=set)
    prices: list[tuple[str, int]] = field(default_factory=list)


def product_id(image):
    # The numeric filename identifies a product, even across label corrections.
    match = re.fullmatch(re.escape(PHOTO_ROOT) + r'([0-9]+)\.webp(?:\?.*)?', image)
    return match[1] if match else ''


def load_products(directory=HERE / 'cardrush_buying_prices', preserved=()):
    # Group observations before resolving aliases. A later snapshot can supply
    # the first photo (or introduce a second product with the same label).
    observations = defaultdict(list)
    for path in sorted(directory.glob('*/*.json')):
        day = date.fromisoformat(path.stem).isoformat()
        snapshot = read_json(path)
        if not isinstance(snapshot, list) or not snapshot:
            raise ValueError(f'Invalid or empty snapshot {path}')
        for row in snapshot:
            label = Listing(row['model_number'], row['name'], row['rarity'])
            image = row.get('image') or ''
            amount = str(row['amount']).strip().removeprefix('¥')
            if not re.fullmatch(r'[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+', amount):
                raise ValueError(f'Invalid yen amount in {path}: {row["amount"]!r}')
            observations[label, image].append((day, int(amount.replace(',', ''))))
    if not observations:
        raise ValueError(f'No price data in {directory}')

    ids = defaultdict(set)
    for label, image in observations:
        if key := product_id(image):
            ids[label].add(key)

    products = {}
    latest = {}
    for (label, image), prices in observations.items():
        key = product_id(image)
        # Early snapshots lack images. Only bridge exact, unique historical aliases.
        if not key:
            identity = json.dumps([label, image]).encode()
            key = 'text-' + digest(identity)[:20]
            # A human decision about older, unpictured rows must not silently
            # migrate to a newly photographed product or vanish on refresh.
            if not image and len(ids[label]) == 1 and key not in preserved:
                key, = ids[label]
        if key not in products:
            products[key] = Product(label)
        item = products[key]
        item.aliases.add(label)
        if key not in latest or (prices[-1][0], label) > latest[key]:
            latest[key] = prices[-1][0], label
            item.listing = label
        item.prices.extend(prices)
    for product in products.values():
        product.prices.sort()
    return products


def official_releases(directory):
    """Only explicit set tags in the same card's acquisition information count."""
    releases = {}
    for path in sorted(directory.glob('japan_series_*.html')):
        for block in path.read_text(encoding='utf-8').split('<dl class="modalCol" id="')[1:]:
            stem, _, content = block.partition('"')
            info = content.partition('class="getInfo">')[2].partition('</div>')[0]
            tag = re.search(r'【([A-Z]+)-([0-9]+)】', info)
            if tag:
                releases[stem] = tag[1] + tag[2]
    return releases


def load_catalog():
    releases = official_releases(HERE / 'html_files')
    catalog = defaultdict(dict)
    for card in read_json(HERE / 'one_piece_cards.json'):
        filename = Path(urlsplit(card['Picture']).path).name
        pattern = re.fullmatch(rf'({CODE})(?:_p[0-9]+)?\.png', filename)
        if not pattern:
            raise ValueError(f'Unknown official filename {filename}')
        stem = filename[:-4]
        family = catalog[pattern[1]]
        if stem in family:
            raise ValueError(f'Duplicate official image {filename}')
        family[stem] = dict(name=card['Character'], rarity=card['Rarity'],
                            release=releases.get(stem, ''))
    if not catalog:
        raise ValueError('Empty official catalog')
    return catalog
