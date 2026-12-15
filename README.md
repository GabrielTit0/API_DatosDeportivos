# Plataforma y API de Datos Deportivos (Version5)

Proyecto del curso SIS210, Algoritmos y Estructuras de Datos.

## Estructura

```
Version5/
├── .venv/                  entorno de Python 3.12 propio
├── OddsHarvester/          código base (MIT, Jordan Tete), instalado en modo editable
│   ├── LICENSE.txt         licencia original: se conserva
│   ├── src/oddsharvester/  aquí se edita el scraper
│   └── tests/              pruebas del código base
├── API/
│   ├── fuentes/
│   │   ├── base.py                  interfaz Fuente + Partido, Cuota, Movimiento, Origen
│   │   ├── oddsharvester_fuente.py  adaptador: llama a OddsHarvester desde Python
│   │   └── __init__.py              fábrica crear_fuente("oddsharvester")
│   ├── analisis.py         mejor cuota, margen de cada casa, probabilidades, historial
│   ├── normalizacion.py    alias de equipos: tabla hash + árbol BK (Levenshtein)
│   ├── demo.py             demo completa (consola)
│   ├── demo_html.py        página de la demo
│   └── prueba_liga1.py     primera prueba con la Liga 1
├── tests/test_api.py       pruebas sin red de API/
└── datos/
    ├── crudos/             respuesta original de cada consulta (RF-04), no se sube
    ├── demo.json           informe de la última demo
    ├── demo.html           página para presentar
    └── liga1_resultados.json
```

## Instalar (una sola vez)

```powershell
uv venv --python 3.12 .venv
$env:VIRTUAL_ENV = "$PWD\.venv"; uv pip install -e .\OddsHarvester "playwright==1.65.2" pytest pytest-asyncio boto3
```

`-e` (editable) hace que cualquier cambio en `OddsHarvester/src` se use de inmediato, sin reinstalar.
Playwright queda en 1.65.2 para usar el Chromium que ya está descargado en esta PC.

## Demo

```powershell
.venv\Scripts\python -m API.demo
```

Recolecta en vivo (unos 6 minutos) y abre `datos/demo.html` en el navegador. Incluye:

1. Próximos partidos (0 mientras la Liga 1 está en receso).
2. Últimos resultados de la temporada con 1X2, más/menos 2.5 goles y ambos marcan, y la mejor cuota de cada resultado.
3. Margen de cada casa de apuestas y cuántas veces ganó el favorito.
4. Historial de cuotas del partido más reciente, en un gráfico por resultado.
5. Búsqueda de un equipo, su ficha (estadio, DT, forma, promedios) y sus últimos partidos.
6. Votos de la comunidad de OddsPortal frente a la probabilidad que daba el mercado.
7. Normalización de nombres de equipos con tabla hash y árbol BK.

Opciones: `--partidos 15` para detallar más partidos; `--sin-red` para rehacer la página desde
`datos/demo.json` sin internet (útil al presentar).

Primera prueba, más corta: `.venv\Scripts\python -m API.prueba_liga1`.

## Pruebas

Pruebas de API/ (sin red):

```powershell
.venv\Scripts\python -m pytest -q tests
```

Pruebas del código base:

```powershell
cd OddsHarvester; ..\.venv\Scripts\python -m pytest -q -p no:cacheprovider
```

Las grabaciones de `OddsHarvester/tests/integration/fixtures/` (273 MB) no están en el repositorio.
Las pruebas unitarias no las necesitan; las de integración vienen desactivadas por defecto.

## Cambios hechos al código de OddsHarvester

Todos están marcados con el comentario `Cambio del proyecto (Version5)`.

1. `core/match_details.py`: lee fechas con meses en español ("13 dic. 2026"). Antes, la fecha de esos
   partidos quedaba vacía. Prueba: `tests/core/test_match_details.py`.
2. `core/odds_portal_selectors.py`: OddsPortal cambió en diciembre de 2026 el recuadro del historial de
   cuotas (el título "Cuotas actuales" ya no es un `h3`), y el historial salía vacío. El selector acepta
   la forma vieja y la nueva. Prueba: `tests/core/test_odds_portal_selectors.py`.

## Notas para usar OddsHarvester desde Perú

- Desde Perú, oddsportal.com redirige al espejo `cuotasahora.com`. En las páginas de búsqueda, equipo y
  comunidad esa redirección pierde la ruta, así que el adaptador las pide directo al espejo.
- Los nombres de los comandos en Python son `scrape_upcoming`, `scrape_historic` y `scrape_live`.
- La temporada en curso se pide como `current`, no con el año.

## Licencia

OddsHarvester es software MIT de Jordan Tete (https://github.com/jordantete/OddsHarvester).
Su licencia está en `OddsHarvester/LICENSE.txt` y debe conservarse en cualquier copia.
