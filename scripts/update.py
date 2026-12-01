#!/usr/bin/env python3
"""Aktualizuje data/premieres.json i data/premieres.csv: nadchodzące
premiery kinowe w Polsce oraz zapowiedzi w serwisach streamingowych.

Źródła (publiczne strony Filmwebu, bez kluczy API, sama biblioteka standardowa):
  * kalendarz premier kinowych https://www.filmweb.pl/premiere/RRRR/MM
  * zapowiedzi VOD https://www.filmweb.pl/vod/upcoming/<platforma>
    (tytuły, których nie ma w HTML, dociągamy z publicznego
    /api/v1/film/{id}/info — tego samego, z którego korzysta strona Filmwebu)

Jeśli któreś źródło zawiedzie, zostają jego poprzednie (przyszłe) premiery.
"""
from __future__ import annotations

import csv
import datetime as dt
import html as htmlmod
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
JSON_PATH = os.path.join(DATA, "premieres.json")
CSV_PATH = os.path.join(DATA, "premieres.csv")
TITLES_PATH = os.path.join(DATA, "titles.json")

TZ = ZoneInfo("Europe/Warsaw")
# Bieżący miesiąc + 5 kolejnych (~6 miesięcy).
MONTHS_AHEAD = 5
DELAY = 0.6
RETRIES = 2
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36 premiery-filmow "
    "(+https://github.com/Woland-IT/premiery-filmow)"
)

VOD_PROVIDERS = [
    {"id": "netflix", "name": "Netflix", "slug": "netflix"},
    {"id": "max", "name": "HBO Max", "slug": "max"},
    {"id": "disney", "name": "Disney+", "slug": "disney"},
    {"id": "amazon", "name": "Amazon Prime Video", "slug": "amazon"},
    {"id": "skyshowtime", "name": "SkyShowtime", "slug": "skyshowtime"},
    {"id": "apple_tv", "name": "Apple TV", "slug": "apple_tv"},
    {"id": "canal_plus", "name": "CANAL+", "slug": "canal_plus_manual"},
    {"id": "canalvod", "name": "CANALVOD", "slug": "canal_plus"},
    {"id": "player", "name": "Player", "slug": "player_plus"},
    {"id": "tvp", "name": "TVP VOD", "slug": "tvp"},
    {"id": "polsat", "name": "POLSAT BOX GO", "slug": "polsat"},
    {"id": "cda", "name": "CDA Premium", "slug": "cda"},
]

IRI_ITEM = re.compile(
    r"\{\s*film:\s*(\d+),\s*vodProvider:\s*\"([^\"]*)\",\s*"
    r"start:\s*\"([^\"]*)\",\s*incompleteDate:\s*\"([^\"]*)\"",
    re.S,
)
DAY_RANGE = re.compile(
    r'<div data-day="\d+" data-date="(\d{4}-\d{2}-\d{2})" '
    r'class="premieresList__dayRange">(.*?)</ul>',
    re.S,
)
BOX_RE = re.compile(
    r'<li class="previewHolder[^"]*premieresList__box[^"]*"(.*?)</li>',
    re.S,
)


def today() -> dt.date:
    return dt.datetime.now(TZ).date()


def month_range(start: dt.date, months_ahead: int) -> list[tuple[int, int]]:
    y, m = start.year, start.month
    out = []
    for i in range(months_ahead + 1):
        yy = y + (m - 1 + i) // 12
        mm = (m - 1 + i) % 12 + 1
        out.append((yy, mm))
    return out


def last_day_of_month(year: int, month: int) -> dt.date:
    if month == 12:
        return dt.date(year, 12, 31)
    return dt.date(year, month + 1, 1) - dt.timedelta(days=1)


