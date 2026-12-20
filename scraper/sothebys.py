"""
Sotheby's sold-lot scraper — results-page discovery + GraphQL lot fetch.

Discovery:
  Paginate https://www.sothebys.com/en/results?locale=en to find auctions.
  Each card links to /en/buy/auction/<year>/<slug>.

Strategy:
  1. Paginate /en/results?locale=en (p=1, 2, …) to collect auction year/slug pairs.
  2. Filter out non-art sales via URL slug keywords.
  3. Resolve slug -> auctionId (auctionBySlug), then page through lots with the
     `lotCardsConnection(filter: ALL, limit, offset)` query on clientapi.prod.sothelabs.com.
     Each lot card carries estimates, currency, sold flag, hammer (currentBid) and images.
  4. Skip unsold lots.  For sold lots not in DB, fetch the lot HTML page and read the
     LotV2 record from __NEXT_DATA__ (description -> medium/dimensions/year, provenance).
  5. Save to art_db.
"""

import argparse
import asyncio
import json
import re


import httpx
from tqdm import tqdm

from scraper.art_db import connect, lot_exists, upsert_lot

AUCTION_HOUSE = "Sotheby's"
BASE_URL      = "https://www.sothebys.com"
GQL_URL       = "https://clientapi.prod.sothelabs.com/graphql"
RESULTS_URL   = "https://www.sothebys.com/en/results"
PAGE_SIZE     = 48

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

_GQL_HEADERS = {**_HEADERS, "Content-Type": "application/json", "Accept": "application/json"}

# Lot-level filter — skip individual lots that aren't fine art
_NON_ART_BLOCKLIST = re.compile(
    r"\b(château|bordeaux|burgundy|champagne|whisky|whiskey|diamond|bracelet|necklace|"
    r"earring|brooch|pendant|ring|rolex|patek|audemars|vacheron|watch|clock|"
    r"decanter|bottle|magnum|wine|beer|cognac|port|brandy|"
    r"book|manuscript|autograph|autographed|first.edition|signed.edition|"
    r"letter|archive|folio|incunabul)\b",
    re.IGNORECASE,
)

# Auction-level blocklist — skip entire sales whose URL slug signals non-art content
_NON_ART_SALE_RE = re.compile(
    r"\b(wines?|whisky|whiskey|jewelry|jewel|jewellery|watches?|nba|sports?|comics?|"
    r"handbag|spirits|cognac|champagne|bordeaux|burgundy|tequila|automobile|napa|"
    r"macallan|cask|sneaker|collectible|numismatic|coin|medal|stamp|natural.history|"
    r"science|space|entertainment|pop.culture|streetwear|fashion|luxury.accessories|"
    r"clock|barometer|instrument|silver|real.estate|gold.box|"
    r"history.of.science|popular.culture|sports.memorabilia|sneakers|"
    r"books?|manuscripts?|autographs?|archives?|literature|"
    r"bijoux|joaillerie|montres?|vins?)\b",
    re.IGNORECASE,
)

# Auction-level allowlist — Sotheby's official art department slugs.
# A sale must match at least one keyword here (after passing the blocklist) to be scraped.
# Derived from: Contemporary Art, Impressionist & Modern Art, Old Master Paintings/Drawings,
# Prints, Photographs, Sculpture, 19th/20th C. European, African, Asian, Chinese, Japanese,
# Indian, Himalayan, Islamic, Latin American, Russian, Aboriginal, Pre-Columbian, Digital Art,
# Middle East, Southeast Asian, British/Irish, Czech, Swiss, Canadian, Dutch, Belgian,
# Italian, Spanish, German/Austrian, Orientalist, Decorative Arts, Manuscripts, Judaica, etc.
_ART_SALE_ALLOWLIST = re.compile(
    r"\b("
    r"paint(?:ing)?s?|drawings?|prints?|multiples|photographs?|photography|"
    r"sculpt(?:ure)?s?|watercolou?rs?|ceramics?|porcelain|gouache|etchings?|"
    r"old[\-_]?master|works[\-_]?on[\-_]?paper|works[\-_]?of[\-_]?art|"
    r"pre[\-_]?raphaelite|pre[\-_]?columbian|"
    r"contemporary|impressionist|surreali\w*|abstract\w*|baroque|renaissance|"
    r"african|oceanic|aboriginal|asian|chinese|japanese|korean|himalayan|"
    r"islamic|judaica|orientali\w*|latin|southeast[\-_]?asian|"
    r"russian|canadian|swiss|czech|dutch|belgian|italian|spanish|"
    r"german|austrian|british|irish|european|american|indian|"
    r"digital|decorative|modern|design|"
    r"\bart\b"
    r")",
    re.IGNORECASE,
)

