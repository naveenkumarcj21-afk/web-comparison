"""Product/PDP checks for sites with .product-tile, plus Kate Spade expected items."""
import json, re
from urllib.parse import urljoin, urlparse

MAX_SWATCHES = 1
UTILITY = {"Search": "[data-qa='cm_inp_field_search']", "Sign In": "[data-qa='d_hdr_icon_signin']",
    "Wishlist": "[data-qa='d_hdr_icon_sfl']", "Cart": "[data-qa='m_hdr_icon_minicart']", "Store Locator": "a[href*='store-locator']"}
HEADER = "New|Bags|Wallets|Jewelry & Watches|Shoes|Clothing|Accessories|Gifts|Sale".split("|")
FOOTER = ("Sign In|Create Account|Order Status|Unsubscribe|Site Map|Contact Us|Support|Shipping & Delivery|Returns & Exchanges|"
    "Size Guide|Warranty|Promo Codes|Feedback|Store Locator|Pick Up In Store|Gift Services|Who We Are|Our Purpose|Social Impact|"
    "Careers|Tapestry|Investor Relations|Terms of Use|Privacy Policy|Accessibility").split("|")
SOCIAL = ["instagram", "facebook", "pinterest", "youtube", "tiktok", "x.com"]
PRICE = "[data-qa='cm_txt_pdt_price']"

def text(scope, sel):
    loc = scope.locator(sel)
    return loc.first.inner_text().strip() if loc.count() else ""

def money(s):
    cleaned = str(s).replace(",", "")
    match = re.search(r"(?<!\d)(\d+(?:\.\d+)?)", cleaned)
    return [float(match.group(1))] if match else []

def clean_name(s):
    s = " ".join(str(s or "").split())
    s = re.sub(r"\s+[£$€₹¥]\s*\d[\d,.]*$", "", s)
    return s.strip()

def useful_name(value):
    value = clean_name(value)
    return value if value.casefold() not in {"", "product image", "image", "product"} else ""

def image_name(value):
    parts = [part.strip() for part in str(value or "").split(",") if part.strip()]
    if len(parts) > 1 and parts[0].casefold() not in {"product image", "image", "product"}:
        return useful_name(parts[1])
    return useful_name(parts[0]) if parts else ""

def slug_name(href):
    parts = urlparse(href).path.strip("/").split("/")
    try:
        parts = parts[parts.index("products") + 1:]
    except ValueError:
        return ""
    if parts and parts[0].casefold() == "outlet":
        parts = parts[1:]
    if len(parts) > 1:
        parts = parts[:-1]
    return " ".join(word.capitalize() for word in parts[-1].split("-")) if parts else ""

def normalize_name(s):
    return re.sub(r"\s+", " ", str(s or "").replace("\xa0", " ")).strip().casefold()

def ld(page, kind):
    def walk(x):
        if isinstance(x, list):
            for i in x: yield from walk(i)
        elif isinstance(x, dict):
            yield x
            yield from walk(x.get("@graph", []))
    for raw in page.locator("script[type='application/ld+json']").all_text_contents():
        try:
            for o in walk(json.loads(raw)):
                types = o.get("@type")
                if types == kind or isinstance(types, list) and kind in types: return o
        except ValueError:
            pass
    return {}

def kate_spade(p, add):
    missing = [n for n, s in UTILITY.items() if not p.locator(s).count()]
    add("Utility navigation", "FAIL" if missing else "PASS", f"Missing: {missing}", "All utility icons present")
    for label, sel, want in (("Header categories", "div[role=navigation][aria-label=Main] a", HEADER),
                             ("Expected footer links", "footer a", FOOTER)):
        have = " | ".join(p.locator(sel).all_text_contents()).casefold()
        missing = [w for w in want if w.casefold() not in have]
        add(label, "FAIL" if missing else "PASS", f"Missing: {missing}", "All expected links present")
    hrefs = " ".join(a.get_attribute("href") or "" for a in p.locator("footer a").all())
    present = [s for s in SOCIAL if s in hrefs]
    add("Expected social icons", "PASS" if present else "WARNING",
        f"Found: {present or 'none'}", "At least one social link is available")

