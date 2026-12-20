"""
Christie's sold-lot scraper — individual lot pages + next_lot_url chain.

Lot pages are a Next.js app. Each page carries:
  - JSON-LD Product: name ("ARTIST (yrs), Title"), description (medium + dimensions),
    image, sku ("<sale>-<lot>"), offers.priceCurrency
  - Next.js flight payload: snapshot.lotStatus / priceRealised, estimateLow,
    auctionStartDate, sale.number, totalCount (lots in the sale)
Closed lots expose only estimateLow (no high estimate).

Strategy:
  1. Discover art Day Sales via the Christie's auction-results calendar API
     (api/discoverywebsite/auctioncalendar/auctionresults), filtering by name.
  2. Resolve the first lot ID for each sale from its landing page.
  3. Walk forward through the sale by incrementing the lot ID (sequential in a sale).
  4. Stop when pages fall outside the current sale number or past totalCount.
  5. Skip non-art lots (wine/jewelry/watches) via blocklist.
"""

import argparse
import asyncio
import json
import re
from datetime import date, timedelta

import httpx
from tqdm import tqdm

from scraper.art_db import connect, lot_exists, upsert_lot

AUCTION_HOUSE = "Christie's"
BASE_URL      = "https://www.christies.com"

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept":          "text/html,application/xhtml+xml,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

_CALENDAR_API       = f"{BASE_URL}/api/discoverywebsite/auctioncalendar/auctionresults"
_CALENDAR_COMPONENT = "e7d92272-7bcc-4dba-ae5b-28e4f3729ae8"

# Sale names that match our target art departments. Named single-collection
# sales (e.g. "Hiroshige: Colors of the Four Seasons") aren't caught here —
# the calendar API exposes only opaque category IDs, not a department name,
# so there's no reliable keyword to match those on.
_TARGET_SALE_RE = re.compile(
    r"(post.war and contemporary art (day |evening )?sale"
    r"|impressionist and modern art (day |evening )?(sale|and works on paper sale)"
    r"|old masters?( to modern)? (day )?sale"
    r"|old master (paintings|prints|drawings)"
    r"|chinese (paintings|works of art|ceramics)"
    r"|japanese (and korean )?art"
    r"|asian art"
    r"|latin american art"
    r"|modern (british|and contemporary) art"
    r"|works on paper)",
    re.IGNORECASE,
)

# Fallback hardcoded starts used when discovery fails
_FALLBACK_STARTS: list[tuple[str, int, str]] = [
    ("22044", 6425000, "Post-War & Contemporary Art Day Sale, NY 2023"),
    ("22658", 6470000, "Impressionist & Modern Art Day Sale, London 2024"),
    ("23740", 6549978, "Post-War & Contemporary Art Day Sale, NY 2025"),
    ("23486", 6559641, "Post-War & Contemporary Art Day Sale, NY 2025"),
    ("23488", 6560017, "Impressionist & Modern Art Day Sale, NY 2025"),
    ("24183", 6574487, "Impressionist & Modern Art Day Sale, London 2025"),
    ("24182", 6575080, "Post-War & Contemporary Art Day Sale, London 2025"),
]

# Titles containing these words are NOT art — skip them
_NON_ART_BLOCKLIST = re.compile(
    r"\b(château|bordeaux|burgundy|champagne|whisky|whiskey|diamond|bracelet|necklace|"
    r"earring|brooch|pendant|ring|rolex|patek|audemars|vacheron|watch|clock|"
    r"decanter|bottle|magnum|wine|beer|cognac|port|brandy|vintage \d{4})\b",
    re.IGNORECASE,
)

_ARTIST_YEAR_RE = re.compile(r"\s*\([\d\–\-–]+\)\s*$")
_CURRENCY_MAP   = {"USD": "USD", "GBP": "GBP", "EUR": "EUR", "HKD": "HKD", "CHF": "CHF"}
_YEAR_RE        = re.compile(r"\b(1[3-9]\d{2}|20[0-2]\d)\b")

