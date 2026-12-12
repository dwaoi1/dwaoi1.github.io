import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import cardrush_names as source


class Identifiers(unittest.TestCase):
    def test_model_and_explicit_release(self):
        for model, code, release in [
            ('OP05-119[OP11]', 'OP05-119', 'OP11'),
            ('OP01-120(PRB01版)', 'OP01-120', 'PRB01'),
            (' ＰＲＢ０２－００６［ＥＢ０４］ ', 'PRB02-006', 'EB04'),
            ('P-081', 'P-081', ''),
            ('OP09-108 ', 'OP09-108', ''),
            ('-', '', ''), ('P', '', ''), ('OP01-1', '', ''),
            ('OP05-119_p1', '', ''), ('OP05-119[OP11]x', '', ''),
            ('OP05-119[OP11', '', ''), ('xOP05-119', '', ''),
        ]:
            with self.subTest(model=model):
                label = source.Listing(model, 'ルフィ', 'SEC')
                self.assertEqual((label.code, label.release), (code, release))

    def test_product_id_requires_cardrush_photo_url(self):
        url = source.PHOTO_ROOT + '123.webp'
        self.assertEqual(source.product_id(url + '?v=2'), '123')
        for bad in ['', url.replace('media/', 'media.example/'), url + '.bak',
                    source.PHOTO_ROOT + 'x/123.webp', source.PHOTO_ROOT + '１２３.webp']:
            with self.subTest(url=bad):
                self.assertEqual(source.product_id(bad), '')

    def test_name_normalization_preserves_aliases(self):
        self.assertEqual(source.name_key('「Ｍｒ．３」　(ギャルディーノ)'),
                         source.name_key('Mr.3（ギャルディーノ）'))
        self.assertNotEqual(source.name_key('Mr.3(ギャルディーノ)'), source.name_key('Mr.3'))

    def test_price_groups(self):
        for label, group in [
            ('開封品/シリアル入り', 'base'), ('未開封', 'sealed'),
            ('未開封/ＡＳＩＡロゴ有', 'sealedAsia'), ('英語版/開封品', 'asia'),
            ('金文字', 'goldText'),
        ]:
            with self.subTest(label=label):
                self.assertEqual(source.price_group(f'ルフィ({label})'), group)


def row(**fields):
    return dict({'model_number': 'OP10-045', 'name': 'キャベンディッシュ(パラレル)',
                 'rarity': 'R/P', 'amount': '¥1,200'}, **fields)


class FileInputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def snapshot(self, day, *rows):
        path = self.root / day[:7] / f'{day}.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(rows), encoding='utf-8')

    def test_unique_historical_alias_bridges_to_renamed_product(self):
        url = source.PHOTO_ROOT + '123.webp'
        corrected = 'キャベンディッシュ(パラレル/青背景)'
        self.snapshot('2026-02-01', row(name=corrected, image=url, amount=900))
        self.snapshot('2026-01-01', row())
        self.snapshot('2026-01-02', row(image=url, amount='¥950'))
        products = source.load_products(self.root)
        self.assertEqual(set(products), {'123'})
        item = products['123']
        self.assertEqual(item.listing.name, corrected)
        self.assertEqual({alias.name for alias in item.aliases}, {row()['name'], corrected})
        self.assertEqual(item.prices, [('2026-01-01', 1200), ('2026-01-02', 950),
                                       ('2026-02-01', 900)])

    def test_ambiguous_alias_stays_separate(self):
        self.snapshot('2026-01-01', row())
        self.snapshot('2026-01-02', row(image=source.PHOTO_ROOT + '1.webp'))
        self.snapshot('2026-01-03', row(image=source.PHOTO_ROOT + '2.webp'))
        products = source.load_products(self.root)
        unknown, = set(products) - {'1', '2'}
        self.assertTrue(unknown.startswith('text-'))
        self.assertEqual(products[unknown].prices, [('2026-01-01', 1200)])
        self.assertEqual(len(products['1'].prices), 1)
        self.assertEqual(len(products['2'].prices), 1)
        self.assertEqual(products, source.load_products(self.root))

    def test_manual_decision_on_old_label_stays_when_new_photo_arrives(self):
        self.snapshot('2026-01-01', row())
        old_id, = source.load_products(self.root)
        self.snapshot('2026-01-02', row(image=source.PHOTO_ROOT + '1.webp'))
        products = source.load_products(self.root, preserved={old_id: None})
        self.assertEqual(products[old_id].prices, [('2026-01-01', 1200)])
        self.assertEqual(products['1'].prices, [('2026-01-02', 1200)])

    def test_no_partial_label_bridge_or_malformed_photo_fallback(self):
        self.snapshot('2026-01-01', row(model_number='OP10-045[OP16]'),
                      row(name='キャベンディッシュ'), row(rarity='R'),
                      row(image='https://example.org/1.webp'))
        self.snapshot('2026-01-02', row(image=source.PHOTO_ROOT + '1.webp'))
        products = source.load_products(self.root)
        self.assertEqual(len(products), 5)
        self.assertEqual(products['1'].prices, [('2026-01-02', 1200)])

    def test_invalid_snapshot_rejected(self):
        for rows in ([], [row(amount='¥-10')], [row(amount='')], [row(amount='¥1,2,3')]):
            with self.subTest(rows=rows):
                self.snapshot('2026-01-01', *rows)
                with self.assertRaises(ValueError):
                    source.load_products(self.root)

    def test_release_belongs_to_specific_official_picture(self):
        html = self.root / 'html_files'
        html.mkdir()
        (html / 'japan_series_550106.html').write_text(
            '<dl class="modalCol" id="OP05-091">【OP-05】</dl>'
            '<dl class="modalCol" id="OP05-091_p2">'
            '<div class="getInfo"><h3>入手情報</h3>【OP-06】</div></dl>', encoding='utf-8')
        cards = [{'Character': 'レベッカ', 'Rarity': rarity,
                  'Picture': f'https://example.org/OP05-091{suffix}.png?261016'}
                 for suffix, rarity in [('', 'SR'), ('_p2', 'SPカード')]]
        source.write_json(self.root / 'one_piece_cards.json', cards)
        with patch.object(source, 'HERE', self.root):
            family = source.load_catalog()['OP05-091']
        self.assertEqual(family['OP05-091']['release'], '')
        self.assertEqual(family['OP05-091_p2']['release'], 'OP06')

    def test_invalid_existing_or_new_json_never_replaces_file(self):
        path = self.root / 'decisions.json'
        for original, new in [(b'{"broken":', {}), (b'{"valid":true}', float('nan'))]:
            with self.subTest(original=original):
                path.write_bytes(original)
                with self.assertRaises(ValueError):
                    source.write_json(path, new)
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(list(self.root.iterdir()), [path])

    def test_malformed_second_output_stops_both_writes(self):
        first, second = self.root / 'review.json', self.root / 'history.json'
        first.write_text('{"original":true}')
        second.write_text('{')
        with self.assertRaises(ValueError):
            source.write_outputs({first: {}, second: {}})
        self.assertEqual(first.read_text(), '{"original":true}')
        self.assertEqual(second.read_text(), '{')
