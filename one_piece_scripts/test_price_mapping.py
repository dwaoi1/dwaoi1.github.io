import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

import build_price_data as builder
from cardrush_names import Listing, Product, VERSION, digest, write_json
from remap_prices import measure

CODE = 'OP01-001'
ALT = CODE + '_p4'
CATALOG = {CODE: {
    CODE: dict(name='ルフィ', rarity='L', release='OP01'),
    ALT: dict(name='ルフィ', rarity='L', release='OP09'),
}}


def metrics(n):
    return dict(art=n, frame=n, detail=n, lower=n, patches=n, colorError=0)


def product(name='ルフィ', rarity='L', model=CODE, amount=500):
    label = Listing(model, name, rarity)
    return Product(label, {label}, [('2026-01-03', amount)])


def resolve_one(item, base, alt, decisions=None):
    scores = {(CODE, '5'): {CODE: metrics(base), ALT: metrics(alt)}}
    return builder.resolve({'5': item}, CATALOG, scores, decisions or {})[0]


class Matching(unittest.TestCase):
    def test_art_selects_exact_variant_with_no_parallel_tag(self):
        row = resolve_one(product('ルフィ(illust:Example)'), 9, 90)
        self.assertEqual(row['match'], ALT)
        self.assertEqual(row['candidates'][0]['stem'], ALT)
        self.assertEqual(row['group'], 'base')

    def test_no_guesses_from_order_counts_or_template(self):
        for a, b in [(90, 90), (68, 74), (10, 36)]:
            self.assertIsNone(resolve_one(product(), a, b)['match'])
        single = {CODE: {ALT: CATALOG[CODE][ALT]}}
        for evidence in ({}, {(CODE, '5'): {ALT: metrics(10)}}):
            self.assertIsNone(builder.resolve({'5': product()}, single, evidence, {})[0]['match'])
        for change in [dict(detail=8), dict(patches=25), dict(frame=12), dict(colorError=30)]:
            scores = {(CODE, '5'): {ALT: {**metrics(95), **change}}}
            self.assertIsNone(builder.resolve({'5': product()}, single, scores, {})[0]['match'])

    def test_metadata_can_veto_but_never_force_a_different_match(self):
        for item in (product('ルフィ(フルアート/foil)'), product(rarity='L/P'),
                     product('ナミ'), product(rarity='SR'), product(model=CODE + '[OP09]')):
            self.assertIsNone(resolve_one(item, 90, 5)['match'])
        self.assertEqual(resolve_one(product(model=CODE + '[OP09]'), 9, 90)['match'], ALT)

    def test_inconsistent_product_identity_is_not_reused(self):
        item = product()
        item.aliases.add(Listing('P-001', 'ルフィ', 'P'))
        self.assertFalse(resolve_one(item, 95, 10)['candidates'])
        with self.assertRaises(ValueError):
            resolve_one(item, 95, 10, {'5': CODE})

    def test_manual_links_and_exclusions_override_automatic_matches(self):
        self.assertEqual(resolve_one(product(), 95, 5, {'5': ALT})['match'], ALT)
        self.assertIsNone(resolve_one(product(), 95, 5, {'5': None})['match'])
        for invalid in [{'5': 'P-001'}, {'3': ALT}, {'5': []}, {'5': CODE + '_p1'}]:
            with self.assertRaises(ValueError):
                resolve_one(product(), 95, 5, invalid)

    def test_duplicate_or_invalid_decision_files_are_fatal(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'manual_links.json'
            for raw in ('{', '{"links":{"5":null,"5":"OP01-001"}}', '{"links":[]}', '{}'):
                path.write_text(raw)
                with self.assertRaises(ValueError):
                    builder.load_decisions(path)
                self.assertEqual(path.read_text(), raw)

    def test_claim_collisions_need_explicit_resolution(self):
        products = {'1': product(), '2': product('(白枠)ルフィ')}
        scores = {(CODE, key): {CODE: metrics(15), ALT: metrics(85)} for key in products}
        rows = builder.resolve(products, CATALOG, scores, {})
        self.assertEqual(builder.compile_history(products, rows), {})
        rows = builder.resolve(products, CATALOG, scores, {'1': ALT})
        self.assertEqual([r['match'] for r in rows], [ALT, None])
        rows = builder.resolve(products, CATALOG, scores, {'1': None})
        self.assertEqual([r['match'] for r in rows], [None, ALT])

    def test_history_has_no_fallback_and_no_mixed_editions(self):
        products = {'1': product(), '2': product(amount=100), '3': product(amount=90000),
                    '4': product('ルフィ(未開封)', amount=950),
                    '5': product('ルフィ(Asia)', amount=400)}
        products['1'].prices.append(('2026-01-01', 300))
        rows = builder.resolve(products, CATALOG, {},
                               {'1': ALT, '2': ALT, '4': ALT, '5': CODE})
        data = builder.compile_history(products, rows)
        self.assertEqual(data[CODE]['history'][0]['count'], 0)
        self.assertEqual(data[CODE]['history'][0]['asia']['minPrice'], 400)
        self.assertEqual(data[ALT]['history'][0]['date'], '2026-01-01')
        self.assertEqual(data[ALT]['history'][1],
                         dict(date='2026-01-03', minPrice=100, maxPrice=500, count=2,
                              sealed=dict(minPrice=950, maxPrice=950, count=1)))

    def test_changed_png_or_new_candidate_invalidates_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'scores.json'
            image = root / (CODE + '.png')
            image.write_bytes(b'first')
            family = dict(prints={CODE: digest(b'first')}, photos={'1': dict(scores={CODE: metrics(90)})})
            write_json(path, {'version': VERSION, 'families': {CODE: family}})
            with patch.object(builder, 'IMAGES', root), patch.object(builder, 'EVIDENCE', path):
                self.assertIn((CODE, '1'), builder.load_scores({CODE: {CODE: {}}}))
                (root / (ALT + '.png')).write_bytes(b'additional')
                with self.assertRaises(ValueError):
                    builder.load_scores(CATALOG)
                image.write_bytes(b'changed')
                with self.assertRaises(ValueError):
                    builder.load_scores({CODE: {CODE: {}}})

    def test_artwork_metrics_ignore_matching_rules_text_alone(self):
        first = np.random.default_rng(42).integers(0, 255, (140, 100, 3), dtype=np.uint8)
        other = first.copy()
        other[10:85] = np.flip(other[10:85], axis=1)
        shifted = cv2.warpAffine(first, np.float32([[1, 0, 2], [0, 1, -1]]), (100, 140))
        self.assertGreater(builder.score(measure(shifted, first)), 95)
        self.assertLess(builder.score(measure(other, first)), builder.MIN_SCORE)
        blank = np.full_like(first, 128)
        self.assertEqual(builder.score(measure(blank, blank)), 0)