_FX = {"USD": 1.0, "GBP": 1.27, "EUR": 1.09, "HKD": 0.128, "CHF": 1.13}


def _to_usd(amount: float, currency: str) -> float:
    return round(amount * _FX.get(currency, 1.0))


def _currency_from_txt(txt: str) -> str:
    """Extract currency code from a formatted price string like 'USD 400,000'."""
    for code in _CURRENCY_MAP:
        if txt.startswith(code):
            return code
    return "USD"


def _medium_category(medium: str | None) -> str:
    if not medium:
        return "other"
    m = medium.lower()
    # Sculpture keywords checked first — welded/cast/bronze override "ink on paper" etc.
    for keyword in ("bronze", "marble", "ceramic", "terracotta", "plaster",
                    "welded", "cast", "steel", "metal", "wire", "mobile",
                    "aluminum", "aluminium", "glass", "wood carving"):
        if keyword in m:
            return "sculpture"
    for keyword in ("photograph", "gelatin", "chromogenic", "c-print", "daguerreotype"):
        if keyword in m:
            return "photography"
    for keyword in ("etching", "lithograph", "screenprint", "woodcut",
                    "engraving", "aquatint", "mezzotint", "linocut"):
        if keyword in m:
            return "print"
    for keyword in ("gouache", "watercolor", "watercolour", "pastel",
                    "charcoal", "pencil", "crayon", "chalk", "graphite"):
        if keyword in m:
            return "works on paper"
    for keyword in ("oil", "acrylic", "tempera", "fresco", "distemper", "canvas", "linen", "panel"):
        if keyword in m:
            return "painting"
    return "other"


async def _first_lot_from_landing(client: httpx.AsyncClient, landing_url: str) -> int | None:
    """Fetch a sale landing page and return the lowest embedded lot ID."""
    try:
        r = await client.get(landing_url, timeout=20)
        ids = re.findall(r"/en/lot/lot-(\d+)", r.text)
        return min(int(i) for i in ids) if ids else None
    except Exception:
        return None


async def discover_day_sales(
    client: httpx.AsyncClient,
    lookback_months: int = 18,
) -> list[tuple[str, int, str]]:
    """Query the Christie's results calendar API and return sale_starts tuples
    for all closed Post-War & Contemporary / Impressionist & Modern Day Sales
    within the last `lookback_months` months.

    Returns list of (sale_number, first_lot_id, sale_name) sorted oldest-first.
    """
    today      = date.today()
    cal_headers = {**_HEADERS, "Accept": "application/json, */*",
                   "Referer": f"{BASE_URL}/en/results"}
    found: dict[str, tuple[str, int, str]] = {}  # keyed by sale_number

    months_to_check = []
    for delta in range(lookback_months + 1):
        d = today - timedelta(days=delta * 30)
        months_to_check.append((d.year, d.month))
    # Deduplicate while preserving order
    seen: set = set()
    unique_months = []
    for ym in months_to_check:
        if ym not in seen:
            seen.add(ym)
            unique_months.append(ym)

    for year, month in unique_months:
        try:
            r = await client.get(
                _CALENDAR_API,
                params={"language": "en", "month": str(month),
                        "year": str(year), "component": _CALENDAR_COMPONENT},
                headers=cal_headers,
                timeout=15,
            )
            if r.status_code != 200:
                continue
            data = r.json()
        except Exception:
            continue

        for ev in data.get("events", []):
            title = ev.get("title_txt", "")
            if not _TARGET_SALE_RE.search(title):
                continue

            sub = ev.get("subtitle_txt", "")
            # Only closed (results available) sales
            if "CLOSED" not in sub:
                continue
            # Online-only sales use a different lot-chain structure
            # (onlineonly.christies.com, no next_lot_url) — skip them.
            if ev.get("is_live") is False or "Online Auction" in sub:
                continue
            sale_num_m = re.search(r"\b(\d{5})\b", sub)
            if not sale_num_m:
                continue
            sale_num = sale_num_m.group(1)
            if sale_num in found:
                continue

            landing = ev.get("landing_url", "")
            if not landing:
                continue

            first_lot = await _first_lot_from_landing(client, landing)
            if not first_lot:
                continue

            location = ev.get("location_txt", "")
            label    = f"{title.strip()}, {location} {year}"
            found[sale_num] = (sale_num, first_lot, label)
            tqdm.write(f"  discovered sale {sale_num}: {label} (first lot {first_lot})")
            await asyncio.sleep(0.3)

    # Return sorted by first_lot_id (chronological)
    return sorted(found.values(), key=lambda t: t[1])


