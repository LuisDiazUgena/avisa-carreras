#!/usr/bin/env python3
"""Looks for new races on sale and emails them once a week.

    ./carreras.py               # checks, emails what is new and remembers it
    ./carreras.py --dry-run     # checks and shows, without emailing or remembering
    ./carreras.py --todas       # every race on sale now, new or not (no email)

What counts: any race on foot in the city of Toledo (road or trail), and trail races in the
provinces of Madrid and Ávila. A race is announced once, and once more if it was announced before
its bibs could be bought and now they can.
"""
from __future__ import annotations

import argparse
import html
import json
import os
import re
import smtplib
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STATE = ROOT / "data" / "vistas.json"
ROUTES = ROOT / "data" / "rutas.json"
HOME = ("Toledo", 39.8628, -4.0273)  # where the drives start: the city, not an address
AVILA = json.loads((ROOT / "avila.json").read_text())

# An honest name: a few dozen requests a week, for personal use
USER_AGENT = "avisa-carreras/1.0 (aviso personal semanal; +https://github.com/LuisDiazUgena/avisa-carreras)"
DELAY = {"www.clubrunning.es": 5}  # seconds between requests: what its robots.txt asks for
DEFAULT_DELAY = 1.5

ZONES = ["Toledo", "Madrid", "Ávila"]
MONTHS = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
          "octubre", "noviembre", "diciembre"]
WEEKDAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]

TRAIL = re.compile(r"trail|monta[ñn]a|\balpin|\bsky ?rac|\bskyrun|kil[oó]metro vertical|\bmountain", re.I)
CROSS = re.compile(r"\bcross\b|campo a trav[eé]s", re.I)
NOT_RUNNING = re.compile(r"duatl|triatl|acuatl|cicl|\bbtt\b|\bmtb\b|gravel|bike|nataci|traves[ií]a a nado|orientaci"
                         r"|canicross|hybrid|h[ií]brid|obst[aá]culos|virtual|contrarreloj|\bcamp\b|\bcampus\b", re.I)
ONLY_WALK_OR_KIDS = re.compile(r"marcha|senderis|caminata|ruta\b|infantil|escolar|menores", re.I)
A_RACE = re.compile(r"trail|carrera|cross|marat|silvestre|\d ?k\b|legua|milla|run", re.I)

# Where bibs are sold; any other site a race links to is taken for the organiser's
PLATFORMS = ("rockthesport.com", "youevent.es", "runrunsports.com", "evedeport.", "sportmaniacs.com", "deporticket.com",
             "deporchip.com", "buscametas.com", "orycronsport.com", "avaibooksports.com", "dorsalchip.es", "laetus.es",
             "carreraspopulares.com", "trackingsport.com", "mychip.es", "cronomur.es", "runnink.com", "ticketrun.es",
             "ccnorte.com", "timinglap.com", "championchip", "xipgroc.cat", "njuko.", "ticketsports", "eventbrite.")


@dataclass
class Race:
    name: str
    date: str                 # ISO
    town: str
    zone: str                 # one of ZONES
    kind: str                 # Trail, Cross or Asfalto
    distances: str = ""
    buy: str = ""             # where the bib is sold
    web: str = ""             # the organiser's site
    opens: str = ""           # registration dates, ISO
    closes: str = ""
    pages: list[str] = field(default_factory=list)  # where it was found
    drive: str = ""           # from HOME, by car


# ---------- text and dates ----------

def plain(text: str) -> str:
    """Lower case, no accents, single spaces."""
    text = unicodedata.normalize("NFD", text.lower())
    text = "".join(c for c in text if unicodedata.category(c) != "Mn")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def to_text(page: str) -> str:
    """The visible text of a page, one line per piece."""
    page = re.sub(r"(?s)<!--.*?-->|<(script|style|svg)\b.*?</\1>", " ", page)
    page = html.unescape(re.sub(r"<[^>]+>", "\n", page))
    return "\n".join(line for line in (re.sub(r"\s+", " ", x).strip() for x in page.split("\n")) if line)


def spanish_dates(text: str) -> list[str]:
    """"17 de abril, 2027", "14 de Febrero de 2027" → ISO dates"""
    found = []
    for day, month, year in re.findall(r"(\d{1,2}) de (\w+)(?:,| de) (\d{4})", text, re.I):
        if month.lower() in MONTHS:
            found.append(date(int(year), MONTHS.index(month.lower()) + 1, int(day)).isoformat())
    return found


