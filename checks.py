import os, re, logging, difflib, pathlib, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urljoin, urlparse, urlsplit, urlunsplit, parse_qsl, urlencode
from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright
import nav, retail

RUNS = pathlib.Path(__file__).resolve().parent / "runs"
T = int(os.getenv("SRE_TIMEOUT", 30000))
RETRY = int(os.getenv("SRE_RETRIES", 2))
LINK_WORKERS = 8
SEL = {
 "t1": ['[data-qa="newNav_T1_menuItem"]',
        'header nav > ul > li > a, header nav > ul > li > button',
        'header [role=navigation] a, header [role=navigation] button',
        'header nav a, header nav button',
        'nav [role=menuitem]'],
 "promo": ['[data-qa="promo_banner_header"]', 'header [class*="header-promo" i]', 'header [class*="announcement" i]'],
 "hero": ['[data-qa="site_promo_content-card_wrapper"]', '[class*="hero" i]', 'main [class*="banner" i]'],
 "carousel": ['[aria-roledescription="carousel"]', '[class*="carousel" i]', '.swiper'],
 "next": ['button[aria-label*="next" i]', '[data-qa*="next" i]', '.swiper-button-next', '.splide__arrow--next'],
 "previous": ['button[aria-label*="previous" i]', 'button[aria-label*="prev" i]', '[data-qa*="prev" i]', '.swiper-button-prev', '.splide__arrow--prev'],
 "toggle": ['.ac-toggle-playback', 'button[aria-label*="pause" i]', 'button[aria-label*="play" i]'],
 "tile": ['[data-qa*="product" i]', '[class*="product-tile" i]', '[class*="category" i] a'],
 "footer": ['footer', '[role=contentinfo]'],
}
BAD = re.compile(r"\b(404|500|502|503|oops|woops|page not found|we couldn't find that page|something went wrong|sold out|access denied)\b", re.I)

