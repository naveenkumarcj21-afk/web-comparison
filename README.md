# Web Experience SRE Portal

Python 3.11+. Run `setup.bat`, then `run.bat`, and open <http://localhost:8000>.

The portal has two modes:

- **Validate website** runs the quality checks on one homepage.
- **Compare websites** compares two homepages and also runs the validator on them.

## Validator: one website

### Step-by-step run

1. Select **Validate website** and enter the site's homepage URL.
2. Choose **Headed** if the site blocks or behaves differently in headless mode. Choose **Mobile** to use a Pixel 7 browser profile; otherwise the viewport is 1440 × 900.
3. Start the run. The app launches Chromium with Playwright, opens the URL, and reports the current check in the progress view.
4. The page is scrolled to stimulate lazy loading, then returned to the top. A failed HTTP response or an access-denied page can stop the run with an error.
5. Homepage, media, product, navigation, footer, and link checks run. A failed individual check does not stop the remaining checks.
6. Results include each check's status, observed value, expected value, suggested action, and a screenshot when one can be captured.

### What the validator checks

#### Homepage content and layout

- Looks for the homepage hero/banner and the global promo banner.
- Checks whether the global banner is above the navigation and has links.
- Tests promo/banner rotation and visible carousel controls. Where there are no controls, it may wait briefly to see whether the content rotates automatically.
- Counts product/category tiles and looks for displayed prices.
- Checks rendered images, including lazy `data-src` assets, and reports missing or failed image sources.
- Measures horizontal overflow to catch content wider than the viewport.

#### Video

- Attempts to play and pause each visible video.
- Tests visible custom play/pause controls by checking whether video state or the control label changes in both directions.
- Closeable marketing overlays may be dismissed if they block interaction. The validator does not accept or reject cookie choices automatically.
- If media is unsupported or an overlay prevents a reliable test, the result may be a warning rather than a confirmed control failure.

#### Homepage product inventory

1. Collects visible homepage product links that use the product-title selector or link directly to a `/products/` URL.
2. Extracts a name and a price from the card when available. It can fall back to image alt text or the product URL when a card has no usable title.
3. Deduplicates repeated links to the same product.
4. Opens those direct product detail pages (PDPs), compares the tile name with the PDP heading and product structured data, and compares prices only when the homepage card exposed a price.
5. Reads inventory from product availability data and the PDP purchase button. In-stock products pass; out-of-stock or conflicting stock information fails; preorder, unknown, and unverifiable states are reported as warnings.
6. Checks product breadcrumbs and a color variant where present. Access-denied or rate-limited link probes are treated as unverified, not as definite broken links.

The product check is intentionally **homepage-only**: it does not follow category or product-listing (PLP) pages to find more items. A homepage card without a usable PDP link is reported as unverifiable for stock.

#### Navigation and footer

- On desktop, discovers Tier 1 menu entries and attempts to discover Tier 2/Tier 3 entries. Coach's drawer navigation is also compared with category paths found in the page data.
- Direct navigation links are not treated as inaccessible merely because they do not open a hover menu. Unnamed or inaccessible menu controls can still be reported.
- Checks that a footer exists and contains social links. Kate Spade has additional checks for utility navigation, expected header/footer labels, and social links.
- Mobile menu discovery is currently skipped.

#### Homepage links

- Checks rendered homepage anchors and links found during navigation discovery for missing or placeholder destinations.
- Deduplicates HTTP(S) destinations and sends parallel HTTP requests (up to 8 workers).
- Retries blocked same-origin links through the loaded browser session, which can use the site's existing browser state.
- Treats broken internal destinations and known error pages as failures. External blocks, timeouts, and HTTP 401/403/429 responses are warnings because automated access does not prove that the destination is broken.

## Comparison: two websites

### Step-by-step run

1. Select **Compare websites** and enter Website A and Website B URLs.
2. Choose **Headed** and **Mobile** as needed. The same browser profile and viewport choices apply to both pages.
3. Start the run. The app opens both pages in Chromium and captures full-page screenshots.
4. It compares appearance, homepage content, and navigation, then runs the validator on both sites when the URLs are different.
5. The report shows comparison findings plus detailed validation rows labelled `[A]` and `[B]`.

### What the comparison measures

- **Visual appearance:** aligns the two screenshots to a common canvas, marks pixels with a grayscale difference above 30, and highlights those pixels in red. If more than 1% of the image area differs, the result is a warning. Different page heights are included in the finding.
- **Homepage content:** compares sets of visible text lines, link text and paths, image filenames, video filenames, and footer links. It reports items found only on A or only on B.
- **Navigation:** compares the discovered Tier 1–3 menu paths and reports which paths occur only on each site.
- **Validation results:** for different sites, runs the same validation suite on both and calls out checks whose statuses differ. Full per-site results are included even when their statuses match.

### When both inputs are the same site

The app canonicalizes URLs before deciding whether they are the same: it ignores `www`, a trailing slash, and common tracking parameters (`utm_*`, `gclid`, `fbclid`, and `rrec`). It still opens two page loads and compares their screenshots, content, and desktop navigation, but runs the detailed validator once to avoid duplicating the slower product and link checks. On mobile, navigation comparison is skipped because mobile menu discovery is unsupported.

## Results, options, and troubleshooting

- **PASS** means the check met its expectation. **WARNING** means it was incomplete, unavailable, or detected a difference that needs review. **FAIL** means a check found a confirmed issue. **SKIPPED** means the check is not applicable or is not supported in that mode.
- Non-pass results include a screenshot when possible. Comparison runs also provide Website A, Website B, and red-highlighted difference screenshots.
- Progress shows the current check. Results are held in memory until the app restarts; use the portal's HTML or JSON export actions to save them.
- Run screenshots are stored under `runs/<id>/`. Debug output is written to `debug.log`.
- Check selectors are maintained in `checks.py` (`SEL`); Coach-specific drawer navigation is in `nav.py`, and homepage product/PDP checks are in `retail.py`.
- `SRE_TIMEOUT` sets the timeout in milliseconds (default `30000`). `SRE_RETRIES` sets homepage navigation retries (default `2`).