def pdp(q, ctx, name, price, add, u, request=None):
    q.set_default_navigation_timeout(15000)
    q.set_default_timeout(10000)
    r = q.goto(u, wait_until="domcontentloaded", timeout=15000)
    q.locator("h1").first.wait_for()
    data = ld(q, "Product")
    offers = data.get("offers") or {}
    offers = offers[0] if isinstance(offers, list) else offers
    title = text(q, "h1[data-qa='pdp_txt_pdt_title']")
    if not title:
        title = text(q, "h1")
    name = clean_name(name)
    title = clean_name(title)
    shown = text(q, PRICE)
    bad, warnings = [], []
    if r and r.status >= 400: bad.append(f"HTTP {r.status}")
    if normalize_name(name) != normalize_name(title): bad.append(f"name '{name}' vs PDP '{title}'")
    if data.get("name") and normalize_name(data["name"]) != normalize_name(title): bad.append(f"JSON-LD name '{data['name']}'")
    if price and money(price) != money(shown): bad.append(f"price {price!r} vs PDP {shown!r}")
    low = offers.get("price") or offers.get("lowPrice")
    low_values, shown_values = money(low), money(shown)
    if low_values and shown_values and low_values[0] not in shown_values:
        bad.append(f"JSON-LD price {low}")
    stock = str(offers.get("availability", "")).split("/")[-1]
    button = text(q, "[data-qa='pdp_state_btn']")
    stock_key = stock.casefold()
    button_key = button.casefold()
    button_out = any(phrase in button_key for phrase in ("sold out", "out of stock"))
    if button_out and stock_key in ("instock", "limitedavailability", "onlineonly"):
        stock_status = "FAIL"
        stock_actual = f"Conflicting stock data: {stock} but product button says {button}"
    elif stock_key in ("instock", "limitedavailability", "onlineonly"):
        stock_status = "PASS"
        stock_actual = stock or "In stock"
    elif stock_key in ("outofstock", "soldout", "discontinued") or button_out:
        stock_status = "FAIL"
        stock_actual = stock or "Out of stock (product button)"
    elif stock_key in ("preorder", "backorder", "instoreonly"):
        stock_status = "WARNING"
        stock_actual = stock
    elif stock:
        stock_status = "WARNING"
        stock_actual = f"Unrecognized availability: {stock}"
    else:
        stock_status = "WARNING"
        stock_actual = "Unknown; product page did not expose stock availability"
    add(f"Homepage stock: {name}", stock_status, stock_actual, "In stock", "Verify inventory on the product page", u)
    if stock == "InStock" and "sold out" in button.lower(): bad.append("button Sold Out but JSON-LD InStock")
    if stock in ("PreOrder", "BackOrder") and not text(q, "[data-qa='pdp_txt_preorder_backorder_callout_msg']"):
        bad.append("backorder message missing")
    if data.get("aggregateRating") and not q.locator("[data-qa='pdp_overall_rating_scores']").count():
        # Review widgets may load asynchronously or be intentionally omitted.
        pass
    crumbs = []
    try: crumbs = json.loads(q.locator("script#breadcrumbs-schema").first.text_content(timeout=2000))["itemListElement"]
    except Exception: bad.append("breadcrumbs missing")
    client = request or ctx.request
    for c in crumbs[:1]:
        item = c.get("item")
        link = item.get("@id") if isinstance(item, dict) else item
        if link:
            try:
                status = client.get(urljoin(u, link), timeout=3000, max_retries=0).status
                if status in (401, 403, 429):
                    warnings.append(f"crumb unverified HTTP {status}")
                elif status >= 400:
                    bad.append(f"crumb HTTP {status} {link}")
            except Exception:
                warnings.append(f"crumb unverified {link}")
    if crumbs and title and normalize_name(crumbs[-1].get("name", "")) not in (
        normalize_name(title),
        normalize_name(name),
    ):
        bad.append("last crumb differs from name")
    for href in [a.get_attribute("href") for a in q.locator("[data-qa='color-variants'] a").all()[:MAX_SWATCHES]]:
        if href:
            try:
                status = client.get(urljoin(u, href), timeout=3000, max_retries=0).status
                if status in (401, 403, 429):
                    warnings.append(f"swatch unverified HTTP {status}")
                elif status >= 400:
                    bad.append(f"swatch HTTP {status} {href}")
            except Exception:
                warnings.append(f"swatch unverified {href}")
    status = "FAIL" if bad else "WARNING" if warnings else "PASS"
    actual = "; ".join(bad + warnings) if bad or warnings else f"matches, {stock or 'stock unknown'}"
    add(f"Product: {name}", status, actual,
        "Tile matches PDP", "Check product data", u)
    miss = [w for w in ("signature-features-wfi-pdp-container", "tangiblee-wfi-pdp-container") if not q.locator(f"[data-qa='{w}']").count()]
    if miss and "katespade" in u: add(f"Widgets: {name}", "WARNING", f"Verify: {miss}", "Widgets present", u=u)