def _http_link_result(url):
    req = urllib.request.Request(url, headers={"User-Agent": "WebExperienceSRE/1.0", "Accept": "text/html,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=min(T, 3000) / 1000) as response:
            status = response.status
            body = response.read(65536)
    except urllib.error.HTTPError as error:
        status = error.code
        body = error.read(65536)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return None, "", str(error)
    text = body.decode("utf-8", errors="replace")
    title = " ".join(re.findall(r"<(?:title|h1)[^>]*>([^<]*)", text, re.I))
    return status, title, ""

def _browser_link_results(p, urls):
    return p.evaluate("""async urls => {
      const results = {};
      let next = 0;
      const worker = async () => {
        while (next < urls.length) {
          const url = urls[next++];
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(), 4000);
          try {
            const response = await fetch(url, {
              credentials: "include", redirect: "follow", signal: controller.signal
            });
            let body = "";
            if ((response.headers.get("content-type") || "").includes("text/html") && response.body) {
              const reader = response.body.getReader();
              const chunks = [];
              let size = 0;
              while (size < 65536) {
                const part = await reader.read();
                if (part.done) break;
                const chunk = part.value.subarray(0, 65536 - size);
                chunks.push(chunk);
                size += chunk.length;
              }
              if (size >= 65536) await reader.cancel();
              const bytes = new Uint8Array(size);
              let offset = 0;
              for (const chunk of chunks) {
                bytes.set(chunk, offset);
                offset += chunk.length;
              }
              body = new TextDecoder().decode(bytes);
            }
            const match = body.match(/<(?:title|h1)[^>]*>([^<]*)/i);
            results[url] = {status: response.status, title: match ? match[1] : "", error: ""};
          } catch (error) {
            results[url] = {status: null, title: "", error: String(error)};
          } finally {
            clearTimeout(timer);
          }
        }
      };
      await Promise.all(Array.from({length: Math.min(8, urls.length)}, worker));
      return results;
    }""", urls)

def first(p, key):
    fallback = None
    for s in SEL[key]:
        loc = p.locator(s)
        if loc.count():
            if fallback is None:
                fallback = loc
            if any(loc.nth(i).is_visible() for i in range(loc.count())):
                return loc
    return fallback

def shot(p, d, name, el=None):
    f = d / f"{name}.png"
    try:
        (el or p).screenshot(path=f, timeout=8000)
    except Exception:
        try: p.screenshot(path=f)
        except Exception: return None
    return f"/runs/{d.name}/{f.name}"

def dismiss_overlays(p):
    overlay_selector = '[role="dialog"]:visible, [aria-modal="true"]:visible'
    overlays = p.locator(overlay_selector)
    if not overlays.count():
        return "none"
    close_selectors = (
        'button[aria-label*="close" i]', 'button[title*="close" i]',
        'button[class*="close" i]', '[role="button"][aria-label*="close" i]',
    )
    for i in range(overlays.count()):
        overlay = overlays.nth(i)
        for selector in close_selectors:
            buttons = overlay.locator(selector)
            for j in range(buttons.count()):
                button = buttons.nth(j)
                if not button.is_visible():
                    continue
                try:
                    button.click(timeout=1500)
                    p.wait_for_timeout(300)
                    if not p.locator(overlay_selector).count():
                        return "dismissed"
                except Exception:
                    continue
    return "blocked"

def open_page(ctx, url):
    p = ctx.new_page()
    p.set_default_timeout(T)
    r = None
    for i in range(RETRY + 1):
        try:
            r = p.goto(url, wait_until="domcontentloaded", timeout=min(T, 15000))
            break
        except Exception:
            if i == RETRY: raise
    p.wait_for_timeout(1200)
    if (r and r.status >= 400) or BAD.search(p.title()):
        raise RuntimeError(f"Homepage blocked or failed: HTTP {r.status if r else '?'} '{p.title()}'. Try headed mode.")
    for _ in range(10):
        p.mouse.wheel(0, 900); p.wait_for_timeout(100)
    p.evaluate("scrollTo(0,0)"); p.wait_for_timeout(300)
    return p

def canonical_url(url):
    parts = urlsplit(str(url))
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    port = parts.port
    netloc = host if not port or port in (80, 443) else f"{host}:{port}"
    ignored = {"gclid", "fbclid", "rrec"}
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_") and k.lower() not in ignored))
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), netloc, path, query, ""))

LINKS = """()=>[...document.querySelectorAll('a')].filter(a=>a.getClientRects().length&&getComputedStyle(a).visibility!='hidden')
.map(a=>({t:(a.innerText||a.ariaLabel||a.querySelector('img')?.alt||'').trim().replace(/\\s+/g,' '),h:a.getAttribute('href')||''}))"""

def visible(p):
    return {(x["t"], x["h"]): x for x in p.evaluate(LINKS)}

def hover(p, el):
    try:
        el.hover(timeout=4000); p.wait_for_timeout(700); return True
    except Exception:
        return False

def in_viewport(p, el):
    box = el.bounding_box()
    if not box:
        return False
    viewport = p.evaluate("({width: innerWidth, height: innerHeight})")
    return (
        box["x"] < viewport["width"] and box["x"] + box["width"] > 0
        and box["y"] < viewport["height"] and box["y"] + box["height"] > 0
    )

def navigation(p):
    if p.locator('[data-qa="newNav_T1_menuItem"]').count():
        return nav.coach(p)
    return generic_nav(p)