# Department-level allowlist — used for sales whose URL slug matches no art keyword
# (e.g. "china-5000-years-3", "les-lalanne-beyond-imagination"). Sotheby's returns the
# sale's department names; a sale is scraped when any department is a fine-art one.
# Wine, Spirits, Jewelry, Watches, Books & Manuscripts, Popular Culture, Luxury
# Collectibles, Streetwear and Furniture departments deliberately don't match.
_ART_DEPARTMENT_RE = re.compile(
    r"(paint|drawing|print|contemporary|impressionist|modern(?! collectibles)|old master|sculpt|photograph|"
    r"\bart\b|works of art|design|ceramic)",
    re.IGNORECASE,
)

_AUCTION_DEPARTMENTS_QUERY = """
query AuctionDepartments($id: String!, $language: TranslationLanguage!) {
  auction(id: $id, language: $language) { departmentNames }
}
"""

# Regexes for results-page HTML parsing
_UUID_RE    = re.compile(
    r'quickcard\?uuid=([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})'
)
_AUC_URL_RE = re.compile(r'/en/buy/auction/(\d{4})/([a-z0-9][a-z0-9-]+)')

_FX      = {"USD": 1.0, "GBP": 1.27, "EUR": 1.09, "HKD": 0.128, "CHF": 1.13}
_YEAR_RE = re.compile(r"\b(1[3-9]\d{2}|20[0-2]\d)\b")
_ORDINAL_RE = re.compile(r"(\d)(St|Nd|Rd|Th)\b")


def _sale_name_from_slug(slug: str) -> str:
    """slug.replace('-', ' ').title() mangles ordinals ('19th' -> '19Th') — fix them back."""
    return _ORDINAL_RE.sub(lambda m: m.group(1) + m.group(2).lower(), slug.replace("-", " ").title())

_AUCTION_BY_SLUG_QUERY = """
query AuctionIdBySlug($name: String!, $year: String!) {
  auction: auctionBySlug(slug: { name: $name, year: $year }) {
    auctionId
    title
  }
}
"""

_LOT_LIST_QUERY = """
query LotCards($id: String!, $filter: LotCardsConnectionFilter!, $language: TranslationLanguage!, $limit: Int, $offset: Int) {
  auction(id: $id, language: $language) {
    auctionId
    title
    currency: currencyV2
    dates {
      __typename
      ... on TimedAuctionDates { startsToClose closed }
      ... on LiveAuctionDates { goesLive closed }
    }
    lotCards: lotCardsConnection(offset: $offset, limit: $limit, filter: $filter) {
      totalCount
      hasNextPage
      lots {
        lotId
        title
        subtitle
        creatorsDisplayTitle
        slug { lotSlug }
        lotNumber { ... on VisibleLotNumber { lotDisplayNumber } }
        withdrawnState { state }
        estimateV2 {
          __typename
          ... on LowHighEstimateV2 {
            highEstimate { amount }
            lowEstimate { amount }
          }
        }
        bidState {
          isClosed
          reserveMet
          closingTime
          currentBidV2 { currency amount }
          sold {
            __typename
            ... on ResultVisible { isSold }
          }
        }
        media(imageSizes: [Large]) {
          images { renditions { url imageSize } }
        }
      }
    }
  }
}
"""


def _to_usd(amount: float, currency: str) -> float:
    return round(amount * _FX.get(currency, 1.0))