def fetch(url: str) -> str:
    last_err = None
    for attempt in range(RETRIES + 1):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
                "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
                "Referer": "https://www.filmweb.pl/",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = resp.read()
                ctype = resp.headers.get("Content-Type", "")
                charset = "utf-8"
                if "charset=" in ctype.lower():
                    charset = ctype.split("charset=", 1)[1].split(";")[0].strip()
                text = raw.decode(charset, "replace")
                if resp.status >= 400:
                    raise RuntimeError(f"HTTP {resp.status} ({len(text)} B)")
                # Strony HTML są duże; odpowiedzi JSON /info mogą mieć ~100 B.
                is_json = "application/json" in ctype.lower() or text.lstrip().startswith("{") or text.lstrip().startswith("[")
                if is_json:
                    if len(text) < 2:
                        raise RuntimeError(f"pusta odpowiedź JSON ({len(text)} B)")
                elif len(text) < 500:
                    raise RuntimeError(f"zbyt krótka odpowiedź HTML ({len(text)} B)")
                return text
        except Exception as exc:
            last_err = exc
            if attempt < RETRIES:
                time.sleep(DELAY * (attempt + 2))
    raise RuntimeError(f"{url}: {last_err}")


def fetch_json(url: str) -> dict:
    text = fetch(url)
    return json.loads(text)


def strip_tags(text: str) -> str:
    text = re.sub(r"<[^>]+>", " ", text or "")
    text = htmlmod.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def text_between(block: str, pattern: str, default: str = "") -> str:
    m = re.search(pattern, block, re.S)
    return strip_tags(m.group(1)) if m else default


def filmweb_url(title: str, year: int | None, film_id: str, typ: str) -> str:
    path = "serial" if typ == "serial" else "film"
    if title and year:
        slug = urllib.parse.quote_plus(title, safe="")
        return f"https://www.filmweb.pl/{path}/{slug}-{year}-{film_id}"
    return f"https://www.filmweb.pl/{path}?id={film_id}"


def parse_incomplete_date(value: str, start: str) -> tuple[str | None, str]:
    if start and re.match(r"\d{4}-\d{2}-\d{2}", start):
        return start[:10], "day"
    if not value or not re.fullmatch(r"\d{8}", value):
        return None, ""
    year, month, day = int(value[:4]), int(value[4:6]), int(value[6:8])
    if year < 2000 or year > 2100 or month == 0:
        return None, ""
    if day == 0:
        return f"{year:04d}-{month:02d}-01", "month"
    try:
        dt.date(year, month, day)
    except ValueError:
        return None, ""
    return f"{year:04d}-{month:02d}-{day:02d}", "day"


def in_window(date_s: str, date_from: dt.date, date_to: dt.date) -> bool:
    try:
        d = dt.date.fromisoformat(date_s)
    except ValueError:
        return False
    return date_from <= d <= date_to


# --- Kino ---------------------------------------------------------------

def parse_cinema_page(page: str) -> list[dict]:
    events = []
    for date_s, section in DAY_RANGE.findall(page):
        for box in BOX_RE.findall(section):
            film_id = text_between(box, r'data-film-id="(\d+)"')
            href = text_between(box, r'class="preview__link" href="([^"]+)"')
            title = text_between(box, r'<h2 class="preview__title">\s*<a[^>]*>(.*?)</a>')
            if not title or not film_id:
                continue
            original = text_between(box, r'class="preview__alternateTitle">(.*?)</')
            if original == title:
                original = ""
            year_s = text_between(box, r'class="preview__year"[^>]*>(.*?)</div>')
            year = int(year_s) if year_s.isdigit() else None
            duration = text_between(box, r'class="preview__duration"[^>]*>(.*?)</div>')
            genres = []
            header = re.search(r'class="preview__genresInHeader"(.*?)</div>', box, re.S)
            genre_src = header.group(1) if header else box
            for g in re.findall(r"<span[^>]*data-i18n=\"entity@genre:\d+\"[^>]*>(.*?)</span>", genre_src):
                name = strip_tags(g)
                if name and name not in genres:
                    genres.append(name)
            countries = []
            cblock = re.search(r'class="preview__detail preview__detail--country"[^>]*>(.*?)</div>', box, re.S)
            if cblock:
                for name in [strip_tags(x) for x in re.findall(r"<span[^>]*>(.*?)</span>", cblock.group(1))]:
                    if name and name not in countries:
                        countries.append(name)
            director = text_between(
                box,
                r'itemprop="director".*?itemprop="name">(.*?)</span>',
            )
            if href.startswith("/"):
                url = "https://www.filmweb.pl" + htmlmod.unescape(href)
            elif href.startswith("http"):
                url = href
            else:
                url = filmweb_url(title, year, film_id, "film")
            events.append({
                "id": f"kino-{film_id}",
                "channel": "kino",
                "date": date_s,
                "date_precision": "day",
                "title": title,
                "original_title": original,
                "year": year,
                "genres": genres,
                "countries": countries,
                "director": director,
                "duration": duration,
                "url": url,
                "film_id": film_id,
                "type": "film",
                "provider": None,
                "provider_name": None,
                "source": "filmweb-premiere",
            })
    return events