def generic_nav(p):
    """Diff visible links after each hover, so portal-rendered menus are caught."""
    tree, issues = [], []
    items = first(p, "t1")
    if not items: return tree, ["No Tier 1 menu found"]
    base = visible(p)
    for i in range(items.count()):
        el = items.nth(i)
        if not el.is_visible() or not in_viewport(p, el): continue
        name = el.inner_text().strip() or el.get_attribute("aria-label") or el.get_attribute("title") or ""
        if not name:
            issues.append("Unnamed Tier 1 menu item")
            continue
        node = {"name": name, "href": el.get_attribute("href"), "children": []}
        tree.append(node)
        p.mouse.move(1, 600); p.keyboard.press("Escape"); p.wait_for_timeout(300)
        hovered = hover(p, el)
        new = {k: v for k, v in visible(p).items() if k not in base}
        can_click = (
            el.evaluate("e=>e.tagName") == "BUTTON"
            or el.get_attribute("role") == "button"
            or el.get_attribute("aria-expanded") is not None
        )
        if (not hovered or not new) and can_click:
            try: el.click(timeout=4000); p.wait_for_timeout(700)
            except Exception: pass
            new = {k: v for k, v in visible(p).items() if k not in base}
        if not new and el.evaluate("e=>e.tagName") == "A" and el.get_attribute("href"):
            continue
        if not new:
            issues.append(f"Inaccessible: {name}")
            continue
        seen = set(new)
        for (t, h) in new:
            child = {"name": t, "href": h, "children": []}
            node["children"].append(child)
            link = p.locator(f'a[href="{h}"]:visible').first if h and '"' not in h else None
            if not link or not link.count(): continue
            # move horizontally first, then down, so the menu stays open
            box, top = link.bounding_box(), el.bounding_box()
            if box and top: p.mouse.move(box["x"] + 3, top["y"] + top["height"] - 2)
            if not hover(p, link):
                hover(p, el); issues.append(f"Inaccessible: {name} > {t}"); continue
            for k in visible(p):
                if k not in base and k not in seen:
                    seen.add(k); child["children"].append({"name": k[0], "href": k[1]})
    return tree, issues

