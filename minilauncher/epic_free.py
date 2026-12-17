"""Epic's free games: which are free right now and which come next (from Epic's public promotions list,
no sign-in needed). Claiming happens on Epic's own store page, which the launcher opens in its window."""

import json
import re
from datetime import datetime, timezone

from .utils import http_get

PROMOS = "https://store-site-backend-static.ak.epicgames.com/freeGamesPromotions?locale=en-US&country=HU&allowCountries=HU"
STORE = "https://store.epicgames.com/en-US"


def _when(text):
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0


def _image(e):
    images = {i.get("type"): i.get("url") for i in e.get("keyImages") or []}
    for kind in ("OfferImageWide", "DieselStoreFrontWide", "Thumbnail", "OfferImageTall"):
        if images.get(kind):
            return images[kind]
    return ""


def _page(e):
    slug = (e.get("productSlug") or "").split("/")[0]
    for key in ("offerMappings", "catalogNs"):
        if slug:
            break
        maps = e.get(key) or {}
        maps = maps.get("mappings") if isinstance(maps, dict) else maps
        slug = next((m.get("pageSlug") for m in maps or [] if m.get("pageSlug")), "")
    return f"{STORE}/p/{slug}" if slug else f"{STORE}/free-games"


EDITION = re.compile(r"\s*[-:–]?\s*\b(deluxe|ultimate|complete|gold|definitive|goty|game of the year|standard|premium|"
                     r"special|collector'?s|enhanced|digital|director'?s cut|anniversary)\b.*$", re.I)


def base_title(title):
    """'Skull and Bones Deluxe Edition' -> 'Skull and Bones' (to match it with the game in your library)."""
    return EDITION.sub("", title or "").strip() or title


def namespace_of(launch):
    """Epic's game ID from a launch link (com.epicgames.launcher://apps/<namespace>%3A<item>%3A<app>...)."""
    m = re.search(r"apps/([^%/?]+)%3A", launch or "")
    return m.group(1) if m else ""


def free_games():
    """[{title, image, url, start, end, now}] where now=True means free right now (else coming next).
    None if the list couldn't be loaded."""
    raw = http_get(PROMOS, timeout=15)
    if not raw:
        return None
    try:
        elements = json.loads(raw)["data"]["Catalog"]["searchStore"]["elements"]
    except Exception:
        return None
    now, out, seen = datetime.now(timezone.utc).timestamp(), [], set()
    for e in elements:
        promos = e.get("promotions") or {}
        for kind in ("promotionalOffers", "upcomingPromotionalOffers"):
            for group in promos.get(kind) or []:
                for offer in group.get("promotionalOffers") or []:
                    if (offer.get("discountSetting") or {}).get("discountPercentage") != 0:
                        continue  # a discount, not free
                    start, end = _when(offer.get("startDate", "")), _when(offer.get("endDate", ""))
                    if end and end < now:
                        continue
                    key = (e.get("title"), start)
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append(dict(title=e.get("title") or "Mystery game", image=_image(e), url=_page(e),
                                    namespace=e.get("namespace") or "",
                                    start=start, end=end, now=start <= now))
    out.sort(key=lambda g: (not g["now"], g["start"]))
    return out