_FLIGHT_RE = re.compile(r'self\.__next_f\.push\(\[1,("(?:[^"\\]|\\.)*")\]\)')
_LDJSON_RE = re.compile(r'<script[^>]*type="application/ld\+json"[^>]*>(.*?)</script>', re.DOTALL)
_TITLE_SPLIT_RE = re.compile(r"^(.+?\([^)]*\d[^)]*\)),\s*(.+)$", re.DOTALL)
_DIM_RE = re.compile(r"\d[\d\s/⁄½¼¾⅛⅜⅝⅞×xX.,]*\s*(?:in\.|inches|cm\.?|mm)", re.IGNORECASE)
_MED_KEYWORDS = re.compile(
    r"\b(oil|acrylic|watercolor|watercolour|gouache|tempera|pastel|charcoal|"
    r"pencil|crayon|ink|bronze|marble|ceramic|terracotta|plaster|etching|"
    r"lithograph|screenprint|woodcut|engraving|photograph|gelatin|chromogenic|"
    r"silkscreen|canvas|paper|board|panel|linen|steel|metal|wire|wood|aluminum|"
    r"glass|mobile|welded|cast|painted)\b",
    re.IGNORECASE,
)


def _flight_data(body: str) -> str:
    """Concatenate the decoded Next.js flight (RSC) payload chunks of a page."""
    parts = []
    for raw in _FLIGHT_RE.findall(body):
        try:
            parts.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return "".join(parts)


def _json_ld_product(body: str) -> dict | None:
    for raw in _LDJSON_RE.findall(body):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        for node in data.get("@graph", [data]):
            if isinstance(node, dict) and node.get("@type") == "Product":
                return node
    return None


def _first(pattern: str, text: str) -> str | None:
    m = re.search(pattern, text)
    return m.group(1) if m else None


def _split_medium_dims(description: str, name: str) -> tuple[str | None, str | None]:
    """Pull (medium, dimensions) out of Christie's flat lot description string."""
    dims_m = _DIM_RE.search(description)
    if not dims_m:
        return None, None
    # Include a trailing "(10.8 x 17.8 cm.)" metric/imperial companion if present
    tail = re.match(r"\s*\([^)]*\)", description[dims_m.end():])
    dims_end = dims_m.end() + (tail.end() if tail else 0)
    # Dimensions start at the first number of the run, not mid-word
    dimensions = description[dims_m.start():dims_end].strip()

    before = description[:dims_m.start()]
    # Drop the "ARTIST (yrs) Title" prefix the description repeats
    prefix = name.replace(",", "", 1)
    if before.startswith(prefix):
        before = before[len(prefix):]
    # Signature clauses end with a parenthesised position, e.g. "(lower left)"
    if ")" in before:
        before = before.rsplit(")", 1)[1]
    before = before.strip(" ,;")
    kw = _MED_KEYWORDS.search(before)
    medium = before[kw.start():].strip() if kw else None
    return (medium or None), dimensions or None


