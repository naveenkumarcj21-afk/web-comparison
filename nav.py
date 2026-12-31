"""Coach drawer navigation: each tier renders into its own panel."""
import re, json

PANEL = '[data-qa="newNav_T%d_panelShell"]'

def flight(scripts):
    """Expected menu paths, from the category breadcrumbs in Next.js flight data."""
    raw = re.findall(r'self\.__next_f\.push\(\[1,("(?:\\.|[^"\\])*")\]\)', scripts)
    t = "".join(json.loads(c) for c in raw)
    d = {k: json.loads(v)["name"] for k, v in re.findall(r'([0-9a-f]+):(\{"cgid":"[^"]*","name":"(?:\\.|[^"\\])*"\})', t)}
    paths = set()
    for r in re.findall(r'[0-9a-f]+:(\["\$[0-9a-f]+"(?:,"\$[0-9a-f]+")*\])', t):
        k = [x[1:] for x in json.loads(r)]
        if len(k) <= 3 and all(x in d for x in k):
            paths.add(tuple(d[x] for x in k))
    return paths

def open_drawer(p):
    first = p.locator('[data-qa="newNav_T1_menuItem"]').first
    burger = p.locator('button[aria-label="Open the menu"]:visible').first
    if burger.count() and burger.get_attribute("aria-expanded") != "true":
        burger.click(); p.wait_for_timeout(1200)
    first.wait_for(state="visible", timeout=10000)

def items(p, level):
    return p.locator(PANEL % level + " :is(a[href],button):visible")

def read(p, level):
    out = []
    for i, x in enumerate(items(p, level).all()):
        name = (x.inner_text().strip().split("\n")[0]).strip()
        if name and name.lower() not in ("back", "close"):
            out.append((i, {"name": name, "href": x.get_attribute("href"), "children": []}))
    return out

def reveal(p, el, level):
    """Hover, then click if it is a button and the next panel did not change."""
    sig = lambda: [(n["name"], n["href"]) for _, n in read(p, level)]
    before = sig()
    el.hover(timeout=5000); p.wait_for_timeout(800)
    if sig() == before and el.evaluate("e=>e.tagName") == "BUTTON":
        el.click(timeout=5000); p.wait_for_timeout(800)
    now = sig()
    return read(p, level) if now != before else []

def coach(p):
    expected = flight(p.evaluate("[...document.scripts].map(s=>s.textContent).join('\\n')"))
    tree, issues = [], []
    open_drawer(p)
    t1 = p.locator('[data-qa="newNav_T1_menuItem"]')
    for i in range(t1.count()):
        el = t1.nth(i)
        if not el.is_visible():
            continue
        name = el.inner_text().strip() or el.get_attribute("aria-label") or el.get_attribute("title") or ""
        if not name:
            issues.append("Unnamed Tier 1 menu item")
            continue
        node = {"name": name, "href": el.get_attribute("href"), "children": []}
        tree.append(node)
        try:
            open_drawer(p)
            for j, two in reveal(p, el, 2):
                node["children"].append(two)
                try:
                    two["children"] = [n for _, n in reveal(p, items(p, 2).nth(j), 3)]
                except Exception:
                    issues.append(f"Inaccessible: {node['name']} > {two['name']}")
            if not node["children"]:
                issues.append(f"No Tier 2 shown: {node['name']}")
        except Exception:
            issues.append(f"Inaccessible: {node['name']}")

    # compare what the UI showed with what the page data says should exist
    for path in sorted(expected, key=len):
        level, missing = tree, False
        for depth, name in enumerate(path):
            hit = next((n for n in level if n["name"].replace(" (not shown)", "").casefold() == name.casefold()), None)
            if not hit:
                if depth == 0: break  # not a top-level menu
                hit = {"name": name + " (not shown)", "href": None, "children": []}
                level.append(hit); missing = True
            level = hit["children"]
        if missing: issues.append("Missing: " + " > ".join(path))
    if not expected: issues.append("No menu data found in page; UI results not cross-checked")
    return tree, issues
