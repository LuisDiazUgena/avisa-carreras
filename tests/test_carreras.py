import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import carreras as c  # noqa: E402

TODAY = "2027-01-01"


def race(name="Trail de Prueba", day="2027-03-07", town="El Barraco", zone="Ávila", kind="Trail", **more):
    return c.Race(name, day, town, zone, kind, **{"pages": [f"https://x.es/{name}"], **more})


def ld(data):
    return f'<script type="application/ld+json">{json.dumps(data)}</script>'


class TextTest(unittest.TestCase):
    def test_distances(self):
        self.assertEqual(c.distances("Larga 22 km, corta 9K y 4,5 kilómetros; 700 m D+, 2027"), "22 / 9 / 4,5 km")
        self.assertEqual(c.distances("Media maratón 11 kilómetros"), "21 / 11 km")
        self.assertEqual(c.distances("10K y carrera infantil de 1 km"), "10 km")
        self.assertEqual(c.distances("sin datos"), "")

    def test_dates(self):
        self.assertEqual(c.spanish_dates("17 de abril, 2027 y 14 de Febrero de 2027"), ["2027-04-17", "2027-02-14"])
        self.assertEqual(c.numeric_date("14-02-2027"), "2027-02-14")
        self.assertEqual(c.human_date("2027-03-07"), "domingo 7 de marzo de 2027")


class WantedTest(unittest.TestCase):
    def test_zones(self):
        self.assertEqual(c.zone_of("Toledo", "Toledo"), "Toledo")
        self.assertEqual(c.zone_of("Illescas", "Toledo"), "")  # only the city
        self.assertEqual(c.zone_of("Cebreros", "ÁVILA"), "Ávila")
        self.assertEqual(c.zone_of("Segovia", "Segovia"), "")

    def test_avila_outline(self):
        for lat, lon in ((40.6567, -4.6812), (40.4610, -4.4660), (40.2996, -4.6365)):  # Ávila, Cebreros, La Adrada
            self.assertTrue(c.in_avila(lat, lon))
        for lat, lon in ((40.9429, -4.1088), (39.8628, -4.0273), (40.9701, -5.6635), (None, None)):  # Segovia, Toledo, Salamanca
            self.assertFalse(c.in_avila(lat, lon))

    def test_road_only_in_toledo(self):
        self.assertTrue(c.wanted(race(town="Toledo", zone="Toledo", kind="Asfalto"), TODAY))
        self.assertFalse(c.wanted(race(zone="Madrid", kind="Asfalto"), TODAY))
        self.assertTrue(c.wanted(race(zone="Madrid"), TODAY))
        self.assertFalse(c.wanted(race(day="2026-12-31"), TODAY))

    def test_other_sports(self):
        for name in ("Duatlón Cross", "La Viriato Gravel", "Trail Infantil", "Marcha senderista", "Canicross Trail"):
            self.assertFalse(c.is_race(name), name)
        for name in ("Carrera y marcha solidaria", "Cross Alpino", "San Silvestre Toledana"):
            self.assertTrue(c.is_race(name), name)