def _parse_lot_page(body: str, lot_id: str) -> dict | None:
    """Parse a Christie's lot page (Next.js). Returns None if not a valid art lot."""
    product = _json_ld_product(body)
    if not product:
        return None
    flight = _flight_data(body)

    name = (product.get("name") or "").strip()
    split = _TITLE_SPLIT_RE.match(name)
    if split:
        title_artist, title_work = split.group(1).strip(), split.group(2).strip()
    else:
        title_artist, _, title_work = name.partition(", ")

    if _NON_ART_BLOCKLIST.search(title_artist) or _NON_ART_BLOCKLIST.search(title_work):
        return None

    description = product.get("description") or ""
    medium, dimensions = _split_medium_dims(description, name)
    year_m = _YEAR_RE.findall(description[description.find(dimensions or "") + len(dimensions or ""):]) \
        if dimensions else []
    year_created = year_m[-1] if year_m else None

    # ── Prices ──────────────────────────────────────────────────────────────
    offers   = product.get("offers") or {}
    currency = offers.get("priceCurrency") or "USD"
    status   = _first(r'"lotStatus":"([^"]+)"', flight)
    realised = _first(r'"priceRealised":(\d+(?:\.\d+)?)', flight)
    hammer   = float(realised) if realised and status == "Sold" else None
    est_low  = _first(r'"estimateLow":(\d+(?:\.\d+)?)', flight)
    est_high = _first(r'"estimateHigh":(\d+(?:\.\d+)?)', flight)

    # ── Sale metadata ───────────────────────────────────────────────────────
    sale_start = _first(r'"auctionStartDate":"(\d{4}-\d{2}-\d{2})', flight)
    sale_name = None
    for node in _json_ld_graph(body):
        items = (node.get("breadcrumb") or {}).get("itemListElement") or []
        if items:
            sale_name = items[0].get("item", {}).get("name")
            break

    image = product.get("image")
    if isinstance(image, list):
        images = [i for i in image if i]
    else:
        images = [image] if image else []
    # Larger rendition than the default
    images = [re.sub(r"maxwidth=\d+", "maxwidth=1200", u) for u in images]

    artist = _ARTIST_YEAR_RE.sub("", title_artist).strip() or None
    sku = product.get("sku") or ""
    lot_number = sku.split("-", 1)[1] if "-" in sku else _first(r'"lot":\{"number":"([^"]+)"', flight) or ""

    return {
        "id":              lot_id,
        "auction_house":   AUCTION_HOUSE,
        "artist":          artist,
        "title":           title_work or title_artist,
        "medium":          medium,
        "medium_category": _medium_category(medium),
        "dimensions":      dimensions,
        "year_created":    year_created,
        "lot_number":      lot_number,
        "sale_name":       sale_name,
        "sale_date":       sale_start,
        "estimate_low":    float(est_low) if est_low else None,
        "estimate_high":   float(est_high) if est_high else None,
        "hammer_price":    hammer,
        "currency":        currency,
        "hammer_usd":      _to_usd(hammer, currency) if hammer else None,
        "provenance":      None,
        "description":     description[:400] or None,
        "image_urls":      images,
        "source_url":      product.get("offers", {}).get("url") or f"{BASE_URL}/en/lot/lot-{lot_id}",
    }


def _json_ld_graph(body: str) -> list[dict]:
    nodes: list[dict] = []
    for raw in _LDJSON_RE.findall(body):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        nodes.extend(n for n in data.get("@graph", [data]) if isinstance(n, dict))
    return nodes


def _page_context(body: str) -> tuple[str | None, int | None]:
    """Return (sale_number, total_lot_count) from the page's Next.js payload."""
    flight = _flight_data(body)
    sale_num = _first(r'"sale":\{"number":"(\d+)"', flight) or _first(r'"saleNumber":"(\d+)"', flight)
    total = _first(r'"totalCount":(\d+)', flight)
    return sale_num, int(total) if total else None


