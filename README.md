# Avisa carreras

Busca cada semana carreras nuevas en las webs que venden dorsales y en los calendarios, y manda un correo con las que han salido: lugar, fecha, distancia, tipo, kilómetros y tiempo en coche desde Toledo, enlace para comprar el dorsal y web de la organización.

| Zona | Qué avisa |
|---|---|
| Toledo (solo la ciudad) | Asfalto, cross y trail |
| Provincia de Madrid | Solo trail |
| Provincia de Ávila | Solo trail |

```bash
./carreras.py               # busca, avisa de lo nuevo y lo recuerda (lo que hace el temporizador)
./carreras.py --dry-run     # busca y muestra lo nuevo, sin enviar ni recordar
./carreras.py --todas       # todas las que hay ahora, nuevas o no
```

## Cuándo avisa

- Una vez por carrera, cuando aparece. Si se anunció antes de que se pudiera comprar el dorsal, avisa otra vez cuando sale a la venta.
- Si no hay nada nuevo, no manda correo.
- Si una web no responde o ha cambiado, lo dice en el correo y sigue con las demás.

El primer correo trae todas las que hay en ese momento.

## De dónde salen

| Web | Qué aporta |
|---|---|
| [RockTheSport](https://web.rockthesport.com) | Venta de dorsales, con fechas de inscripción |
| [YouEvent](https://youevent.es) | Venta de dorsales, con fechas de inscripción |
| [Evedeport / RunRunSports](https://evedeport.com/inscripciones) | Venta de dorsales, sobre todo en Toledo; no indica el lugar |
| [GoTrail](https://gotrail.run) | Calendario con enlaces a la inscripción y a la organización |
| [Club Running](https://www.clubrunning.es) | Calendario; sin enlaces de inscripción |

La misma carrera vista en varias webs sale una sola vez, con los datos de todas. Las que se venden en otras plataformas (Deporticket, AvaiBook Sports…) llegan por los calendarios.

Se identifica con su nombre, respeta el `robots.txt` de cada web y espera entre consultas; por eso tarda unos minutos. Deporticket y carreraspopulares.com rechazan las consultas automáticas, y no se intenta saltar ese bloqueo.

## El viaje en coche

Los kilómetros y el tiempo se calculan desde el centro de Toledo hasta el pueblo de la carrera, sin contar el tráfico. [Nominatim](https://nominatim.openstreetmap.org) sitúa el pueblo y [OSRM](https://project-osrm.org) calcula la ruta, los dos con datos de © colaboradores de OpenStreetMap. Cada pueblo se consulta una vez y se guarda en `data/rutas.json`. Para salir de otro sitio, cambiar `HOME` en `carreras.py` y borrar ese fichero.

## Limitaciones

- Una carrera que no esté en ninguna de esas webs no se ve.
- El tipo se deduce del nombre y la descripción: alguna puede estar mal clasificada.
- Conviene confirmar los datos en la web de la organización.

## Instalación

Python 3.9 o posterior, sin dependencias.

```bash
git clone https://github.com/LuisDiazUgena/avisa-carreras.git ~/avisa-carreras && cd ~/avisa-carreras
cp .env.example .env && chmod 600 .env     # cuenta de Gmail, contraseña de aplicación y destinatario
cp deploy/systemd/avisa-carreras.* ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now avisa-carreras.timer   # los lunes a las 9:10
python3 -m unittest discover -s tests
```

Para otras zonas hay que cambiar `ZONES`, `zone_of` y las direcciones de cada fuente en `carreras.py`. `avila.json` es el contorno simplificado de la provincia, a partir de los datos de [click_that_hood](https://github.com/codeforgermany/click_that_hood).