class SourcesTest(unittest.TestCase):
    def test_rockthesport_uses_the_dates_not_the_availability(self):
        page = ld({"@type": "SportsEvent", "name": "Alameda Trail", "startDate": "2027-04-16T08:00:00", "sport": "trail",
                   "location": {"address": {"addressLocality": "Torres de la Alameda"}}, "organizer": {"url": "www.alamedatrail.com"},
                   "offers": {"availability": "https://schema.org/SoldOut", "validFrom": "2026-11-12T00:01", "validThrough": "2027-04-09T23:59"}}
                  ) + "<p>Inscripción y Tarifas</p><p>ULTRA | 72K +3050</p><p>33K</p><p>Comprueba tu inscripción</p>"
        r = c.parse_rockthesport(page, "https://web.rockthesport.com/es/event/a", "Madrid")
        self.assertEqual((r.zone, r.kind, r.distances, r.web), ("Madrid", "Trail", "72 / 33 km", "http://www.alamedatrail.com"))
        self.assertTrue(c.on_sale(r, TODAY))

    def test_youevent(self):
        page = """<p>TITAN TRAIL 2027</p><p>FICHA DEL EVENTO</p><p>Fecha del Evento:</p><p>Domingo, 14 de Febrero de 2027</p><p>Lugar:</p>
        <p>PLAZA</p><p>Localidad:</p><p>VILLAREJO DE SALVANÉS</p><p>Provincia:</p><p>MADRID</p><p>Horario/Actividades:</p><p>10:00</p>
        <p>Distancias/Duración:</p><p>17 Km &amp; 700 m D+</p><p>10 Km</p><p>Categorías:</p><p>X</p><p>Fecha Límite Inscripción:</p>
        <p>A partir de Miércoles, 11 de Noviembre de 2026 hasta el Viernes, 12 de Febrero de 2027</p><p>Email Organizador:</p>
        <p>Web Organizador:</p><a href="https://titan.es">x</a><p>Documento del evento:</p>"""
        r = c.parse_youevent(page, "u")
        self.assertEqual((r.name, r.date, r.town, r.zone, r.kind), ("TITAN TRAIL 2027", "2027-02-14", "Villarejo de Salvanés", "Madrid", "Trail"))
        self.assertEqual((r.distances, r.opens, r.closes, r.web), ("17 / 10 km", "2026-11-11", "2027-02-12", "https://titan.es"))

    def test_gotrail_ignores_the_races_nearby(self):
        event = {"name": "Trofeo Valdemoro", "date": "2027-01-10", "town": "Valdemoro", "zone": "Madrid", "url": "g", "about": "Cross popular"}
        page = """<a href="https://www.deporticket.com/1" target="_blank" data-out="website">Sitio web</a>
        <span class="bg-emerald-50">6 kilómetros</span> Eventos cercanos <span class="bg-emerald-50">17 kilómetros</span> 17 km (700 m D+)"""
        r = c.parse_gotrail(page, event)
        self.assertEqual((r.kind, r.distances, r.buy, r.web), ("Cross", "6 km", "https://www.deporticket.com/1", ""))

    def test_evedeport_knows_only_the_city(self):
        item = '<h2><a href="https://r.es/{0}">{0}</a></h2><span class="font-lato">31-12-2026</span>'
        page = "".join(item.format(n) for n in ("XLIV San Silvestre Toledana", "Carrera de Cobisa (Toledo)"))
        self.assertEqual([r.zone for r in c.parse_evedeport(page)], ["Toledo", ""])


class CombineTest(unittest.TestCase):
    def test_one_race_from_several_sources(self):
        found = c.combine([race("XII Trail la Cebrera", distances="28 km"), race("Trail La Cebrera", web="https://w.es"),
                           race("XIII TRAIL LA CEBRERA (EL BARRACO)", town="", zone="", buy="https://b.es")])
        self.assertEqual(len(found), 1)
        self.assertEqual((found[0].distances, found[0].web, found[0].buy), ("28 km", "https://w.es", "https://b.es"))

    def test_same_day_in_the_city_are_two(self):
        two = [race("Carrera Popular del Corpus", town="Toledo", zone="Toledo"), race("Carrera de la Diabetes", town="Toledo", zone="Toledo")]
        self.assertEqual(len(c.combine(two)), 2)


class NewsTest(unittest.TestCase):
    def test_once_and_again_when_it_goes_on_sale(self):
        r = race()
        self.assertEqual(c.news([r], [], TODAY), ([r], []))
        seen = c.remember([], [r], TODAY)
        self.assertEqual(c.news([r], seen, TODAY), ([], []))
        r.buy = "https://b.es"
        self.assertEqual(c.news([r], seen, TODAY), ([], [r]))
        seen = c.remember(seen, [r], TODAY)
        self.assertEqual(len(seen), 1)
        self.assertEqual(c.news([r], seen, TODAY), ([], []))

    def test_closed_or_not_open_yet(self):
        self.assertEqual(c.news([race(buy="b", closes="2026-12-31")], [], TODAY), ([], []))
        future = race(buy="b", opens="2027-01-25", closes="2027-03-01")
        self.assertFalse(c.on_sale(future, TODAY))
        self.assertIn("se abre el lunes 25 de enero", c.status(future, TODAY))

    def test_forgets_races_already_run(self):
        self.assertEqual(c.remember([{"race": c.asdict(race(day="2026-12-01")), "on_sale": True}], [], TODAY), [])

    def test_drive(self):
        self.assertEqual(c.drive_text(117.2, 84), "A 117 km de Toledo · 1 h 25 min en coche")
        self.assertEqual(c.drive_text(49, 44), "A 49 km de Toledo · 45 min en coche")
        self.assertEqual(c.drive_text(150, 118), "A 150 km de Toledo · 2 h en coche")
        r = race(drive="A 105 km de Toledo · 1 h 25 min en coche")
        for body in (c.as_text([r], [], [], TODAY), c.as_html([r], [], [], TODAY)):
            self.assertIn(r.drive, body)

    def test_email_escapes_what_sites_say(self):
        body = c.as_html([race("<script>x</script>", web="https://w.es")], [], [], TODAY)
        self.assertNotIn("<script>", body)
        self.assertEqual(c.clean_url("javascript:alert(1)"), "")


if __name__ == "__main__":
    unittest.main()