def fetch_cinema(date_from: dt.date, date_to: dt.date, previous: list[dict]) -> tuple[list[dict], bool, list[str]]:
    events = []
    stale = False
    errors = []
    prev_by_month: dict[str, list[dict]] = {}
    for ev in previous:
        if ev.get("channel") != "kino":
            continue
        key = (ev.get("date") or "")[:7]
        prev_by_month.setdefault(key, []).append(ev)

    for year, month in month_range(date_from, MONTHS_AHEAD):
        url = f"https://www.filmweb.pl/premiere/{year}/{month:02d}"
        key = f"{year:04d}-{month:02d}"
        try:
            time.sleep(DELAY)
            page = fetch(url)
            if "premieresList" not in page and "premieresList__box" not in page:
                raise RuntimeError("brak kalendarza premier na stronie")
            month_events = [
                ev for ev in parse_cinema_page(page)
                if in_window(ev["date"], date_from, date_to)
            ]
            events.extend(month_events)
            print(f"  kino {key}: {len(month_events)} premier", flush=True)
        except Exception as exc:
            stale = True
            errors.append(f"kino {key}: {exc}")
            kept = [
                ev for ev in prev_by_month.get(key, [])
                if in_window(ev.get("date") or "", date_from, date_to)
            ]
            events.extend(kept)
            print(f"  kino {key}: BŁĄD ({exc}); zostawiam {len(kept)} z poprzedniej listy", flush=True)
    return events, stale, errors


# --- VOD ----------------------------------------------------------------

def parse_vod_html_titles(page: str) -> dict[str, dict]:
    """Tytuł i typ z plakatów w sekcji zapowiedzi (nie z 'najbardziej oczekiwanych')."""
    found: dict[str, dict] = {}
    for ev in parse_vod_html_upcoming(page):
        found[ev["film_id"]] = {
            "title": ev["title"],
            "year": ev.get("year"),
            "type": ev.get("type") or "film",
            "url": ev.get("url") or "",
        }
    return found


def parse_vod_html_upcoming(page: str) -> list[dict]:
    """Pozycje z karuzeli 'Zapowiedzi…' — uzupełnienie, gdy tablica IRI jest pusta."""
    items = []
    seen = set()
    for m in re.finditer(
        r'<div class="simplePoster vodUpcomingSection__item[^"]*"[^>]*>'
        r'(.*?)'
        r'<div class="simplePoster__dateRelative" data-date-relative="(\d+)"',
        page,
        re.S,
    ):
        chunk, incomplete = m.group(1), m.group(2)
        href_m = re.search(r'href="/(film|serial)/([^"]+)-(\d{4})-(\d+)"', chunk)
        if not href_m:
            continue
        typ, slug, year_s, film_id = href_m.groups()
        if film_id in seen:
            continue
        title = text_between(chunk, r'class="simplePoster__title"[^>]*>(.*?)</a>')
        if not title:
            title = htmlmod.unescape(
                re.search(r'title="([^"]+)"', chunk).group(1)
            ).strip() if re.search(r'title="([^"]+)"', chunk) else ""
        if not title:
            continue
        seen.add(film_id)
        items.append({
            "film_id": film_id,
            "incompleteDate": incomplete,
            "start": "",
            "title": title,
            "year": int(year_s),
            "type": typ,
            "url": f"https://www.filmweb.pl/{typ}/{slug}-{year_s}-{film_id}",
        })
    return items


