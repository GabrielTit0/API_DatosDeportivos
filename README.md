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
│   ├── db/                 base de datos: esquema.sql (tablas del cap. 7) y repositorio.py (todo el SQL)
│   ├── servidor/           API REST v1 con FastAPI: app.py, esquemas.py, seguridad.py (cubeta de fichas)
│   ├── valor/              motor de valor (fase 4)
│   │   ├── cuotas.py       mejor cuota incremental, arbitraje, Shin, valor esperado, Kelly
│   │   ├── alertas.py      ventana con dos colas dobles monótonas
│   │   ├── modelo.py       modelo de goles de Poisson con corrección de Dixon y Coles
│   │   └── procesador.py   base de datos -> value_signals y model_fits
│   ├── programador.py      cola de consultas con montículo (heapq)
│   ├── experimentos.py     informe de la secc. 10: cada estructura contra su versión ingenua
│   ├── experimentos_html.py página del informe
│   ├── recolector.py       fuente -> base de datos (collector_runs, raw_payloads, odds_history)
│   ├── claves.py           crear, listar y desactivar claves X-API-Key
│   ├── analisis.py         mejor cuota, margen de cada casa, probabilidades, historial
│   ├── normalizacion.py    alias de equipos: tabla hash + árbol BK (Levenshtein)
│   ├── demo.py             demo completa (consola)
│   ├── demo_html.py        página de la demo
│   └── prueba_liga1.py     primera prueba con la Liga 1
├── tests/                  pruebas sin red: test_api.py, test_servidor.py y test_valor.py
└── datos/
    ├── crudos/             respuesta original de cada consulta (RF-04), no se sube
    ├── api.db              base SQLite de la API, no se sube
    ├── demo.json           informe de la última demo
    ├── demo.html           página para presentar
    ├── experimentos.json   medidas del informe de experimentos
    ├── experimentos.html   informe de experimentos con gráficos
    └── liga1_resultados.json
```

## Instalar (una sola vez)

```powershell
uv venv --python 3.12 .venv
$env:VIRTUAL_ENV = "$PWD\.venv"; uv pip install -e .\OddsHarvester "playwright==1.65.2" pytest pytest-asyncio boto3 fastapi "uvicorn[standard]" httpx scipy
```

`-e` (editable) hace que cualquier cambio en `OddsHarvester/src` se use de inmediato, sin reinstalar.
Playwright queda en 1.65.2 para usar el Chromium que ya está descargado en esta PC.

## API REST (fase 3)

Tres pasos, desde la carpeta Version5:

```powershell
.venv\Scripts\python -m API.recolector --partidos 12 --historial 2
```

```powershell
.venv\Scripts\python -m API.claves crear "Grupo 2"
```

```powershell
.venv\Scripts\python -m API.servidor
```

1. El recolector trae partidos y cuotas y los guarda en `datos/api.db`. Sin internet, `--desde-crudos` carga
   las respuestas ya guardadas en `datos/crudos/`. Volver a correrlo no duplica nada: solo agrega cuotas que cambiaron.
2. `claves crear` muestra una clave una sola vez (en la base solo queda su hash SHA-256).
3. El servidor queda en http://127.0.0.1:8000. En http://127.0.0.1:8000/docs se prueban todas las rutas:
   botón **Authorize**, pegar la clave, y **Try it out** en cada ruta.

| Ruta | Qué devuelve |
|---|---|
| `GET /v1/leagues` | Ligas disponibles |
| `GET /v1/leagues/{id}/matches` | Partidos, filtrables por `date_from`, `date_to`, `status` (NS, FT) y `team_id`; paginados con `limit` y `cursor` |
| `GET /v1/matches/{id}` | Detalle, marcador y mercados disponibles |
| `GET /v1/matches/{id}/odds?market=1x2` | Cuota vigente de cada casa, mejor cuota, probabilidad implícita, margen y arbitraje |
| `GET /v1/matches/{id}/odds/history` | Historial de un mercado, filtrable por casa y por hora |
| `GET /v1/teams?q=` | Búsqueda de equipos: alias exacto, prefijo y aproximada con árbol BK |
| `GET /v1/sources` | Fuentes, si son de prototipo y su última ejecución |
| `GET /v1/me/usage` | Consumo y límite de tu clave |
| `GET /salud` | Estado del servicio (sin clave) |

Reglas del capítulo 8 que ya cumple: cabecera `X-API-Key`; 120 peticiones por minuto con cubeta de fichas y
cabeceras `RateLimit-*` (429 con `Retry-After` al pasarse); horas en UTC; cuotas decimales; origen en cada
respuesta (`provenance`); errores con `codigo`, `mensaje` y `detalle`.

Base de datos: SQLite por ahora, porque esta PC no tiene Docker ni PostgreSQL. Las tablas son las del capítulo 7
(`API/db/esquema.sql`), así que pasar a PostgreSQL solo cambia la conexión. Todavía no incluye Redis, Celery,
WebSocket, usuarios ni apuestas (fase 5).

## Motor de valor (fase 4)

Dos pasos más, después de los de la API:

```powershell
.venv\Scripts\python -m API.recolector --temporada
```

```powershell
.venv\Scripts\python -m API.valor.procesador
```

1. `--temporada` trae los resultados de toda la temporada (310 partidos de 2026, sin cuotas) en unos 25 minutos.
   Empieza por un equipo y recorre a sus rivales en anchura (BFS), así que no necesita la lista de equipos.
2. El procesador vuelve a recorrer el historial de cada mercado en orden de hora, como si llegara en vivo, y guarda
   las señales en `value_signals`:
   - **Arbitraje:** la suma S de 1/mejor cuota baja de 1. Guarda desde cuándo, hasta cuándo, la ganancia
     segura (1/S − 1) y cuánto apostar a cada resultado.
   - **Alerta de movimiento:** en una ventana de 10 minutos, (máx − mín)/mín supera el 8 % (`--minutos`, `--umbral`).
   - **Valor esperado (+EV):** el modelo de Dixon y Coles da una probabilidad p y la mejor cuota c cumple
     p·c − 1 ≥ 5 % (`--ev`). Para cada partido el modelo se ajusta solo con los partidos jugados antes,
     así un partido ya jugado se evalúa como si no se supiera el resultado, y la señal dice si acertó.

| Ruta | Qué devuelve |
|---|---|
| `GET /v1/signals?type=arbitrage\|ev\|alert` | Señales, filtrables por `match_id`, paginadas con `limit` y `cursor` |
| `GET /v1/matches/{id}/prediction?market=1x2` | Probabilidad del modelo frente a la del mercado (proporcional y Shin), goles esperados, marcador más probable, valor esperado y Kelly |
| `GET /v1/leagues/{id}/ratings` | Ataque, defensa y fuerza de cada equipo, y la ventaja de local |

El modelo es sencillo: una sola ventaja de local para toda la liga y sin otros datos que los goles.
Sus señales +EV dicen dónde el modelo y el mercado no coinciden, no que la apuesta vaya a ganar.
HPI y xG no se incluyen porque OddsHarvester no entrega estadísticas por partido.

### Informe de experimentos

```powershell
.venv\Scripts\python -m API.experimentos
```

Mide cada estructura contra su versión ingenua con n = 10², 10³, 10⁴ y 10⁵ (unos 2 minutos; `--rapido` solo
llega a 10³) y escribe `datos/experimentos.html`, con un gráfico log-log y una tabla por experimento: alias exacto,
alias aproximado (árbol BK), historial con y sin índice, mejor cuota, arbitraje, ventana de alertas, montículo
de consultas y límite de peticiones.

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

Pruebas de API/ y del servidor (sin red):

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
