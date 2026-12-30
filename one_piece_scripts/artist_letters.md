# Offline illustrator matching

Run from the repository root on Windows with NumPy, OpenCV, Pillow, Yu Gothic
Medium and Arial installed. The three scripts write local `temp_artist_*.json`
reports. They leave the app's price mappings untouched.

```powershell
python one_piece_scripts/artist_letters.py --version 10 --workers 6
python one_piece_scripts/artist_join.py --version 10
python one_piece_scripts/artist_verify.py --version 10
python one_piece_scripts/artist_review.py
python -m unittest discover -s one_piece_scripts -p test_artist_letters.py -v
```

1. `artist_letters` reads each PNG independently. It rotates the credit strip,
   isolates ink in both polarities and fits variable-width glyphs rendered from
   fonts. V7 reconstructs the line, V8 checks the pencil icon, baseline and
   individual strokes, and V9 checks narrow strokes and clips saturated ink for
   the reconstruction score. V10 compares adjacent slots against the same
   baseline and letter height, checking dots, ascenders, descenders and gaps
   for evidence of merged or split letters before reconstruction.
   `raw` retains the line before role and punctuation
   cleanup. `text` is the cleaned transcription. `fit` measures reconstruction
   support, not probability. Pass one or more card stems as positional arguments
   to inspect a few reads without replacing the full report.
2. `artist_join` compares finished reads with the `illust:` labels in
   `price_review.json`. The `join` report lists exact same-code hits after
   Unicode, case and whitespace normalization, with a minimum fit of 2.
   The `names` report (V8 onward) compares against all parsed listing spellings
   without filtering by card number. V9 rejects fuzzy matches whose glyph path
   fits the image substantially worse than the decoded text. The missing-name
   check repeats the comparison with the expected spelling removed per mapped
   listing. Those results never replace the normal predictions.
3. `artist_verify` (V8 onward) independently ranks the listing's same-code
   candidates by glyph fit and transcription similarity. `top` is a diagnostic
   ranking. `artistPick` preserves the previous artist-only suggestion for
   comparison. For `suggestion`, require the exact card number, compatible
   name, release, rarity and treatment, then a clear artwork winner with
   adequate detail, frame, lower panel and color agreement. The artist pick
   must support that winner. Competing claims in the same price group block
   the suggestion. `withheld` records the first failed check. Review thresholds
   are less strict than automatic pricing. No review result feeds into scoring.

4. Open `temp_artist_review.html` in the repository root. Suggestions shows
   unmapped listings that pass these checks. Earlier decisions on withheld
   candidates remain visible under **Show saved decisions** and in the export.
   Check the artwork and finish before approving.
   If only the 未開封 tag differs and both listings point to the same PNG,
   the unopened listing shares the opened listing's decision or existing match.
   The export records `inheritedFrom` for these links and preserves individual
   decisions. Sealed and opened prices remain separate.
   Rejections and follow-ups leave the listing unmapped. DON!! cards are
   excluded from the artist comparison. The credit queue
   groups spelling differences and low-confidence reads by PNG. Capitalization
   is ignored. Matching names with a fit below 2 appear as “Low confidence only”.
   The print queue compares the artwork for each disputed listing. Decisions
   are saved independently in browser storage. Export downloads a JSON file
   with `credit` keyed by PNG stem and `print` and `suggestion` keyed by listing ID.
   `artist_review_decisions.json` holds the imported export. Regenerating the
   page restores decisions whose original OCR text or print still matches.
   Decisions saved in the browser take precedence. No script automatically
   applies these decisions to the app.

Use the same `--version` across the first three commands. The review page uses V10.
V1–V6 support the exact join.
Existing mappings are evaluation labels, not verified transcriptions. Count
abstentions as misses. Repeated listings can share a PNG, and printed names,
role credits and listing spellings sometimes differ. The benchmark was used
for iteration, so its agreement rates do not estimate held-out accuracy.

### V10 benchmark

On the original 992 mapped listings, V9 had 888 exact same-code hits and V10 had 945.
Parsing `illust` without a colon adds one mapped and one unmapped product.
The expanded comparison has 946 exact hits on 993 mapped listings.
Counting each distinct PNG/name pair only once gives 881/923 for V10.
Comparing just the letters in `text` and the listing token (ignoring the fit
cutoff, numbers, punctuation and spaces) gives 899/992 for V9 and 951/992
for V10. This comparison uses the decoded text before `match_names`.