def parse_vod_iri(page: str) -> list[dict]:
    items = []
    for film_id, provider, start, incomplete in IRI_ITEM.findall(page):
        items.append({
            "film_id": film_id,
            "vod_provider_num": provider,
            "start": start,
            "incompleteDate": incomplete,
        })
    return items


def load_title_cache() -> dict:
    if not os.path.exists(TITLES_PATH):
        return {}
    try:
        with open(TITLES_PATH, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_title_cache(cache: dict) -> None:
    os.makedirs(DATA, exist_ok=True)
    tmp = TITLES_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, TITLES_PATH)


def fetch_title_from_api(film_id: str) -> dict | None:
    data = fetch_json(f"https://www.filmweb.pl/api/v1/film/{film_id}/info")
    title = (data.get("title") or "").strip()
    if not title:
        return None
    original = (data.get("originalTitle") or "").strip()
    if original == title:
        original = ""
    typ = data.get("type") or "film"
    if typ not in ("film", "serial"):
        typ = "serial" if "serial" in str(typ) else "film"
    year = data.get("year")
    try:
        year = int(year) if year is not None else None
    except (TypeError, ValueError):
        year = None
    return {
        "title": title,
        "original_title": original,
        "year": year,
        "type": typ,
        "url": filmweb_url(title, year, film_id, typ),
        "fetched": True,
    }


def resolve_title(film_id: str, cache: dict, html_info: dict | None) -> dict | None:
    cached = dict(cache.get(film_id) or {})
    need_api = not cached.get("fetched")
    if need_api:
        try:
            time.sleep(DELAY)
            api = fetch_title_from_api(film_id)
            if api:
                cached = {**cached, **{k: v for k, v in api.items() if v or k == "original_title" or k == "fetched"}}
                cache[film_id] = cached
        except Exception as exc:
            print(f"    tytuł {film_id}: {exc}", flush=True)
    if html_info and html_info.get("title"):
        info = {
            "title": html_info["title"] or cached.get("title"),
            "original_title": cached.get("original_title") or "",
            "year": html_info.get("year") or cached.get("year"),
            "type": html_info.get("type") or cached.get("type") or "film",
            "url": html_info.get("url") or cached.get("url") or "",
            "fetched": cached.get("fetched", False),
        }
        cache[film_id] = {**cached, **{k: v for k, v in info.items() if v or k == "original_title"}}
        return cache[film_id]
    if cached.get("title"):
        return cached
    return None


