"""Regression checks for the font-only reader and its separate exact join."""

import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from artist_join import compare, identify, match_names, supported
from artist_letters import FONT, SECOND_FACE, glyphs, read_card, read_credit
from artist_line import clean, fine_strokes, joint_slots
from artist_review import queue, suggestions
from artist_verify import print_check, rank, select_prints
from PIL import Image, ImageDraw, ImageFont


class ArtistTests(unittest.TestCase):
    def test_unopened_pair_requires_same_metadata_and_print(self):
        opened = {'id': '1', 'name': 'Card(Asia/illust:A)', 'code': 'C', 'model': 'C',
                  'rarity': 'P', 'group': 'asia', 'match': None, 'image': ''}
        sealed = dict(opened, id='2', name='Card(Asia/未開封/illust:A)', group='sealedAsia')
        rows = [{'id': p['id'], 'suggestion': 'C', 'existing': None, 'artist': 'a', 'reason': ''}
                for p in (opened, sealed)]
        credits = {'C': {'text': 'A'}, 'C_p1': {'text': 'A'}}

        def check():
            return suggestions(rows, credits, [opened, sealed], {})[-1]

        self.assertEqual(check()['pairedWith'], '1')
        rows[0]['suggestion'] = 'C_p1'
        self.assertNotIn('pairedWith', check())
        opened['match'] = rows[0]['existing'] = 'C'
        self.assertEqual(check()['linkedTo'], '1')
        sealed['name'] = 'Card(Asia/未開封/foil/illust:A)'
        self.assertNotIn('linkedTo', check())

    def test_review_ignores_case_and_keeps_print_checks_separate(self):
        rows = [{'id': '1', 'existing': 'card', 'top': 'card', 'artist': 'aster rue', 'hits': []}]
        credits = {'card': {'text': 'ASTER Rue', 'fit': 4}}
        images = {'1': 'listing.webp'}
        self.assertEqual(queue(rows, credits, images), {'credit': [], 'print': []})
        rows[0]['top'] = 'other'
        rows[0]['suggestion'] = None
        self.assertIsNone(queue(rows, credits, images)['print'][0]['top'])
        rows[0]['suggestion'] = 'other'
        checks = queue(rows, credits, images)
        self.assertEqual(checks['credit'], [])
        self.assertEqual(checks['print'][0]['top'], 'other')
        credits['card']['fit'] = 1
        self.assertTrue(queue(rows, credits, images)['credit'][0]['lowConfidence'])
        credits['card']['text'] = 'Aster Roe'
        self.assertEqual(len(queue(rows, credits, images)['credit']), 1)

    def test_joint_strokes(self):
        ink = np.zeros((14, 190), np.uint8)
        slots = [(100, 108, 'm', 0.89), (108, 114, 'o', 0.97)]
        self.assertEqual(joint_slots(ink, slots, ''), slots)
        ink[4:10, 101] = 110
        ink[6:10, 106] = 90
        split = joint_slots(ink, slots, '')
        self.assertEqual(
            [(a, b, c) for a, b, c, _ in split], [(100, 105, 'h'), (105, 108, 'i'), (108, 114, 'o')]
        )

    @unittest.skipUnless(all(Path(f).exists() for f in (FONT, SECOND_FACE)), 'requires both fonts')
    def test_joint_segmentation_from_png(self):
        for stem, expected in [
            ('OP02-018_p5', 'phima'),
            ('OP13-083_p1', 'Gege Akutami'),
            ('OP04-064_p2', 'Hatori Kyoka'),
            ('EB02-035_p2', 'Hashimoto Q'),
            ('OP03-040_p1', 'Anderson'),
            ('ST12-005_p1', 'Hatori Kyoka'),
        ]:
            with self.subTest(stem=stem):
                self.assertEqual(read_card(stem, FONT, 10)['text'], expected)

    @patch('builtins.print')
    @patch('artist_verify.score_images')
    def test_missing_name_control_does_not_change_predictions(self, score_images, report):
        rows = [{'artist': 'aster roe', 'existing': 'a'}, {'artist': 'other', 'existing': None}]
        credits = {'a': {'text': 'Aster Rue', 'fit': 5}}
        score_images.return_value = {'a': {'aster rue': 0.96, 'aster roe': 0.90}}
        self.assertIsNone(match_names(rows, credits, verify_pixels=True)['a']['artist'])
        rows[0]['artist'] = 'aster rue'
        rows.append({'artist': 'aster roe', 'existing': None})
        self.assertEqual(match_names(rows, credits, verify_pixels=True)['a']['artist'], 'aster rue')
        report.assert_any_call('Accepted with expected spelling removed:', 0)

    def test_weak_competitors_and_missing_name(self):
        credit = {'text': 'Aster Rue', 'fit': 5}
        self.assertEqual(identify(credit, ['aster rue', 'other'])['artist'], 'aster rue')
        self.assertIsNone(identify(credit, ['aster roe', 'aster rae'])['artist'])
        self.assertIsNone(identify(dict(credit, fit=1), ['aster rue']))
        self.assertFalse(supported('aster rue', 'aster roe', {'aster rue': 0.95, 'aster roe': 0.90}))
        self.assertTrue(supported('aster rue', 'aster roe', {'aster rue': 0.95, 'aster roe': 0.94}))
        self.assertEqual(credit, {'text': 'Aster Rue', 'fit': 5})

    def test_review_ambiguous_prints(self):
        row = {'artist': 'aster rue', 'scores': {'a': 0.98, 'b': 0.81}}
        for other in ('Aster Rue', 'Aster Ru', 'aaauaaaau'):
            rank(row, {'a': {'text': 'Aster Rue'}, 'b': {'text': other}})
            self.assertEqual(row['top'], 'a')
            self.assertIsNone(row['artistPick'])
        rank(row, {'a': {'text': 'Aster Rue'}, 'b': {'text': 'Quartz'}})
        self.assertEqual(row['artistPick'], 'a')

    def test_edition_artwork_and_claims_before_suggestion(self):
        code, stem = 'OP01-001', 'OP01-001_p1'
        product = {'model': code, 'code': code, 'rarity': 'R', 'name': 'Card(illust:A)', 'image': '1.webp',
                       'candidates': [{'stem': stem}], 'group': 'base', 'match': None}
        family = {stem: {'name': 'Card', 'rarity': 'R', 'release': 'OP01'}}
        good = {'art': 80, 'detail': 75, 'patches': 90, 'frame': 80, 'lower': 75, 'colorError': 5}
        self.assertEqual(print_check(product, family, {stem: good}, stem), (stem, None))
        for changes in ({'name': 'Card(foil/illust:A)'}, {'name': 'Card(CS26-27/illust:A)'},
                        {'rarity': 'SP'}, {'model': code+'[EB04]'}, {'image': ''}, {'code': 'OP01-002'}):
            self.assertIsNone(print_check(product | changes, family, {stem: good}, stem)[0])
        for metrics in ({stem: dict(good, frame=5)}, {stem: good, code: good}, {}):
            self.assertIsNone(print_check(product, family, metrics, stem)[0])
        self.assertIsNone(print_check(product, family, {stem: good}, code)[0])
        rows = [{'id': '1', 'artistPick': stem, 'existing': None}]
        products = {'1': product, '2': dict(product, match=stem)}
        scores = {(code, i): {stem: good} for i in products}
        select_prints(rows, products, {code: family}, scores, {})
        self.assertIsNone(rows[0]['suggestion'])
        products['2']['group'] = 'sealed'
        select_prints(rows, products, {code: family}, scores, {})
        self.assertEqual(rows[0]['suggestion'], stem)
        products['2'] = product
        rows.append({'id': '2', 'artistPick': stem, 'existing': None})
        select_prints(rows, products, {code: family}, scores, {})
        self.assertTrue(all(r['suggestion'] is None for r in rows))

    def test_clean_and_stem(self):
        self.assertEqual(clean('Layout Aster Rue'), 'Aster Rue')
        self.assertEqual(clean('Studio Co.. Ltd.'), 'Studio Co.Ltd')
        ink = np.zeros((14, 190), np.uint8)
        ink[4:10, 101] = 90
        slots = fine_strokes(ink, [(100, 103, 't', 0.92), (103, 109, 'a', 0.96)])
        self.assertEqual(slots[0][2], 'l')

    @unittest.skipUnless(all(Path(f).exists() for f in (FONT, SECOND_FACE)), 'requires both fonts')
    def test_line_versions(self):
        for version in (7, 8, 9, 10):
            with self.subTest(version=version):
                self.assertEqual(read_card('EB01-006_p5', FONT, version)['text'], 'Misa Matoki')
        for stem, expected in [
            ('OP03-099_p2', 'BISAI'),
            ('OP04-044_p3', 'funbolt'),
            ('OP13-066_p1', 'lack'),
            ('OP03-081_p1', 'Hashimoto Q'),
        ]:
            with self.subTest(stem=stem):
                self.assertEqual(read_card(stem, FONT, 9)['text'], expected)

    @unittest.skipUnless(all(Path(f).exists() for f in (FONT, SECOND_FACE)), 'requires both fonts')
    def test_outline_tail_spacing_and_blank(self):
        for stem, expected in [
            ('EB01-006_p5', 'Misa Matoki'),
            ('OP09-070', 'Hashimoto Q'),
            ('OP07-024', 'SOWSOW'),
            ('EB01-022_p1', 'Koushi Rokushiro'),
            ('OP08-038', ''),
        ]:
            with self.subTest(stem=stem):
                self.assertEqual(read_card(stem, FONT, 6)['text'], expected)

    @unittest.skipUnless(Path(FONT).exists(), 'requires Yu Gothic Medium')
    def test_variable_width_and_blank(self):
        font = ImageFont.truetype(FONT, 40)
        for text in ('Quartz', 'Aster Rue', ''):
            with self.subTest(text=text):
                image = Image.new('L', (760, 64), 255)
                ImageDraw.Draw(image).text((572, 47), text, 0, font, anchor='rs')
                strip = cv2.resize(np.asarray(image), (190, 14), interpolation=cv2.INTER_AREA)
                card = np.full((838, 600), 255, np.uint8)
                card[25:215, 578:592] = cv2.rotate(strip, cv2.ROTATE_90_COUNTERCLOCKWISE)
                self.assertEqual(read_credit(card, glyphs(FONT, 4), 4)['text'], text)

    def test_exact_family_and_ambiguity(self):
        credits = {
            stem: {'text': text, 'fit': 4}
            for stem, text in [
                ('EB01-023', 'Aster Rue'),
                ('EB01-023_p1', 'Aster Rue Jr'),
                ('EB01-023_p2', 'ASTER RUE'),
                ('EB01-024', 'Aster Rue'),
            ]
        }
        credits['EB01-023_p1']['alternate'] = 'Aster Rue'
        product = {
            'id': '1',
            'name': 'カード(パラレル/illust：Aster Rue)',
            'reason': 'review',
            'model': 'EB01-023[EB04]',
            'code': 'EB01-023',
            'match': None,
            'candidates': [{'stem': s} for s in credits],
        }
        self.assertEqual(next(compare([product], credits))['hits'], ['EB01-023', 'EB01-023_p2'])
        product['name'] = 'カード(illustAster Rue)'
        self.assertEqual(next(compare([product], credits))['artist'], 'aster rue')
        product['name'] = 'ドン！！カード(illust:Aster Rue)'
        self.assertEqual(list(compare([product], credits)), [])