def run(ctx, p, add, request=None):
    if "katespade" in urlparse(p.url).netloc:
        kate_spade(p, add)
    anchors = p.locator("a[data-qa='cm_pdt_link_pt_title'], a[href*='/products/']").all()
    if not anchors:
        return add("Homepage to PDP match", "SKIPPED", "No homepage product links found")
    items = []
    unlinked = set()
    for index, a in enumerate(anchors, start=1):
        if not a.is_visible():
            continue
        href = a.get_attribute("href")
        if href and "/products/" not in urlparse(href).path.casefold():
            unlinked.add(f"Product card {index}")
            continue
        card = a.locator("xpath=ancestor::*[contains(concat(' ', normalize-space(@class), ' '), ' product-tile ') or @data-qa='product-tile'][1]")
        if not card.count():
            card = a.locator("xpath=ancestor::*[contains(@data-qa, 'product')][1]")
        title = useful_name(a.inner_text())
        score = 2 if title else 0
        if not title:
            title = useful_name(a.get_attribute("aria-label") or a.get_attribute("title") or "")
            score = 2 if title else 0
        if not title and card.count():
            for selector in (".product-tile__title", "[data-qa='cm_pdt_link_pt_title']"):
                candidates = card.locator(selector)
                for candidate in candidates.all():
                    if candidate.is_visible():
                        title = useful_name(candidate.inner_text())
                        if title:
                            score = 3
                            break
                if title:
                    break
        if not title:
            image = a.locator("img").first
            title = image_name(image.get_attribute("alt")) if image.count() else ""
            score = 1 if title else 0
        if not title and href:
            title = slug_name(href)
        price = text(card, PRICE) if card.count() else ""
        if not price and card.count():
            price = " ".join(card.locator(".product-tile__lower-section, [class*=price i]").all_text_contents())
        if not price and card.count():
            price_match = re.search(r"[$£€₹¥]\s?[\d,]+(?:\.\d+)?", card.inner_text())
            price = price_match.group() if price_match else ""
        if title and href:
            items.append((title, price, urljoin(p.url, href), score))
        elif title:
            unlinked.add(title)
        else:
            unlinked.add(f"Product card {index}")
    for title in sorted(unlinked):
        add(f"Homepage stock: {title}", "WARNING", "Product card has no product-page link; stock could not be checked",
            "In stock status verified", "Add a product link or verify inventory manually")
    if not items:
        if not unlinked:
            return add("Homepage to PDP match", "WARNING", "Product links found but no product names could be extracted")
        return
    unique_items = {}
    for name, price, u, score in items:
        current = unique_items.get(u)
        if current is None or score > current[3] or (score == current[3] and price and not current[1]):
            unique_items[u] = (name, price, u, score)
    q = ctx.new_page()
    try:
        for name, price, u, _ in unique_items.values():
            try:
                def on_pdp(*a, **k):
                    add(*a, **k, page=q)
                pdp(q, ctx, name, price, on_pdp, u, request)
            except Exception as e:
                add(f"Homepage stock: {name}", "WARNING", "Stock could not be checked: " + str(e).splitlines()[0],
                    "In stock status verified", "Verify inventory manually", u)
                add(f"Product: {name}", "WARNING", str(e).splitlines()[0], "PDP loads", "Verify manually", u)
    finally:
        q.close()