def validate(ctx, p, url, d, mobile, tag="s", progress=None, request=None, link_cache=None):
    out = []
    def add(name, status, actual="", expected="", fix="", u=url, img=None, page=None):
        if status != "PASS" and not img: img = shot(page or p, d, f"{tag}{len(out)}")
        out.append(dict(name=name, status=status, actual=actual, expected=expected, fix=fix, url=u, screenshot=img))
    def scenario(name, fn):
        if progress:
            progress(name)
        try: fn(name)
        except Exception as e:
            logging.exception(name)
            add(name, "WARNING", "Check could not complete: " + str(e).splitlines()[0], fix="Verify manually; see debug.log")

    def present(key, label):
        def fn(n):
            loc = first(p, key)
            vis = [i for i in range(loc.count()) if loc.nth(i).is_visible()] if loc else []
            add(n, "PASS" if vis else "WARNING", f"{len(vis)} visible", f"{label} displayed", "Check CMS content or selector")
        return fn

    def rotate(key):
        def fn(n):
            loc = first(p, key)
            if not loc: return add(n, "SKIPPED", "Not found")
            box = next((loc.nth(i) for i in range(loc.count()) if loc.nth(i).is_visible()), None)
            if not box: return add(n, "SKIPPED", "No visible carousel found")
            scope = box.locator("xpath=..")
            outcomes = {}
            for direction, selectors in (("previous", SEL["previous"]), ("next", SEL["next"])):
                control = None
                for container in (box, scope):
                    for selector in selectors:
                        choices = container.locator(selector)
                        for i in range(choices.count()):
                            if choices.nth(i).is_visible():
                                control = choices.nth(i)
                                break
                        if control:
                            break
                    if control:
                        break
                if not control:
                    outcomes[direction] = "not found"
                    continue
                before = box.inner_text() + box.inner_html()
                try:
                    control.click(timeout=4000)
                    p.wait_for_timeout(1200)
                    outcomes[direction] = "changed" if box.inner_text() + box.inner_html() != before else "no change"
                except Exception as e:
                    outcomes[direction] = "click failed: " + str(e).splitlines()[0]
            tested = [value for value in outcomes.values() if value != "not found"]
            if not tested:
                box.scroll_into_view_if_needed()
                before = box.inner_text() + box.inner_html()
                p.wait_for_timeout(5000)
                status = "PASS" if box.inner_text() + box.inner_html() != before else "WARNING"
                actual = "Auto-rotated" if status == "PASS" else "No arrow controls or automatic rotation detected"
            else:
                complete = all(value == "changed" for value in outcomes.values())
                status = "PASS" if complete else "WARNING"
                actual = "; ".join(f"{key}: {value}" for key, value in outcomes.items())
            add(n, status, actual, "Banner/carousel rotates in both directions and links work",
                "Check banner controls and rotation")
        return fn

    def persistent_banner(n):
        loc = first(p, "promo")
        banner = next((loc.nth(i) for i in range(loc.count()) if loc.nth(i).is_visible()), None) if loc else None
        if not banner:
            return add(n, "WARNING", "No visible global promo banner found", "Banner above navigation with a working link",
                       "Check banner selector or homepage content")
        banner_box = banner.bounding_box()
        nav_locs = p.locator('[role="navigation"][aria-label="Main"], header nav')
        nav_loc = next((nav_locs.nth(i) for i in range(nav_locs.count()) if nav_locs.nth(i).is_visible()), None)
        nav_box = nav_loc.bounding_box() if nav_loc else None
        above_nav = bool(banner_box and nav_box and banner_box["y"] + banner_box["height"] <= nav_box["y"] + 2)
        hrefs = [a.get_attribute("href") for a in banner.locator("a[href]").all() if a.get_attribute("href")]
        if not hrefs:
            status = "WARNING"
            actual = "Banner is visible, but has no clickable link"
        elif not above_nav:
            status = "WARNING"
            position = (
                f"banner bottom {banner_box['y'] + banner_box['height']:.0f}px, navigation top {nav_box['y']:.0f}px"
                if banner_box and nav_box else "navigation position unavailable"
            )
            actual = f"Banner has {len(hrefs)} link(s), but its position above navigation could not be confirmed ({position})"
        else:
            status = "PASS"
            actual = f"Visible above navigation with {len(hrefs)} clickable link(s)"
        add(n, status, actual, "Global banner displays above navigation and links to a destination",
            "Check banner placement and link")

    def images(n):
        bad = p.evaluate("""async()=> {
          const images = [...document.images].filter(i=>i.getClientRects().length);
          return (await Promise.all(images.map(i=>new Promise(resolve=>{
            if(i.currentSrc&&i.complete&&i.naturalWidth){resolve(null);return}
            const raw=i.currentSrc||i.getAttribute('src')||i.getAttribute('data-src')||
              ((i.getAttribute('data-srcset')||'').split(',')[0]||'').trim().split(/\\s+/)[0];
            if(!raw){resolve('missing source: '+(i.alt||'unnamed image'));return}
            const probe=new Image();
            const timer=setTimeout(()=>resolve(new URL(raw,location.href).href+' (timeout)'),4000);
            probe.onload=()=>{clearTimeout(timer);resolve(null)};
            probe.onerror=()=>{clearTimeout(timer);resolve(new URL(raw,location.href).href)};
            probe.src=new URL(raw,location.href).href;
          })))).filter(Boolean);
        }""")
        add(n, "FAIL" if bad else "PASS", f"{len(set(bad))} broken {list(set(bad))[:5]}", "All images load", "Fix asset path or CDN")

    def overflow(n):
        px = p.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth")
        add(n, "FAIL" if px > 2 else "PASS", f"{px}px horizontal overflow", "No horizontal scrolling", "Fix the element wider than the viewport")

    def videos(n):
        dismiss_overlays(p)
        v = p.locator("video")
        ids = [i for i in range(v.count()) if v.nth(i).is_visible()]
        if not ids: return add(n, "SKIPPED", "No visible video")
        bad = []
        for i in ids:
            v.nth(i).scroll_into_view_if_needed()
            ok = v.nth(i).evaluate("""async v=>{v.muted=true;const started=await Promise.race([
              v.play().then(()=>true).catch(()=>false),new Promise(r=>setTimeout(()=>r(false),4000))]);
              if(!started){v.pause();return false}
              await new Promise(r=>setTimeout(r,1000));const a=v.currentTime>0;v.pause();return a&&v.paused}""")
            if not ok: bad.append(i + 1)
        add(n, "FAIL" if bad else "PASS", f"{len(ids)} videos, failed: {bad}", "Play and pause work", "Check video source and codec")

    def toggle(n):
        overlay_state = dismiss_overlays(p)
        videos = p.locator("video")
        visible_videos = []
        for i in range(videos.count()):
            video = videos.nth(i)
            if video.is_visible():
                video.scroll_into_view_if_needed()
                visible_videos.append(video)
        if not visible_videos:
            return add(n, "SKIPPED", "No visible video")

        custom_controls = p.locator(".ac-toggle-playback:visible")
        controls = custom_controls if custom_controls.count() else p.locator(
            ", ".join(selector + ":visible" for selector in SEL["toggle"] if not selector.startswith(".ac-toggle-playback"))
        )
        controls_to_test, seen = [], set()
        for i in range(controls.count()):
            control = controls.nth(i)
            if not control.is_visible():
                continue
            box = control.bounding_box()
            signature = (
                control.get_attribute("aria-label") or "",
                control.get_attribute("class") or "",
                round(box["x"]) if box else -1,
                round(box["y"]) if box else -1,
            )
            if signature not in seen:
                seen.add(signature)
                controls_to_test.append(control)
        if not controls_to_test:
            native = sum(1 for video in visible_videos if video.evaluate("v=>v.controls"))
            status = "WARNING" if native or overlay_state == "blocked" else "FAIL"
            actual = f"No accessible custom play/pause button found; native controls: {native}/{len(visible_videos)}"
            return add(n, status, actual, "Every visible video has working play/pause controls", "Check video control UI")

        failed, unavailable, observations = [], [], []
        def state(control):
            return control.evaluate("""e=>({
              label:e.getAttribute('aria-label')||'',
              videos:(()=>{let scope=e;while(scope&&!scope.querySelector('video'))scope=scope.parentElement;
                const videos=scope?[...scope.querySelectorAll('video')]:[...document.querySelectorAll('video')];
                return videos.map(v=>({
                paused:v.paused,ready:v.readyState,error:v.error&&v.error.code
                }));
              })()
            })""")
        def wait_for_transition(control, before):
            after = before
            for _ in range(15):
                p.wait_for_timeout(200)
                after = state(control)
                if after["label"] != before["label"] or [v["paused"] for v in after["videos"]] != [v["paused"] for v in before["videos"]]:
                    break
            return after
        for index, control in enumerate(controls_to_test, start=1):
            try:
                before = state(control)
                control.click(timeout=3000)
                after = wait_for_transition(control, before)
                first_changed = (
                    before["label"] != after["label"]
                    or [v["paused"] for v in before["videos"]] != [v["paused"] for v in after["videos"]]
                )
                if not first_changed:
                    media_unavailable = bool(after["videos"]) and all(
                        v["error"] == 4 or v["ready"] < 2 for v in after["videos"]
                    )
                    if media_unavailable:
                        unavailable.append(index)
                        observations.append(f"{index}: media unavailable; label {before['label']!r}->{after['label']!r}")
                        continue
                    failed.append(index)
                    observations.append(
                        f"{index}: no toggle; label {before['label']!r}->{after['label']!r}, "
                        f"paused {[v['paused'] for v in before['videos']]}->{[v['paused'] for v in after['videos']]}"
                    )
                    continue
                after_label = after["label"]
                control.click(timeout=3000)
                restored_state = wait_for_transition(control, after)
                restored = (
                    restored_state["label"] != after_label
                    or [v["paused"] for v in restored_state["videos"]] != [v["paused"] for v in after["videos"]]
                )
                if not restored:
                    failed.append(index)
                    observations.append(f"{index}: first toggle worked but state did not restore")
                else:
                    observations.append(f"{index}: toggled and restored")
            except Exception as error:
                failed.append(index)
                message = str(error).splitlines()[0]
                if "intercept" in message.casefold():
                    overlay_state = "blocked"
                observations.append(f"{index}: {message}")
        status = "FAIL" if failed and overlay_state != "blocked" else "WARNING" if unavailable or overlay_state == "blocked" else "PASS"
        add(n, status,
            f"{len(controls_to_test)} control(s) tested twice; failed: {failed}; media unavailable: {unavailable}; overlay: {overlay_state}. "
            + "; ".join(observations),
            "Each visible play/pause control toggles playback both ways", "Check video control handlers")

    def tiles(n):
        loc = first(p, "tile")
        if not loc: return add(n, "SKIPPED", "No tiles found")
        p.wait_for_timeout(800)
        price_nodes = p.locator("[data-qa='cm_txt_pdt_price'], .product-tile__lower-section")
        prices = sum(
            bool(re.search(r"[$£€₹¥]\s?\d[\d,.]*", price_nodes.nth(i).inner_text()))
            for i in range(price_nodes.count()) if price_nodes.nth(i).is_visible()
        )
        if not prices:
            prices = len(re.findall(r"[$£€₹¥]\s?\d[\d,.]*", p.inner_text("body")))
        add(n, "PASS" if prices else "WARNING", f"{loc.count()} tiles, {prices} prices", "Tiles and prices shown", "Confirm homepage should show prices")

    def footer(n):
        f = first(p, "footer")
        if not f: return add(n, "FAIL", "Footer missing", "Footer present", "Check page template")
        social = f.first.locator("a[href*=facebook], a[href*=instagram], a[href*=tiktok], a[href*=youtube], a[href*=pinterest], a[href*='twitter.com'], a[href*='x.com']")
        add(n, "PASS" if social.count() else "WARNING", f"{f.first.locator('a').count()} links, {social.count()} social", "Footer and social links", "Add missing links")

    scenario("Homepage banners and promotions", present("hero", "Banners"))
    scenario("Global promo banner displayed", present("promo", "Promo banner"))
    scenario("Homepage persistent global banner", persistent_banner)
    scenario("Global promo banner rotation", rotate("promo"))
    scenario("Promotional carousel controls", rotate("carousel"))
    scenario("Images load", images)
    scenario("Alignment and overflow", overflow)
    scenario("Video playback", videos)
    scenario("Video play/pause control", toggle)
    scenario("Product and category tiles", tiles)
    scenario("Footer and social links", footer)

    scenario("Product validation", lambda _: retail.run(ctx, p, add, request))

    p.evaluate("scrollTo(0,0)")
    links = visible(p)
    tree = []
    def menus(n):
        nonlocal tree
        if mobile: return add(n, "SKIPPED", "Mobile menu discovery not supported yet")
        dismiss_overlays(p)
        tree, issues = navigation(p)
        add(n, "FAIL" if issues else "PASS", f"{len(issues)} issues: " * bool(issues) + "; ".join(issues[:30]) or f"{len(tree)} Tier 1 menus", "All menus open", "Check menu triggers")
        deep = any(c["children"] for t in tree for c in t["children"])
        add("Tier 2 / Tier 3 discovery", "PASS" if deep else "WARNING", "Tier 3 found" if deep else "No separate Tier 3 detected (may be shown together with Tier 2)", "Three levels", "Verify in the menu tree")
        dup = [t["name"] for t in tree if len({c["name"] for c in t["children"]}) < len(t["children"])]
        add("Duplicate menu items", "WARNING" if dup else "PASS", ", ".join(dup) or "None", "Unique items per menu", "Review menu config")
    scenario("Tier 1 navigation", menus)

    def check_links(n):
        todo = {}
        def walk(x):
            if x.get("href"): todo.setdefault(urljoin(p.url, x["href"]), x["name"])
            for c in x.get("children", []): walk(c)
        for x in tree: walk(x)
        empty = []
        for t, h in links:
            if t.strip().casefold() in ("feedback",):
                continue
            if not h or h == "#" or h.startswith("javascript"): empty.append(t or "(unnamed)")
            else: todo.setdefault(urljoin(p.url, h), t)
        add("Links have destinations", "WARNING" if empty else "PASS", f"{len(empty)} without: {empty[:8]}", "Every link has a target", "Set a valid href")
        broken, warn = [], []
        targets = [(u, t) for u, t in todo.items() if urlparse(u).scheme in ("http", "https")]
        cache = link_cache if link_cache is not None else {}
        uncached = [u for u, _ in targets if u not in cache]
        if uncached:
            with ThreadPoolExecutor(max_workers=LINK_WORKERS) as pool:
                cache.update(zip(uncached, pool.map(_http_link_result, uncached)))
        page_origin = urlparse(p.url)
        retry_in_browser = [
            u for u, _ in targets
            if urlparse(u).scheme == page_origin.scheme
            and urlparse(u).netloc.casefold() == page_origin.netloc.casefold()
            and (cache[u][2] or cache[u][0] in (401, 403, 429))
        ]
        if retry_in_browser:
            for u, result in _browser_link_results(p, retry_in_browser).items():
                if not result["error"] and result["status"] is not None:
                    cache[u] = (result["status"], result["title"], "")
        site_host = (urlparse(p.url).hostname or "").lower().removeprefix("www.")
        internal_count = external_count = 0
        for u, _ in targets:
            host = (urlparse(u).hostname or "").lower().removeprefix("www.")
            external = not (host == site_host or host.endswith("." + site_host))
            if external:
                external_count += 1
            else:
                internal_count += 1
            status, title, error = cache[u]
            if error:
                warn.append(f"{u}: {error}")
            elif status in (401, 403, 429):
                warn.append(f"{status} {u}")
            elif external:
                if status >= 400 or BAD.search(title):
                    warn.append(f"External link unverified ({status}) {u}")
            elif status >= 400 or BAD.search(title):
                broken.append((u, f"{status} {title.strip()[:60]}"))
        add(n, "FAIL" if broken else "WARNING" if warn else "PASS",
            f"{len(targets)} homepage links checked ({internal_count} internal, {external_count} external), {len(broken)} broken, {len(warn)} unverified. " + "; ".join([f"{u} ({s})" for u, s in broken] + warn[:10]),
            "All clickable homepage assets reach valid destinations", "Fix or remove failing links", broken[0][0] if broken else url)
    scenario("Homepage assets link successfully", check_links)
    return out, tree