def _medium_category(medium: str | None) -> str:
    if not medium:
        return "other"
    m = medium.lower()
    for kw in ("bronze", "marble", "ceramic", "terracotta", "plaster",
                "welded", "cast", "steel", "metal", "wire", "mobile",
                "aluminum", "aluminium", "glass", "wood carving"):
        if kw in m:
            return "sculpture"
    for kw in ("photograph", "gelatin", "chromogenic", "c-print", "daguerreotype"):
        if kw in m:
            return "photography"
    for kw in ("etching", "lithograph", "screenprint", "woodcut",
                "engraving", "aquatint", "mezzotint", "linocut"):
        if kw in m:
            return "print"
    for kw in ("gouache", "watercolor", "watercolour", "pastel",
                "charcoal", "pencil", "crayon", "chalk", "graphite"):
        if kw in m:
            return "works on paper"
    for kw in ("oil", "acrylic", "tempera", "fresco", "distemper", "canvas", "linen", "panel"):
        if kw in m:
            return "painting"
    return "other"


def _infer_currency(auction_url: str) -> str:
    u = auction_url.lower()
    if "london" in u or "-l" in u:
        return "GBP"
    if "hong-kong" in u or "/hk" in u:
        return "HKD"
    if "paris" in u:
        return "EUR"
    return "USD"


_ISO_DATE_RE = re.compile(r"(\d{4}-\d{2}-\d{2})")


def _parse_iso_date(value: str | None) -> str | None:
    """Return YYYY-MM-DD from an ISO timestamp, or None."""
    if not value:
        return None
    m = _ISO_DATE_RE.search(str(value))
    return m.group(1) if m else None


_MED_KEYWORDS = re.compile(
    r"\b(oil|acrylic|watercolou?r|gouache|tempera|pastel|charcoal|pencil|crayon|ink|"
    r"bronze|marble|ceramic|terracotta|plaster|etching|lithograph|screenprint|woodcut|"
    r"engraving|photograph|gelatin|chromogenic|silkscreen|canvas|paper|board|panel|"
    r"linen|steel|metal|wire|wood|aluminou?m|glass|porcelain|jade|silk|welded|cast|"
    r"painted|gilt|lacquer)\b",
    re.IGNORECASE,
)
_DIM_LINE_RE = re.compile(r"\d[\d.,/\s⅛¼⅜½⅝¾⅞⁄]*\s*(?:cm|mm|in\b|in\.)", re.IGNORECASE)
_SIG_LINE_RE = re.compile(r"^(signed|inscribed|incised|stamped|dated|numbered|titled)", re.IGNORECASE)