def fetch_vod(date_from: dt.date, date_to: dt.date, previous: list[dict], cache: dict) -> tuple[list[dict], bool, list[str]]:
    events = []
    stale = False
    errors = []
    prev_by_provider: dict[str, list[dict]] = {}
    for ev in previous:
        if ev.get("channel") != "vod":
            continue
        prev_by_provider.setdefault(ev.get("provider") or "", []).append(ev)

    for provider in VOD_PROVIDERS:
        url = f"https://www.filmweb.pl/vod/upcoming/{provider['slug']}"
        try:
            time.sleep(DELAY)
            page = fetch(url)
            iri = parse_vod_iri(page)
            html_upcoming = parse_vod_html_upcoming(page)
            html_titles = {ev["film_id"]: ev for ev in html_upcoming}
            # Pusta tablica IRI i pusta karuzela to normalny brak zapowiedzi, nie błąd.
            if "vodUpcomingSection" not in page and "vodUpcomingFilmIds" not in page:
                raise RuntimeError("brak listy zapowiedzi na stronie")
            # Uzupełnij IRI pozycjami, które są tylko w HTML (częste na Max, Disney+, Canal+).
            iri_ids = {item["film_id"] for item in iri}
            for ev in html_upcoming:
                if ev["film_id"] not in iri_ids:
                    iri.append({
                        "film_id": ev["film_id"],
                        "vod_provider_num": "",
                        "start": ev.get("start") or "",
                        "incompleteDate": ev["incompleteDate"],
                    })
            month_events = []
            seen = set()
            for item in iri:
                date_s, precision = parse_incomplete_date(item["incompleteDate"], item["start"])
                if not date_s or not in_window(date_s, date_from, date_to):
                    continue
                film_id = item["film_id"]
                key = (film_id, date_s)
                if key in seen:
                    continue
                info = resolve_title(film_id, cache, html_titles.get(film_id))
                if not info or not info.get("title"):
                    continue
                seen.add(key)
                month_events.append({
                    "id": f"vod-{provider['id']}-{film_id}-{date_s}",
                    "channel": "vod",
                    "date": date_s,
                    "date_precision": precision,
                    "title": info["title"],
                    "original_title": info.get("original_title") or "",
                    "year": info.get("year"),
                    "genres": [],
                    "countries": [],
                    "director": "",
                    "duration": "",
                    "url": info.get("url") or filmweb_url(
                        info["title"], info.get("year"), film_id, info.get("type") or "film"
                    ),
                    "film_id": film_id,
                    "type": info.get("type") or "film",
                    "provider": provider["id"],
                    "provider_name": provider["name"],
                    "source": "filmweb-vod",
                })
            events.extend(month_events)
            print(
                f"  vod {provider['name']}: {len(month_events)} premier "
                f"(iri {len(iri)})",
                flush=True,
            )
        except Exception as exc:
            stale = True
            errors.append(f"vod {provider['id']}: {exc}")
            kept = [
                ev for ev in prev_by_provider.get(provider["id"], [])
                if in_window(ev.get("date") or "", date_from, date_to)
            ]
            events.extend(kept)
            print(
                f"  vod {provider['name']}: BŁĄD ({exc}); zostawiam {len(kept)} z poprzedniej listy",
                flush=True,
            )
    return events, stale, errors


# --- Zapis --------------------------------------------------------------

def load_previous() -> dict:
    if not os.path.exists(JSON_PATH):
        return {}
    try:
        with open(JSON_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def sort_key(ev: dict):
    precision_rank = 0 if ev.get("date_precision") == "day" else 1
    typ_rank = 0 if ev.get("type") == "film" else 1
    return (
        ev.get("date") or "",
        precision_rank,
        typ_rank,
        (ev.get("title") or "").lower(),
        ev.get("provider") or "",
    )


def write_json(payload: dict) -> None:
    os.makedirs(DATA, exist_ok=True)
    tmp = JSON_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, JSON_PATH)


def write_csv(events: list[dict]) -> None:
    os.makedirs(DATA, exist_ok=True)
    fieldnames = [
        "date", "date_precision", "channel", "title", "original_title", "year",
        "type", "genres", "countries", "director", "duration",
        "provider_name", "url", "film_id", "source",
    ]
    tmp = CSV_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for ev in events:
            writer.writerow({
                "date": ev.get("date") or "",
                "date_precision": ev.get("date_precision") or "",
                "channel": ev.get("channel") or "",
                "title": ev.get("title") or "",
                "original_title": ev.get("original_title") or "",
                "year": ev.get("year") or "",
                "type": ev.get("type") or "",
                "genres": ", ".join(ev.get("genres") or []),
                "countries": ", ".join(ev.get("countries") or []),
                "director": ev.get("director") or "",
                "duration": ev.get("duration") or "",
                "provider_name": ev.get("provider_name") or "",
                "url": ev.get("url") or "",
                "film_id": ev.get("film_id") or "",
                "source": ev.get("source") or "",
            })
    os.replace(tmp, CSV_PATH)