def content(p):
    return p.evaluate("""()=>{const q=(s,f)=>[...document.querySelectorAll(s)].map(f).filter(Boolean);
    return {Text:document.body.innerText.split('\\n').map(s=>s.trim()).filter(Boolean),
    Links:q('a[href]',a=>a.innerText.trim()+' → '+a.pathname),
    Images:q('img',i=>(i.currentSrc||i.src).split('?')[0].split('/').pop()),
    Videos:q('video',v=>v.currentSrc.split('/').pop()),
    Footer:q('footer a',a=>a.innerText.trim()+' → '+a.pathname)}}""")

def compare(ctx, a, b, d, mobile, progress=None, request=None, link_cache=None):
    same_url = canonical_url(a) == canonical_url(b)
    pa = open_page(ctx, a)
    try:
        pb = open_page(ctx, b)
    except Exception:
        pa.close()
        raise
    out = []
    ia, ib = d / "a.png", d / "b.png"
    pa.screenshot(path=ia, full_page=True); pb.screenshot(path=ib, full_page=True)
    x, y = Image.open(ia).convert("RGB"), Image.open(ib).convert("RGB")
    size = (max(x.width, y.width), max(x.height, y.height))
    cx, cy = Image.new("RGB", size), Image.new("RGB", size)
    cx.paste(x); cy.paste(y)
    mask = ImageChops.difference(cx, cy).convert("L").point(lambda v: 255 if v > 30 else 0)
    pct = 100 * mask.histogram()[255] / (size[0] * size[1])
    cy.paste((255, 0, 0), mask=mask); cy.save(d / "diff.png")
    def add(name, bad, actual, img=None):
        out.append(dict(name=name, status="WARNING" if bad else "PASS", actual=actual, expected="Same on Website A and B",
                        url=a, fix="Review the difference" if bad else "", screenshot=img))
    add("Visual appearance", pct > 1, f"{pct:.1f}% pixels differ; heights {x.height} vs {y.height}", f"/runs/{d.name}/diff.png")
    ca, cb = content(pa), content(pb)
    for k in ca:
        diff = [l for l in difflib.ndiff(sorted(set(ca[k])), sorted(set(cb[k]))) if l[0] in "+-"]
        add(k, bool(diff), f"{len(diff)} differences (- A only, + B only): " + " | ".join(diff[:30]))
    ra, ta = validate(ctx, pa, a, d, mobile, "a", progress, request, link_cache)
    if same_url:
        if mobile:
            tb = []
        else:
            if progress: progress("Comparing navigation")
            tb, _ = navigation(pb)
        rb = None
    else:
        rb, tb = validate(ctx, pb, b, d, mobile, "b", progress, request, link_cache)
    flat = lambda t, pre="": {s for n in t for s in [pre + n["name"], *flat(n.get("children", []), pre + n["name"] + " > ")]}
    sa, sb = flat(ta), flat(tb)
    if same_url and mobile:
        out.append(dict(name="Navigation (Tier 1-3)", status="SKIPPED",
                        actual="Mobile menu comparison is not supported.", expected="Compare navigation on both pages",
                        url=a, fix="", screenshot=None))
    else:
        add("Navigation (Tier 1-3)", sa != sb, f"A only: {sorted(sa-sb)[:20]}; B only: {sorted(sb-sa)[:20]}; items: {len(sa)} vs {len(sb)}")
    if same_url:
        add("Validation coverage", False, "Both inputs are the same canonical URL. Full validation ran once; visual, content, and navigation were compared across two page loads.")
        out += [{**r, "name": f"[Validation] {r['name']}"} for r in ra]
    else:
        st = {r["name"]: r["status"] for r in rb}
        diff = [f"{r['name']}: A {r['status']}, B {st[r['name']]}" for r in ra if r["name"] in st and st[r["name"]] != r["status"]]
        add("Validation results", bool(diff), " | ".join(diff) or "Same status for shared checks")
        for side, rows in (("A", ra), ("B", rb)):
            out += [{**r, "name": f"[{side}] {r['name']}"} for r in rows]
    pa.close()
    pb.close()
    return out


def run(rid, url, prod, mobile, headed, progress=None):
    d = RUNS / rid
    d.mkdir(parents=True)
    if progress: progress("Launching browser")
    with sync_playwright() as pw:
        br = pw.chromium.launch(headless=not headed)
        request = pw.request.new_context(timeout=min(T, 5000))
        link_cache = {}
        try:
            ctx = br.new_context(**(pw.devices["Pixel 7"] if mobile else {"viewport": {"width": 1440, "height": 900}}))
            if prod:
                return {"url": url, "production": prod, "results": compare(ctx, url, prod, d, mobile, progress, request, link_cache),
                        "images": [f"/runs/{rid}/{n}.png" for n in ("a", "b", "diff")]}
            p = open_page(ctx, url)
            try:
                home = shot(p, d, "home")
                results, tree = validate(ctx, p, url, d, mobile, progress=progress, request=request, link_cache=link_cache)
                return {"url": url, "results": results, "menu": tree, "images": [home]}
            finally:
                p.close()
        finally:
            request.dispose()
            try:
                br.close()
            except Exception:
                logging.exception("Browser.close failed for run %s", rid)