def _html_lines(html: str | None) -> list[str]:
    if not html:
        return []
    text = re.sub(r"</?(?:p|li|div)[^>]*>|<br\s*/?>", "\n", html, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = (text.replace("&amp;", "&").replace("&nbsp;", " ").replace("&quot;", '"')
                .replace("&#39;", "'").replace("&lt;", "<").replace("&gt;", ">"))
    return [re.sub(r"\s+", " ", l).strip() for l in text.split("\n") if l.strip()]


def _extract_lot_data_from_cache(cache: dict) -> dict:
    """Medium, dimensions, year and provenance from the page's LotV2 Apollo record."""
    result = {"medium": None, "dimensions": None, "provenance": None, "year": None}

    lot_key = next((k for k in cache if k.startswith("LotV2:")), None)
    if not lot_key:
        return result
    lot = cache[lot_key]

    lines = _html_lines(lot.get("description"))
    for line in lines:
        if not result["dimensions"] and _DIM_LINE_RE.search(line) and len(line) < 160:
            result["dimensions"] = line
        elif not result["medium"] and _MED_KEYWORDS.search(line) and not _SIG_LINE_RE.match(line) and len(line) < 160:
            result["medium"] = line
    y = _YEAR_RE.search(" ".join(lines))
    if y:
        result["year"] = y.group(1)

    result["provenance"] = " ".join(_html_lines(lot.get("provenance")))[:400] or None
    return result


async def _resolve_auction_id(client: httpx.AsyncClient, year: str, slug: str) -> str | None:
    """Resolve year + slug to the GraphQL auctionId UUID."""
    try:
        r = await client.post(
            GQL_URL,
            json={"query": _AUCTION_BY_SLUG_QUERY, "variables": {"name": slug, "year": year}},
            headers=_GQL_HEADERS,
            timeout=15,
        )
        return ((r.json().get("data") or {}).get("auction") or {}).get("auctionId")
    except Exception as e:
        tqdm.write(f"  auctionBySlug error for {year}/{slug}: {e}")
        return None


async def _is_art_by_department(client: httpx.AsyncClient, year: str, slug: str) -> bool:
    """Classify a sale by its department names when the slug is uninformative."""
    auction_id = await _resolve_auction_id(client, year, slug)
    if not auction_id:
        return False
    try:
        r = await client.post(
            GQL_URL,
            json={
                "query": _AUCTION_DEPARTMENTS_QUERY,
                "variables": {"id": auction_id, "language": "ENGLISH"},
            },
            headers=_GQL_HEADERS,
            timeout=20,
        )
        depts = ((r.json().get("data") or {}).get("auction") or {}).get("departmentNames") or []
    except Exception as e:
        tqdm.write(f"  department lookup error for {slug}: {e}")
        return False
    art = [d for d in depts if _ART_DEPARTMENT_RE.search(d)]
    tqdm.write(f"  departments for {slug}: {', '.join(depts) or '—'} -> {'art' if art else 'not art'}")
    return bool(art)


async def _discover_auctions(
    client: httpx.AsyncClient,
    max_pages: int,
) -> list[tuple[str, str, str]]:
    """
    Paginate /en/results and return [(year, slug, auction_url)] for art auctions.
    Filters out non-art sales using URL slug keywords.
    The caller uses year+slug to resolve the GraphQL auctionId via auctionBySlug.
    """
    seen: set[str] = set()
    result: list[tuple[str, str, str]] = []
    uncertain: list[tuple[str, str]] = []  # slug matched no art keyword — check departments

    for page in range(1, max_pages + 1):
        tqdm.write(f"\nDiscovering: results page {page}/{max_pages}")
        try:
            r = await client.get(
                RESULTS_URL,
                params={"locale": "en", "p": str(page)},
                timeout=25,
            )
        except Exception as e:
            tqdm.write(f"  error fetching results page {page}: {e}")
            break

        html = r.text

        for m in _UUID_RE.finditer(html):
            # Extract auction URL from the ±800-char context window around each quickcard link
            ctx_start = max(0, m.start() - 800)
            ctx_end   = min(len(html), m.end() + 200)
            ctx       = html[ctx_start:ctx_end]

            url_m = _AUC_URL_RE.search(ctx)
            if not url_m:
                continue  # no /en/buy/auction/ link → not a standard auction

            year, slug = url_m.group(1), url_m.group(2)
            key = f"{year}/{slug}"
            if key in seen:
                continue

            if _NON_ART_SALE_RE.search(slug):
                tqdm.write(f"  skip non-art: {slug}")
                continue

            seen.add(key)

            if not _ART_SALE_ALLOWLIST.search(slug):
                uncertain.append((year, slug))
                continue

            auction_url = f"/en/buy/auction/{year}/{slug}"
            result.append((year, slug, auction_url))
            tqdm.write(f"  + {key}")

        await asyncio.sleep(0.4)

    if uncertain:
        tqdm.write(f"\nChecking departments for {len(uncertain)} sale(s) with no art keyword in the slug")
        for year, slug in uncertain:
            if await _is_art_by_department(client, year, slug):
                result.append((year, slug, f"/en/buy/auction/{year}/{slug}"))
                tqdm.write(f"  + {year}/{slug} (by department)")
            await asyncio.sleep(0.3)

    tqdm.write(f"\nDiscovered {len(result)} art auction(s) across {max_pages} results page(s)")
    return result


async def _fetch_lots_page(
    client: httpx.AsyncClient, auction_id: str, offset: int
) -> dict | None:
    """Return the `auction` object (with lotCards) for one page, or None on error."""
    try:
        r = await client.post(
            GQL_URL,
            json={
                "query": _LOT_LIST_QUERY,
                "variables": {
                    "id": auction_id, "filter": "ALL", "language": "ENGLISH",
                    "limit": PAGE_SIZE, "offset": offset,
                },
            },
            headers=_GQL_HEADERS,
            timeout=30,
        )
        body = r.json()
        if body.get("errors"):
            tqdm.write(f"  GraphQL error (offset={offset}): {body['errors'][0].get('message')}")
        return (body.get("data") or {}).get("auction")
    except Exception as e:
        tqdm.write(f"  GraphQL error (offset={offset}): {e}")
        return None


async def _fetch_lot_details(client: httpx.AsyncClient, lot_url: str) -> dict:
    full_url = BASE_URL + lot_url if lot_url.startswith("/") else lot_url
    try:
        r = await client.get(full_url, timeout=20)
        r.raise_for_status()
    except Exception as e:
        tqdm.write(f"  page fetch error {lot_url}: {e}")
        return {}

    m = re.search(
        r'id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        r.text, re.DOTALL,
    )
    if not m:
        return {}
    try:
        cache = json.loads(m.group(1)).get("props", {}).get("pageProps", {}).get("apolloCache", {})
        return _extract_lot_data_from_cache(cache)
    except Exception:
        return {}


def _amount(node: dict | None) -> float | None:
    try:
        return float((node or {}).get("amount"))
    except (TypeError, ValueError):
        return None


def _card_hammer(raw: dict) -> float | None:
    """Hammer price (current bid on a closed, sold lot — excludes buyer's premium)."""
    bid  = raw.get("bidState") or {}
    sold = bid.get("sold") or {}
    if not (bid.get("isClosed") and sold.get("isSold")):
        return None
    return _amount(bid.get("currentBidV2")) or None


def _card_image(raw: dict) -> str | None:
    for img in (raw.get("media") or {}).get("images") or []:
        renditions = img.get("renditions") or []
        for size in ("Large", "Medium", "ExtraLarge", "Small"):
            for r in renditions:
                if r.get("imageSize") == size and r.get("url"):
                    return r["url"]
        if renditions and renditions[0].get("url"):
            return renditions[0]["url"]
    return None


def _parse_lot(
    raw: dict, details: dict, sale_name: str, currency: str,
    year: str, slug: str, auction_date: str | None,
) -> dict | None:
    artist   = (raw.get("creatorsDisplayTitle") or "").strip() or None
    title    = (raw.get("title") or "").strip()
    subtitle = (raw.get("subtitle") or "").strip()

    # Old Master / print lots carry no creator field: `title` is the artist and
    # `subtitle` is the work itself.
    if not artist and subtitle:
        artist, title = title, subtitle

    if not artist and " | " in title:
        artist, title = title.split(" | ", 1)
        artist = re.sub(r"\s+[一-鿿].*", "", artist).strip() or artist.strip()

    if not artist and not title:
        return None

    if _NON_ART_BLOCKLIST.search(artist or "") or _NON_ART_BLOCKLIST.search(title or ""):
        return None

    est    = raw.get("estimateV2") or {}
    est_lo = _amount(est.get("lowEstimate"))
    est_hi = _amount(est.get("highEstimate"))
    hammer = _card_hammer(raw)

    # Lot close date, then the auction's close/start date, then the URL year.
    sale_date = (
        _parse_iso_date((raw.get("bidState") or {}).get("closingTime"))
        or auction_date
        or year
    )

    lot_slug = (raw.get("slug") or {}).get("lotSlug") or ""
    lot_url  = f"{BASE_URL}/en/buy/auction/{year}/{slug}/{lot_slug}" if lot_slug else ""
    image    = _card_image(raw)

    return {
        "id":              raw["lotId"],
        "auction_house":   AUCTION_HOUSE,
        "artist":          artist,
        "title":           title or artist,
        "medium":          details.get("medium"),
        "medium_category": _medium_category(details.get("medium")),
        "dimensions":      details.get("dimensions"),
        "year_created":    details.get("year"),
        "lot_number":      str(((raw.get("lotNumber") or {}).get("lotDisplayNumber")) or ""),
        "sale_name":       sale_name,
        "sale_date":       sale_date,
        "estimate_low":    est_lo,
        "estimate_high":   est_hi,
        "hammer_price":    hammer,
        "currency":        currency,
        "hammer_usd":      _to_usd(hammer, currency) if hammer else None,
        "provenance":      details.get("provenance"),
        "description":     f"{artist} — {title}" if artist and title else (artist or title),
        "image_urls":      [image] if image else [],
        "source_url":      lot_url,
    }


async def _scrape_sale(
    client: httpx.AsyncClient,
    conn,
    year: str,
    slug: str,
    auction_url: str,
    sale_name: str,
    max_lots: int,
    pbar,
    saved_ref: list[int],
    skipped_ref: list[int],
) -> None:
    tqdm.write(f"\nResolving: {year}/{slug}")
    auction_id = await _resolve_auction_id(client, year, slug)
    if not auction_id:
        tqdm.write("  could not resolve auctionId — skipping")
        return

    tqdm.write(f"  auctionId: {auction_id}")

    MAX_CONSECUTIVE_EXISTING = 50
    consecutive_existing = 0
    offset = 0

    while saved_ref[0] < max_lots:
        auction = await _fetch_lots_page(client, auction_id, offset)
        if not auction:
            break

        cards = auction.get("lotCards") or {}
        lots_raw = cards.get("lots") or []
        if not lots_raw:
            break

        currency = auction.get("currency") or _infer_currency(auction_url)
        dates    = auction.get("dates") or {}
        auction_date = _parse_iso_date(dates.get("closed") or dates.get("startsToClose") or dates.get("goesLive"))
        title    = (auction.get("title") or "").strip()
        name     = title or sale_name

        for raw in lots_raw:
            if saved_ref[0] >= max_lots:
                return

            # Unsold, withdrawn or still-open lots have no hammer on the card
            if not _card_hammer(raw):
                continue
            if (raw.get("withdrawnState") or {}).get("state") not in (None, "NotAffected"):
                continue

            lot_id = raw.get("lotId") or ""
            if lot_exists(conn, lot_id, AUCTION_HOUSE):
                skipped_ref[0] += 1
                consecutive_existing += 1
                pbar.set_postfix(saved=saved_ref[0], existing=skipped_ref[0])
                if consecutive_existing >= MAX_CONSECUTIVE_EXISTING:
                    tqdm.write(f"  {MAX_CONSECUTIVE_EXISTING} consecutive existing lots — sale done")
                    return
                continue
            consecutive_existing = 0

            lot_slug = (raw.get("slug") or {}).get("lotSlug")
            details = {}
            if lot_slug:
                details = await _fetch_lot_details(
                    client, f"/en/buy/auction/{year}/{slug}/{lot_slug}"
                )

            lot = _parse_lot(raw, details, name, currency, year, slug, auction_date)
            if not lot:
                tqdm.write(f"  skipped: lot {(raw.get('lotNumber') or {}).get('lotDisplayNumber')} — filtered")
                continue

            upsert_lot(conn, lot)
            saved_ref[0] += 1
            pbar.update(1)
            pbar.set_postfix(saved=saved_ref[0], existing=skipped_ref[0])
            price = f"${lot['hammer_usd']:,.0f}" if lot.get("hammer_usd") else "—"
            tqdm.write(f"  saved: {lot['artist']} — {(lot['title'] or '')[:40]} ({price})")
            await asyncio.sleep(0.5)

        if not cards.get("hasNextPage"):
            break
        offset += PAGE_SIZE
        await asyncio.sleep(0.3)


async def scrape(max_lots: int = 50, max_pages: int = 10) -> None:
    conn        = connect()
    saved_ref   = [0]
    skipped_ref = [0]

    async with httpx.AsyncClient(headers=_HEADERS, follow_redirects=True) as client:
        auctions = await _discover_auctions(client, max_pages=max_pages)

        with tqdm(total=max_lots, desc="Lots") as pbar:
            for year, slug, auction_url in auctions:
                if saved_ref[0] >= max_lots:
                    break
                sale_name = _sale_name_from_slug(slug)
                await _scrape_sale(
                    client, conn, year, slug, auction_url, sale_name,
                    max_lots, pbar, saved_ref, skipped_ref,
                )

    conn.close()
    print(f"\nDone — {saved_ref[0]} new Sotheby's lots saved ({skipped_ref[0]} already in DB)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Scrape sold art lots from Sotheby's via results-page discovery"
    )
    parser.add_argument(
        "--max-lots",  type=int, default=50,
        help="Stop after saving this many new lots (default: 50)",
    )
    parser.add_argument(
        "--max-pages", type=int, default=10,
        help="Results pages to paginate for auction discovery (default: 10, ≈140 auctions)",
    )
    args = parser.parse_args()
    asyncio.run(scrape(max_lots=args.max_lots, max_pages=args.max_pages))