async def _fetch_lot(
    client: httpx.AsyncClient, lot_id: int
) -> tuple[dict | None, str | None, int | None, bool]:
    """Fetch /en/lot/lot-<id>. Returns (lot_or_None, sale_number, total_lots, page_ok)."""
    url = f"{BASE_URL}/en/lot/lot-{lot_id}"
    r = None
    for attempt in range(3):
        try:
            r = await client.get(url, timeout=20)
            if r.status_code == 404:
                return None, None, None, False
            r.raise_for_status()
            break
        except Exception as e:
            if attempt == 2:
                tqdm.write(f"  fetch error {url} (giving up after 3 attempts): {e}")
                return None, None, None, False
            tqdm.write(f"  fetch error {url} (attempt {attempt + 1}/3): {e} — retrying")
            await asyncio.sleep(2 * (attempt + 1))

    sale_num, total = _page_context(r.text)
    return _parse_lot_page(r.text, str(lot_id)), sale_num, total, True


async def _scrape_sale(
    client: httpx.AsyncClient,
    conn,
    first_lot_id: int,
    expected_sale: str,
    max_lots: int,
    pbar,
    saved_ref: list[int],
) -> None:
    """Walk a sale by incrementing lot IDs (they are sequential within a sale)."""
    lot_id = first_lot_id
    consecutive_skips = 0
    consecutive_bad = 0
    visited = 0
    total_lots: int | None = None

    while saved_ref[0] < max_lots:
        if total_lots is not None and visited >= total_lots + 25:
            return

        lot, sale_num, total, ok = await _fetch_lot(client, lot_id)
        visited += 1
        if total and total_lots is None:
            total_lots = total

        if not ok or (sale_num and expected_sale and sale_num != expected_sale):
            consecutive_bad += 1
            if consecutive_bad >= 5:
                tqdm.write(f"  5 consecutive pages outside sale {expected_sale}. Stopping.")
                return
            lot_id += 1
            await asyncio.sleep(0.5)
            continue
        consecutive_bad = 0

        if lot_exists(conn, str(lot_id), AUCTION_HOUSE):
            consecutive_skips += 1
            if consecutive_skips > 30:
                tqdm.write("  30 consecutive existing lots — sale likely fully scraped")
                return
        elif lot:
            upsert_lot(conn, lot)
            saved_ref[0] += 1
            pbar.update(1)
            artist = lot.get("artist") or "Unknown"
            title  = (lot.get("title") or "")[:40]
            price  = (
                f"${lot['hammer_usd']:,.0f}" if lot.get("hammer_usd") else
                (f"{lot['hammer_price']:,.0f}" if lot.get("hammer_price") else "—")
            )
            tqdm.write(f"  saved: {artist} — {title} ({price})")
            consecutive_skips = 0
        else:
            consecutive_skips += 1
            tqdm.write(f"  skipped: lot {lot_id}")

        lot_id += 1
        await asyncio.sleep(0.5)


async def scrape(
    max_lots: int = 300,
    sale_starts: list[tuple] | None = None,
    lookback_months: int = 18,
) -> None:
    conn      = connect()
    saved_ref = [0]

    async with httpx.AsyncClient(headers=_HEADERS, follow_redirects=True) as client:
        if sale_starts is None:
            tqdm.write("Discovering art Day Sales from christies.com/en/results ...")
            sale_starts = await discover_day_sales(client, lookback_months)
            if not sale_starts:
                tqdm.write("Discovery returned no sales — falling back to hardcoded list")
                sale_starts = _FALLBACK_STARTS

        with tqdm(total=max_lots, desc="Lots") as pbar:
            for sale_number, first_lot_id, sale_hint in sale_starts:
                if saved_ref[0] >= max_lots:
                    break

                tqdm.write(f"\nScraping sale {sale_number}: {sale_hint}")
                await _scrape_sale(
                    client, conn, int(first_lot_id), sale_number,
                    max_lots, pbar, saved_ref,
                )

    conn.close()
    print(f"\nDone — {saved_ref[0]} Christie's art lots saved")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Scrape sold art lots from Christie's")
    parser.add_argument("--max-lots", type=int, default=50)
    parser.add_argument("--lookback-months", type=int, default=18,
                        help="How many months back to search for sales (default: 18)")
    args = parser.parse_args()
    asyncio.run(scrape(max_lots=args.max_lots, lookback_months=args.lookback_months))
