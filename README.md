# One Piece Card Game Tracker

[Live site](https://dwaoi1.github.io/) · React 19 card browser, wishlist and Cardrush buying-price charts.

## Review prices

From the repository root, start the app with Node 24.

```sh
cd one_piece_app
npm ci
npm start
```

Open **Price Matching**. The default queue shows unresolved products with candidates. **Automatic** lets you audit existing links. **No candidates** includes listings without a usable model number and cards missing from the catalog. Search by product ID, model number, official filename stem, name or reason.

1. Compare the Cardrush photograph with the selected official PNG. Click an image to open it at full size. Look for art extending into the frame, changes in background, logos and foil treatments. The illustrator strip and parallel star area come from the official PNG. A missing star does not rule out an alternate.
2. Use **← / →** to change the print, **C** to confirm or **X** to exclude the listing. Use **J / K** to skip or go back, and **U** to undo the last decision. Skip cases you cannot establish. A score measures visual similarity, not a probability.
3. The browser keeps a local draft. **Export decisions** downloads the full `manual_links.json`, including previously published decisions. Review the diff before replacing `one_piece_scripts/manual_links.json`, especially if others have reviewed cards since you opened the page.
4. Run the offline build below and refresh the app. The builder never edits the decisions file. To return a product to automatic matching, remove its key from `links` and rebuild.

The file maps each product ID to an exact official filename stem. A JSON `null` explicitly excludes that product. A human can link two treatments to the same print if they should contribute to its price range. Duplicate keys, unknown products and links outside the product's official family stop the build.

## Rebuild from the repository

Use Python 3.11 or 3.12 from the repository root. The standard library is enough to rebuild prices from the checked-in measurements.

```sh
python one_piece_scripts/build_price_data.py
```

This reads every dated snapshot under `one_piece_scripts/cardrush_buying_prices/`, the official catalog and release HTML, PNGs, artwork measurements and human decisions. It writes two files in `one_piece_app/public/`.

- `price_review.json` lists every product, the ranked candidates, the selected stem or null, the reason and summary counts.
- `cardrush_price_history.json` contains daily prices keyed by exact PNG stem. A product with no link contributes no prices. Sealed, regional and gold-text prices stay separate within the selected print.

To measure new products or a changed official catalog, install the image and scraper dependencies and refresh before rebuilding.

```sh
python -m pip install -r one_piece_scripts/requirements.txt
python one_piece_scripts/remap_prices.py --fetch
python one_piece_scripts/build_price_data.py
```

For a full independent comparison, run `python one_piece_scripts/remap_prices.py --recompute --fetch` followed by the offline build. This can download thousands of files. It ignores previous scores and uses the original WebPs in the ignored `one_piece_scripts/.image_cache/`, fetching only missing files. Omit `--fetch` for a fully cached, offline recomputation. To refresh a replaced Cardrush image, move its WebP out of that cache before the full recomputation. Live files can change. SHA-256 hashes identify the inputs behind each score.

## How the link is chosen

The Cardrush number in `ocha_products/923.webp` identifies product `923`. The printed model number identifies a family such as `OP05-119`. The tracker uses exact stems such as `OP05-119_p1`. Suffixes may skip numbers, and a family can lack a bare stem.

- Earlier snapshots without photographs join a product only on a unique, exact combination of model, full listing name and rarity. Ambiguous and unpictured listings retain stable `text-` identifiers. Human decisions on those rows stay attached if a new photograph appears.
- `remap_prices.py` measures every official print of that model, including the base. It uses fixed-scale template alignment and normalized pixel correlations with OpenCV. The weighted score uses central art (35%), the median of nine local art patches (25%), fine detail (20%), side borders (15%) and the lower panel (5%). All measurements and hashes are in `artwork_scores.json`. There is no learned model or OCR.
- `build_price_data.py` requires a score of at least 58 and a 12-point lead when another candidate exists. Individual regions and color differences have additional limits in `check_match`. The normalized name, rarity and any explicit release such as `[OP11]` or `(PRB01版)` must agree. Release tags come from each official card's acquisition information in `html_files/`.
- Missing evidence, close results, contradictory metadata and competing automatic claims for one print and edition go to review. The matcher never pairs by variant count, suffix order or price. Same-art reprints, packaging, tiny marks and scans of missing editions can still fool pixel comparisons. Human decisions take precedence.

## Verification

```sh
python -m unittest discover -s one_piece_scripts
python one_piece_scripts/verify_artwork.py
cd one_piece_app
CI=true npm test -- --watchAll=false --runInBand
npm run build
```

The image check resizes, tilts, darkens and JPEG-compresses every seventh official print in multi-print families. It also tries an unrelated reference under the expected metadata. These controlled tests measure robustness on known inputs. Actual Cardrush accuracy needs independently reviewed links.

See [ARCHITECTURE.md](ARCHITECTURE.md) for scrape, deployment and image-loading details.