def numeric_date(text: str) -> str:
    """"14/02/2027" or "14-02-2027" → ISO"""
    day, month, year = re.split(r"[/-]", text.strip())
    return date(int(year), int(month), int(day)).isoformat()


def human_date(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{WEEKDAYS[d.weekday()]} {d.day} de {MONTHS[d.month - 1]} de {d.year}"


def distances(text: str) -> str:
    """Every distance in km a text mentions, longest first: "22 / 9 / 4,5 km" """
    found = {float(n.replace(",", ".")) for n in re.findall(r"(?<![\d.,])(\d{1,3}(?:[.,]\d{1,3})?) ?(?:km|k|kil[oó]metros)\b", text, re.I)}
    if re.search(r"medi[ao] marat[oó]n", text, re.I):
        found.add(21.0)
    if re.search(r"(?<!media )(?<!medio )marat[oó]n", text, re.I):
        found.add(42.0)
    shortest = 3 if max(found, default=0) >= 5 else 1  # below that, next to a longer one, are the children's
    items = [f"{n:g}".replace(".", ",") for n in sorted((n for n in found if shortest <= n <= 200), reverse=True)]
    return " / ".join(items) + " km" if items else ""


def json_ld(page: str, kind: str) -> list[dict]:
    """The schema.org objects of a type that a page carries."""
    found = []
    for block in re.findall(r'(?s)<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page):
        try:
            data = json.loads(block, strict=False)
        except json.JSONDecodeError:
            continue
        found += [x for x in (data if isinstance(data, list) else [data]) if isinstance(x, dict) and x.get("@type") == kind]
    return found


# ---------- what is wanted ----------

def in_avila(lat, lon) -> bool:
    """Whether a point is inside the province of Ávila (ray casting on its outline)."""
    try:
        lat, lon = float(lat), float(lon)
    except (TypeError, ValueError):
        return False
    inside = False
    for (x1, y1), (x2, y2) in zip(AVILA, AVILA[1:] + AVILA[:1]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def zone_of(town: str, province: str) -> str:
    """The zone a place falls in, or "" if it is of no interest: of Toledo, only the city."""
    province = plain(province)
    if province in ("madrid", "comunidad de madrid"):
        return "Madrid"
    if province == "avila":
        return "Ávila"
    return "Toledo" if province == "toledo" and plain(town) == "toledo" else ""


def kind_of(text: str) -> str:
    return "Trail" if TRAIL.search(text) else "Cross" if CROSS.search(text) else "Asfalto"


def is_race(name: str) -> bool:
    """A race on foot for adults, not cycling, a triathlon, a walk or a children's race."""
    if NOT_RUNNING.search(name):
        return False
    return not ONLY_WALK_OR_KIDS.search(name) or bool(A_RACE.search(name) and not re.search(r"infantil|escolar|menores", name, re.I))


def wanted(race: Race, today: str) -> bool:
    return (race.date >= today and race.zone in ZONES and is_race(race.name)
            and (race.zone == "Toledo" or race.kind == "Trail"))


def is_platform(url: str) -> bool:
    host = urllib.parse.urlparse(url).netloc.lower()
    return any(p in host for p in PLATFORMS)


def clean_url(url: str) -> str:
    url = html.unescape(url or "").strip()
    if url and "://" not in url and "." in url:
        url = "http://" + url
    return url if url.startswith(("http://", "https://")) else ""


# ---------- requests ----------

_last: dict[str, float] = {}
_robots: dict[str, urllib.robotparser.RobotFileParser] = {}


def _get(url: str) -> str:
    host = urllib.parse.urlparse(url).netloc
    wait = _last.get(host, 0) + DELAY.get(host, DEFAULT_DELAY) - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept-Language": "es-ES,es;q=0.9"})
    try:
        with urllib.request.urlopen(req, timeout=60) as res:
            data = res.read()
            charset = res.headers.get_content_charset()
    finally:
        _last[host] = time.monotonic()
    try:
        return data.decode(charset or "utf-8")
    except (UnicodeDecodeError, LookupError):
        return data.decode("cp1252", "replace")  # YouEvent


def fetch(url: str) -> str:
    """A page, if the site's robots.txt lets us read it."""
    parts = urllib.parse.urlparse(url)
    if parts.netloc not in _robots:
        rules = urllib.robotparser.RobotFileParser()
        try:
            rules.parse(_get(f"{parts.scheme}://{parts.netloc}/robots.txt").splitlines())
        except urllib.error.HTTPError as e:
            if e.code >= 500:
                raise
            rules.parse([])  # there is none
        _robots[parts.netloc] = rules
    if not _robots[parts.netloc].can_fetch(USER_AGENT, url):
        raise PermissionError(f"robots.txt no permite {url}")
    return _get(url)


# ---------- sources ----------

def parse_rockthesport(page: str, url: str, province: str) -> Race | None:
    events = json_ld(page, "SportsEvent")
    if not events:
        raise ValueError(f"ficha sin datos: {url}")
    e = events[0]
    town = e["location"]["address"].get("addressLocality", "")
    text = to_text(page)
    start = text.find("Inscripción y Tarifas")
    fees = text[start:text.find("Comprueba tu inscripción", start)] if start >= 0 else ""
    sport = e.get("sport", "")
    if sport not in ("running", "") and "trail" not in sport:
        return None
    offer = e.get("offers") or {}  # its availability says SoldOut even when it is open: only the dates count
    return Race(e["name"].strip(), e["startDate"][:10], town, zone_of(town, province), kind_of(f"{sport} {e['name']} {fees}"),
                distances(fees) or distances(e.get("description", "")), url, clean_url((e.get("organizer") or {}).get("url", "")),
                offer.get("validFrom", "")[:10], offer.get("validThrough", "")[:10], [url])


def rockthesport(today: str) -> list[Race]:
    base = "https://web.rockthesport.com/es"
    races, seen = [], set()
    for path, province, only in (("sport/trail/location/espana/madrid", "Madrid", None), ("location/espana/madrid", "Madrid", TRAIL),
                                 ("sport/trail/location/espana/avila", "Ávila", None), ("location/espana/toledo", "Toledo", None)):
        page = fetch(f"{base}/{path}")
        lists = json_ld(page, "ItemList")
        if not lists and "no hay próximas pruebas" not in page:
            raise ValueError(f"listado sin datos: {path}")
        for item in (lists[0]["itemListElement"] if lists else []):
            if item["url"] in seen or not is_race(item["name"]) or (only and not only.search(item["name"])):
                continue
            seen.add(item["url"])
            race = parse_rockthesport(fetch(item["url"]), item["url"], province)
            if race:
                races.append(race)
    return races


def parse_youevent(page: str, url: str) -> Race:
    text = to_text(page)
    head, _, text = text.partition("FICHA DEL EVENTO")
    if not text:
        raise ValueError(f"ficha sin datos: {url}")
    name = head.strip().split("\n")[-1]

    def value(label: str, end: str) -> str:
        m = re.search(rf"^{label}[^\n]*\n(.*?)^{end}", text, re.S | re.M)
        return m.group(1).strip() if m else ""

    town = value("Localidad:", "Provincia:").title().replace(" De ", " de ").replace(" Del ", " del ").replace(" La ", " la ").replace(" El ", " el ")
    dates = spanish_dates(value("Fecha Límite Inscripción:", r"(?:Email|Teléfono|Web) Organizador:"))
    web = re.search(r'(?s)Web Organizador:(?:(?!Documento del evento).)*?href="([^"]+)"', page)
    dist = value("Distancias/Duración:", "Categorías:")
    return Race(name, spanish_dates(value("Fecha del Evento:", "Lugar:"))[0], town,
                zone_of(town, value("Provincia:", "Horario")), kind_of(f"{name} {dist}"), distances(re.sub(r"[\d.,]+ ?m\b", "", dist)),
                url, clean_url(web.group(1)) if web else "", dates[0] if len(dates) > 1 else "", dates[-1] if dates else "", [url])


def youevent(today: str) -> list[Race]:
    page = fetch("https://youevent.es/sport/Listados.asp")
    listed = re.findall(r"""(?s)name='id_competicion' value="(\d+)"(?:(?!</form>).)*</form>\s*([^<]+)<BR><b>(\d\d/\d\d/\d{4})""", page)
    if not listed:
        raise ValueError("listado sin carreras (¿ha cambiado la web?)")
    races = []
    for number, name, day in dict.fromkeys(listed):
        name = html.unescape(name).strip()
        if numeric_date(day) >= today and is_race(name) and (TRAIL.search(name) or "toled" in plain(name)):
            url = f"https://youevent.es/sport/Tabla_FichaEventoDeportivo.asp?id_competicion={number}"
            races.append(parse_youevent(fetch(url), url))
    return races


def gotrail_list(page: str, region: str) -> list[dict]:
    """The events of a calendar page that fall in one of the zones: name, date, town, zone and url."""
    found = []
    for item in (json_ld(page, "ItemList") or [{"itemListElement": []}])[0]["itemListElement"]:
        e = item["item"]
        place = e["location"]
        town = place["address"].get("addressLocality") or ""
        geo = place.get("geo") or {}
        province = {"madrid": "Madrid", "castilla-la-mancha": "Toledo"}.get(region) or ("Ávila" if in_avila(geo.get("latitude"), geo.get("longitude")) else "")
        if zone := zone_of(town, province):
            found.append({"name": e["name"], "date": e["startDate"][:10], "town": town, "zone": zone, "url": e["url"], "about": e.get("description", "")})
    return found


def parse_gotrail(page: str, event: dict) -> Race:
    page = page.split("Eventos cercanos")[0]  # other races follow
    text = to_text(page)
    chips = " ".join(re.findall(r'bg-emerald-50[^>]*>([^<]+)<', page))
    # The description, and the climb if the page gives one: a road race has none
    kind = kind_of(f"{event['name']} {event['about']}")
    if kind != "Trail" and re.search(r"\d ?m ?\(?D\+|desnivel positivo|carrera (?:de|por) montaña", text):
        kind = "Trail"
    offer = next((e["offers"].get("url", "") for e in json_ld(page, "SportsEvent") if isinstance(e.get("offers"), dict)), "")
    site = re.search(r'<a href="([^"]+)"[^>]*data-out="website"', page)
    links = [clean_url(u) for u in [offer, site.group(1) if site else ""] + re.findall(r'<a href="(https?://[^"]+)"[^>]*rel="nofollow', page)]
    return Race(event["name"], event["date"], event["town"], event["zone"], kind, distances(chips),
                next((u for u in links if is_platform(u)), ""), next((u for u in links[:2] if u and not is_platform(u)), ""),
                pages=[event["url"]])


def gotrail(today: str) -> list[Race]:
    races = []
    for region in ("madrid", "castilla-leon", "castilla-la-mancha"):
        url, number = f"https://gotrail.run/calendario-montana/espana/{region}", 1
        page = fetch(url)
        if not json_ld(page, "ItemList"):
            raise ValueError(f"calendario sin carreras: {region}")
        while True:
            for event in gotrail_list(page, region):
                if event["date"] >= today and is_race(event["name"]):
                    races.append(parse_gotrail(fetch(event["url"]), event))
            number += 1
            if number > 30 or f"{region}?page={number}" not in page:
                break
            page = fetch(f"{url}?page={number}")
    return races


def clubrunning_list(page: str) -> list[Race]:
    found = []
    for url, name, day, place, kind in re.findall(
            r'(?s)<a href="(https://www\.clubrunning\.es/carrera/[^"]+)"\s+title="Ficha.*?<h3[^>]*>(.*?)</h3>'
            r".*?calendar_today</span>(.*?)</div>.*?location_on</span>(.*?)</div>.*?route</span>(.*?)</div>", page):
        name, place = html.unescape(name).strip(), html.unescape(place).strip()
        town, _, province = (x.strip() for x in place.rpartition(","))
        dates = spanish_dates(day)
        if dates:
            found.append(Race(name, dates[0], town, zone_of(town, province), kind_of(f"{name} {kind}"), pages=[url]))
    return found


def clubrunning(today: str) -> list[Race]:
    races = []
    for province in ("Toledo", "Madrid", "Avila"):
        number = 1
        page = fetch(f"https://www.clubrunning.es/calendario/provincia/{province}")
        if not clubrunning_list(page):
            raise ValueError(f"calendario sin carreras: {province}")
        while True:
            races += [r for r in clubrunning_list(page) if wanted(r, today)]
            number += 1
            if number > 20 or f"&page={number}" not in html.unescape(page):
                break
            page = fetch(f"https://www.clubrunning.es/calendario.php?provincia={province}&page={number}")
    for race in races:  # its own page has the distance; the links to register need an account
        about = " ".join(e.get("description", "") for e in json_ld(fetch(race.pages[0]), "SportsEvent"))
        race.distances = distances(about)
    return races


def parse_evedeport(page: str) -> list[Race]:
    """RunRunSports' races, which Evedeport lists with name and date but no place: only those named
    after Toledo can be told apart; the rest give the buying link to races found elsewhere."""
    found = []
    for url, name, day in re.findall(r'(?s)<h2><a href="([^"]+)">(.*?)</a></h2>.*?<span class="font-lato">([\d-]+)</span>', page):
        name = html.unescape(name).strip()
        city = re.search(r"\btoled(?:o|an[oa])\b", plain(re.sub(r"\([^)]*\)", "", name)))
        found.append(Race(name, numeric_date(day), "Toledo" if city else "", "Toledo" if city else "", kind_of(name), buy=url, pages=[url]))
    return found


def evedeport(today: str) -> list[Race]:
    races = parse_evedeport(fetch("https://evedeport.com/inscripciones"))
    if not races:
        raise ValueError("listado sin carreras (¿ha cambiado la web?)")
    return races


# The ones that sell the bibs first: their data win over the calendars'
SOURCES = {"RockTheSport": rockthesport, "YouEvent": youevent, "GoTrail": gotrail, "Club Running": clubrunning,
           "Evedeport / RunRunSports": evedeport}


# ---------- one race, several sources ----------

GENERIC = set(plain("carrera carreras popular populares solidaria trail trails running run race cross san silvestre maraton media medio "
                    "marcha villa ciudad montaña de del la las el los y en por a con memorial trofeo edicion gran ultra km k toledo madrid "
                    "avila sierra subida vuelta nocturna senderista urbana i ii iii iv v vi vii viii ix x").split())


def words(name: str) -> set[str]:
    """What tells a race's name apart: not "carrera popular", its edition or the year."""
    return {w for w in plain(name).split() if w not in GENERIC and len(w) > 2 and not w.isdigit() and not re.fullmatch(r"[ivxl]+|\d+k?", w)}


def same_race(a: Race, b: Race) -> bool:
    if set(a.pages) & set(b.pages):
        return True
    if a.date != b.date or (a.zone and b.zone and a.zone != b.zone):
        return False
    wa, wb = words(a.name), words(b.name)
    if a.town and plain(a.town) == plain(b.town) and plain(a.town) not in ("toledo", "madrid"):
        return True  # two races in a village on the same day are one
    return bool(wa & wb) or plain(a.name) == plain(b.name)


def combine(races: list[Race]) -> list[Race]:
    """Each race once, with what every source knows of it."""
    result: list[Race] = []
    for r in races:
        twin = next((x for x in result if same_race(x, r)), None)
        if not twin:
            result.append(Race(**{**asdict(r), "pages": list(r.pages)}))
            continue
        for key in ("town", "zone", "distances", "buy", "web", "opens", "closes"):
            if not getattr(twin, key):
                setattr(twin, key, getattr(r, key))
        if r.kind == "Trail":
            twin.kind = "Trail"
        twin.pages += [p for p in r.pages if p not in twin.pages]
    return result


def check_buying(race: Race) -> None:
    """Asks the platform of a buying link found elsewhere for the registration dates, and drops the
    link if it is for another edition."""
    if not race.buy or race.buy in race.pages:
        return
    if "youevent.es" in race.buy:
        sold = parse_youevent(fetch(race.buy), race.buy)
    elif "web.rockthesport.com" in race.buy:
        sold = parse_rockthesport(fetch(race.buy), race.buy, "")
    else:
        return
    if not sold or abs((date.fromisoformat(sold.date) - date.fromisoformat(race.date)).days) > 1:
        race.buy = ""
        return
    race.opens, race.closes = sold.opens, sold.closes
    race.web = race.web or sold.web
    race.distances = race.distances or sold.distances


# ---------- the drive ----------

def drive_text(km: float, minutes: float) -> str:
    """"A 117 km de Toledo · 1 h 25 min en coche", to the nearest five minutes"""
    hours, rest = divmod(max(5, 5 * round(minutes / 5)), 60)
    length = " ".join(x for x in (f"{hours} h" if hours else "", f"{rest} min" if rest else "") if x)
    return f"A {round(km)} km de {HOME[0]} · {length} en coche"


def route(town: str, zone: str) -> list[float]:
    """Kilometres and minutes by car from HOME to a town, without traffic: OpenStreetMap's search
    places it and OSRM works out the way. Both are APIs open to light use, so no robots.txt here."""
    query = urllib.parse.urlencode({"q": f"{town}, {zone}, España", "format": "jsonv2", "limit": 1,
                                    "countrycodes": "es", "featureType": "settlement"})
    places = json.loads(_get(f"https://nominatim.openstreetmap.org/search?{query}"))
    if not places or plain(zone) not in plain(places[0]["display_name"]):
        raise ValueError("no se encuentra el lugar")
    lat, lon = float(places[0]["lat"]), float(places[0]["lon"])
    found = json.loads(_get(f"https://router.project-osrm.org/route/v1/driving/{HOME[2]},{HOME[1]};{lon},{lat}?overview=false"))
    return [round(found["routes"][0]["distance"] / 1000, 1), round(found["routes"][0]["duration"] / 60)]


def add_drives(races: list[Race]) -> None:
    """Fills in the drive to each race; each town is looked up only once and kept."""
    routes = json.loads(ROUTES.read_text()) if ROUTES.exists() else {}
    failed = set()
    for race in races:
        key = f"{plain(race.town)}|{race.zone}"
        if not race.town or plain(race.town) == plain(HOME[0]) or key in failed:
            continue
        if key not in routes:
            try:
                routes[key] = route(race.town, race.zone)
            except Exception as e:  # noqa: BLE001 - the race is announced without it
                failed.add(key)
                print(f"Sin ruta a {race.town}: {e}", file=sys.stderr)
                continue
        race.drive = drive_text(*routes[key])
    ROUTES.parent.mkdir(exist_ok=True)
    ROUTES.write_text(json.dumps(routes, indent=2, ensure_ascii=False))


# ---------- what is new ----------

def closed(race: Race, today: str) -> bool:
    return bool(race.closes) and race.closes < today


def on_sale(race: Race, today: str) -> bool:
    return bool(race.buy) and race.opens <= today and not closed(race, today)


def news(races: list[Race], seen: list[dict], today: str) -> tuple[list[Race], list[Race]]:
    """The races never announced, and those announced before their bibs were on sale that now are."""
    fresh, opened = [], []
    known = [(Race(**s["race"]), s["on_sale"]) for s in seen]
    for r in races:
        before = [was_on_sale for old, was_on_sale in known if same_race(old, r)]
        if closed(r, today):
            continue
        if not before:
            fresh.append(r)
        elif on_sale(r, today) and not any(before):
            opened.append(r)
    return fresh, opened


def remember(seen: list[dict], announced: list[Race], today: str) -> list[dict]:
    """What has been announced, without the races already run."""
    kept = [s for s in seen if s["race"]["date"] >= today and not any(same_race(Race(**s["race"]), r) for r in announced)]
    return kept + [{"race": asdict(r), "on_sale": on_sale(r, today)} for r in announced]


# ---------- email ----------

def status(race: Race, today: str) -> str:
    if closed(race, today):
        return "Inscripción cerrada"
    if race.opens > today and race.opens == race.closes:
        return "Fechas de inscripción sin publicar"  # what YouEvent shows until they are set
    if race.opens > today:
        return f"La inscripción se abre el {human_date(race.opens)}"
    if race.closes:
        return f"Inscripción abierta hasta el {human_date(race.closes)}"
    return ""


def links(race: Race, today: str) -> list[tuple[str, str]]:
    found = [("Página de inscripción" if race.opens > today else "Comprar dorsal", race.buy)] if race.buy else []
    if race.web:
        found.append(("Web de la organización", race.web))
    if len(found) < 2 and race.pages and race.pages[0] != race.buy:
        found.append(("Ficha de la carrera", race.pages[0]))
    return found


def facts(race: Race) -> str:
    place = race.town if plain(race.town) == plain(race.zone) else f"{race.town} ({race.zone})"
    return " · ".join(x for x in (place, human_date(race.date), race.distances or "distancia sin publicar", race.kind) if x)


def sections(fresh: list[Race], opened: list[Race]) -> list[tuple[str, list[Race]]]:
    found = [("Ya se puede comprar el dorsal", sorted(opened, key=lambda r: r.date))] if opened else []
    for zone in ZONES:
        if some := sorted((r for r in fresh if r.zone == zone), key=lambda r: r.date):
            found.append((f"Nuevas en {zone}", some))
    return found


def as_text(fresh: list[Race], opened: list[Race], errors: list[str], today: str) -> str:
    lines = []
    for title, races in sections(fresh, opened):
        lines += [title.upper(), ""]
        for r in races:
            lines += [r.name, facts(r)] + [x for x in (r.drive, status(r, today)) if x] + [f"{label}: {url}" for label, url in links(r, today)] + [""]
    if errors:
        lines += ["No se ha podido consultar:"] + [f"- {e}" for e in errors] + [""]
    return "\n".join(lines)


def as_html(fresh: list[Race], opened: list[Race], errors: list[str], today: str) -> str:
    esc = html.escape
    out = ['<div style="font-family:sans-serif;max-width:640px;color:#222">']
    for title, races in sections(fresh, opened):
        out.append(f'<h2 style="font-size:18px;margin:24px 0 8px">{esc(title)}</h2>')
        for r in races:
            state = status(r, today)
            out.append(f'<div style="border:1px solid #ddd;border-radius:8px;padding:12px 14px;margin:0 0 10px"><b>{esc(r.name)}</b>'
                       f'<div style="margin:4px 0">{esc(facts(r))}</div>'
                       + (f'<div style="margin:4px 0">{esc(r.drive)}</div>' if r.drive else "")
                       + (f'<div style="margin:4px 0;color:#666">{esc(state)}</div>' if state else "")
                       + " · ".join(f'<a href="{esc(url)}">{esc(label)}</a>' for label, url in links(r, today)) + "</div>")
    if errors:
        out.append('<p style="color:#666">No se ha podido consultar:<br>' + "<br>".join(esc(e) for e in errors) + "</p>")
    return "".join(out) + "</div>"


def subject(fresh: list[Race], opened: list[Race]) -> str:
    total = len(fresh) + len(opened)
    if not total:
        return "Carreras: hay webs que no se han podido consultar"
    first = min(fresh + opened, key=lambda r: r.date).name
    return f"Carreras: {first}" if total == 1 else f"{total} carreras nuevas: {first} y {total - 1} más"


def send(fresh: list[Race], opened: list[Race], errors: list[str], today: str) -> None:
    msg = EmailMessage()
    msg["Subject"] = " ".join(subject(fresh, opened).split())
    msg["From"] = f"Avisa carreras <{os.environ['SMTP_USER']}>"
    msg["To"] = os.environ["NOTIFY_TO"]
    msg.set_content(as_text(fresh, opened, errors, today))
    msg.add_alternative(as_html(fresh, opened, errors, today), subtype="html")
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=30) as smtp:
        smtp.login(os.environ["SMTP_USER"], os.environ["SMTP_PASSWORD"])
        smtp.send_message(msg)


def load_env() -> None:
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("'\""))


def main() -> int:
    parser = argparse.ArgumentParser(description="Aviso semanal de carreras nuevas en Toledo, Madrid y Ávila")
    parser.add_argument("--dry-run", action="store_true", help="comprobar sin enviar ni recordar")
    parser.add_argument("--todas", action="store_true", help="ver todas las que hay, nuevas o no")
    args = parser.parse_args()
    load_env()
    today = datetime.now().date().isoformat()

    found, errors = [], []
    for name, source in SOURCES.items():
        try:
            races = source(today)
            found += races
            print(f"{name}: {len(races)} carreras leídas", file=sys.stderr)
        except Exception as e:  # noqa: BLE001 - one site failing must not stop the others
            errors.append(f"{name}: {e}")
            print(f"ERROR {name}: {e}", file=sys.stderr)
    races = [r for r in combine(found) if wanted(r, today)]

    for race in races:
        try:
            check_buying(race)
        except Exception as e:  # noqa: BLE001 - the link still stands
            print(f"Sin comprobar {race.buy}: {e}", file=sys.stderr)

    seen = json.loads(STATE.read_text()) if STATE.exists() and not args.todas else []
    fresh, opened = news(races, seen, today)
    add_drives(fresh + opened)
    print(as_text(fresh, opened, errors, today) or "Nada nuevo")
    if args.dry_run or args.todas:
        return 0
    if fresh or opened or errors:
        send(fresh, opened, errors, today)
        print("Correo enviado")
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(remember(seen, fresh + opened, today), indent=2, ensure_ascii=False))
    return 1 if len(errors) == len(SOURCES) else 0


if __name__ == "__main__":
    sys.exit(main())