def collect_genres(events: list[dict]) -> list[dict]:
    counts: dict[str, int] = {}
    for ev in events:
        for name in ev.get("genres") or []:
            counts[name] = counts.get(name, 0) + 1
    return [
        {"id": re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-"), "name": name}
        for name, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0].lower()))
    ]


def main() -> int:
    now = dt.datetime.now(TZ)
    date_from = now.date()
    months = month_range(date_from, MONTHS_AHEAD)
    last_y, last_m = months[-1]
    date_to = last_day_of_month(last_y, last_m)

    print(f"Okno: {date_from} – {date_to}", flush=True)
    previous = load_previous()
    prev_events = previous.get("events") or []
    cache = load_title_cache()
    # uzupełnij cache z poprzednich wydarzeń
    for ev in prev_events:
        fid = ev.get("film_id")
        if fid and ev.get("title") and fid not in cache:
            cache[fid] = {
                "title": ev["title"],
                "original_title": ev.get("original_title") or "",
                "year": ev.get("year"),
                "type": ev.get("type") or "film",
                "url": ev.get("url") or "",
            }

    print("Pobieram premiery kinowe…", flush=True)
    cinema, cinema_stale, cinema_errors = fetch_cinema(date_from, date_to, prev_events)
    print("Pobieram zapowiedzi VOD…", flush=True)
    vod, vod_stale, vod_errors = fetch_vod(date_from, date_to, prev_events, cache)
    save_title_cache(cache)

    events = sorted(cinema + vod, key=sort_key)
    providers_present = []
    seen_p = set()
    for ev in events:
        if ev.get("channel") != "vod":
            continue
        pid = ev.get("provider")
        if pid and pid not in seen_p:
            seen_p.add(pid)
            providers_present.append({
                "id": pid,
                "name": ev.get("provider_name") or pid,
            })
    # zachowaj stałą kolejność z VOD_PROVIDERS
    order = {p["id"]: i for i, p in enumerate(VOD_PROVIDERS)}
    providers_present.sort(key=lambda p: order.get(p["id"], 99))

    payload = {
        "updated_at": now.isoformat(timespec="seconds"),
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "count": len(events),
        "count_kino": len(cinema),
        "count_vod": len(vod),
        "channels": [
            {"id": "kino", "name": "Kino"},
            {"id": "vod", "name": "Streaming"},
        ],
        "providers": providers_present,
        "types": [
            {"id": "film", "name": "Film"},
            {"id": "serial", "name": "Serial"},
        ],
        "genres": collect_genres(cinema),
        "stale": {"kino": cinema_stale, "vod": vod_stale},
        "events": events,
    }
    previous_wo_time = {k: v for k, v in previous.items() if k != "updated_at"}
    payload_wo_time = {k: v for k, v in payload.items() if k != "updated_at"}
    if previous_wo_time == payload_wo_time:
        print(
            f"Brak zmian w danych ({len(cinema)} kinowych, {len(vod)} VOD). "
            "Nie nadpisuję plików.",
            flush=True,
        )
        return 0

    write_json(payload)
    write_csv(events)

    print(
        f"Zapisano {len(cinema)} premier kinowych i {len(vod)} pozycji VOD "
        f"({len(events)} łącznie).",
        flush=True,
    )
    if cinema:
        print(f"  kino: {cinema[0]['date']} – {cinema[-1]['date']}", flush=True)
    if vod:
        print(f"  vod:  {vod[0]['date']} – {sorted(vod, key=sort_key)[-1]['date']}", flush=True)
    errors = cinema_errors + vod_errors
    if errors:
        print("Ostrzeżenia:", flush=True)
        for err in errors:
            print(f"  - {err}", flush=True)
    # Sukces, jeśli udało się cokolwiek zapisać (albo nowe, albo poprzednie).
    if not events:
        print("Brak wydarzeń — nic nie zapisano do pokazania.", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
