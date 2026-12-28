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
│   ├── ligas.py            catálogo de ligas: cuáles hay y de qué fuente sale cada una
│   ├── fuentes/
│   │   ├── base.py                  interfaz Fuente + Partido, Cuota, Movimiento, Origen
│   │   ├── oddsharvester_fuente.py  adaptador: llama a OddsHarvester desde Python
│   │   ├── football_data_fuente.py  adaptador: archivos CSV de football-data.co.uk
│   │   └── __init__.py              fábrica crear_fuente("oddsharvester")
│   ├── db/                 base de datos: esquema.sql (tablas del cap. 7) y repositorio.py (todo el SQL)
│   ├── servidor/           API REST v1 con FastAPI: app.py, esquemas.py, seguridad.py (cubeta de fichas)
│   ├── valor/              motor de valor (fase 4)
│   │   ├── cuotas.py       mejor cuota incremental, arbitraje, Shin, valor esperado, Kelly
│   │   ├── alertas.py      ventana con dos colas dobles monótonas
│   │   ├── modelo.py       modelo de goles de Poisson con corrección de Dixon y Coles
│   │   └── procesador.py   base de datos -> value_signals y model_fits
│   ├── tiempo_real/        tiempo real (fase 5)
│   │   ├── estados.py      ciclo de vida del partido: tabla de transiciones
│   │   ├── flujo.py        flujo de eventos con ids como Redis Streams (XADD / XRANGE)
│   │   ├── centro.py       estado de cada partido, eventos y efecto en los mercados
│   │   ├── puerta.py       WebSocket: suscripciones, foto inicial y reconexión
│   │   ├── reproduccion.py vuelve a emitir un partido jugado como si fuera en vivo
│   │   └── latencia.py     medición de extremo a extremo (RNF-01)
│   ├── plataforma/cuentas.py usuarios, saldo, apuestas simuladas, liquidación y correcciones
│   ├── web/app.html        página /app de la plataforma
│   ├── web/favicon.svg     ícono de la pestaña (/favicon.ico)
│   ├── usuarios.py         listar usuarios y nombrar administradores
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
├── tests/                  pruebas sin red: test_api.py, test_servidor.py, test_valor.py, test_tiempo_real.py y test_ligas.py
└── datos/
    ├── crudos/             respuesta original de cada consulta (RF-04), no se sube
    ├── csv/                archivos de football-data.co.uk, no se suben
    ├── api.db              base SQLite de la API, no se sube
    ├── demo.json           informe de la última demo
    ├── demo.html           página para presentar
    ├── experimentos.json   medidas del informe de experimentos
    ├── experimentos.html   informe de experimentos con gráficos
    ├── latencia.json       última medición de latencia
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
(`API/db/esquema.sql`), así que pasar a PostgreSQL solo cambia la conexión. Tampoco hay Redis ni Celery:
el flujo de eventos de la fase 5 vive en memoria e imita a Redis Streams.

## Más ligas

| Liga | País | Fuente | Cuotas |
|---|---|---|---|
| Liga 1 | Perú | OddsPortal (con OddsHarvester) | 1X2, más/menos 2.5 y ambos marcan, con historial |
| Premier League, LaLiga, Serie A, Bundesliga, Ligue 1 | Inglaterra, España, Italia, Alemania, Francia | football-data.co.uk | 1X2 y más/menos 2.5: previa y cierre |
| Brasileirão, Liga Profesional, Liga MX | Brasil, Argentina, México | football-data.co.uk | 1X2: solo cierre |

```powershell
.venv\Scripts\python -m API.recolector --todas
```

```powershell
.venv\Scripts\python -m API.valor.procesador
```

- Baja un archivo CSV por liga y lo deja en `datos/csv/`. No abre un navegador ni partido por partido.
- `--liga spain-laliga` carga solo una (se puede repetir); `--con-anterior` agrega la temporada pasada;
  `--sin-descargar` usa los CSV que ya están en `datos/csv/`, por ejemplo los bajados a mano.
- Volver a correrlo no duplica nada: agrega los partidos nuevos y las cuotas que cambiaron.
- En `/app` aparece una lista para elegir la liga. Solo salen las que ya tienen partidos, y de cada una se listan los
  de la temporada actual; la pasada queda en la base para el modelo. En la API se filtra con `season`.
- Para agregar otra liga de esa fuente basta una línea en `API/ligas.py`.

football-data.co.uk ofrece sus archivos gratis para uso privado y no comercial
([condiciones](https://www.football-data.co.uk/data.php)). El archivo no dice a qué hora se tomó cada cuota:
la previa se guarda con la hora aproximada que explica el sitio (viernes o martes, 16:00 de Londres) y la de cierre,
un minuto antes del partido. Por eso en estas ligas no hay alertas de movimiento. Si las cuotas de una casa
dan un margen imposible (1/cuota debe sumar entre 1.00 y 1.20), están mal escritas y se descartan (`lecturas_dudosas`). No se cargan el máximo ni el
promedio del mercado (no son casas) ni Betfair Exchange (cobra comisión aparte y daría arbitrajes falsos).

**Equipos con el mismo nombre.** Con varios países hay homónimos, como Arsenal de Inglaterra y de Argentina. El
segundo que llega se guarda con el país en su alias, así que buscar un equipo sigue siendo una consulta a la tabla
hash, y dos como mucho si hay homónimos. Cada liga ajusta su propio modelo de goles,
y solo da señales +EV si vio al menos 10 partidos de cada equipo (un recién ascendido empieza sin ellas).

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
de consultas, límite de peticiones, transición de estado (tabla contra condicionales) y reconexión (leer desde el
último id contra reenviar todo). Los datos de prueba salen de los equipos y las cuotas de todas las ligas de la base;
el informe anota cuántos son.

## Tiempo real y apuestas simuladas (fase 5)

Con el servidor levantado (`.venv\Scripts\python -m API.servidor`), abre **http://127.0.0.1:8000/app**.

1. Regístrate (hay que declarar ser mayor de 18 años). Cada cuenta empieza con 1000 créditos ficticios: no se
   deposita ni se retira dinero.
2. Elige un partido jugado y pulsa **Reproducir**. Sus cuotas reales se vuelven a emitir por WebSocket en
   1 a 4 minutos de previa y luego se juega el partido a la velocidad elegida (60× = 1,5 minutos).
   La lista no muestra el resultado final, y la API tampoco lo entrega a una sesión de la plataforma (con una clave
   `X-API-Key` sí), para que nadie apueste sabiendo cómo terminó.
3. Durante la previa puedes apostar. Al empezar el partido los mercados se suspenden, porque no hay cuotas en vivo.
4. Al final el partido pasa a FT y luego a SETTLED, y las apuestas se liquidan solas.

Cada usuario nuevo ve al registrarse un **recorrido guiado** de 9 pasos que resalta cada parte de la página
(partidos, reproducciones, marcador, cuotas, boleto, señales, saldo y apuestas). Puede reproducir un partido
durante el recorrido para verlo en vivo, y repetirlo cuando quiera con el botón «Recorrido».

El botón **Cómo funciona** (también sin iniciar sesión) explica 10 funciones de Kancha: para qué sirve cada una, el
algoritmo que usa, la versión simple que haría lo mismo y los tiempos de ambas. Los tiempos se leen de
`datos/experimentos.json`, así que se actualizan solos al repetir los experimentos.

Las cuotas y el marcador final son reales. Los minutos de los goles y las horas de los estados son simulados, y
la página lo dice. Con la opción del VAR se agrega un gol que después se anula, para mostrar GOAL_CANCELLED.
Cada reproducción es una copia del partido en la liga «Reproducciones (demo)», así no se mezcla con los datos
reales ni con el modelo.

**Ciclo de vida del partido.** NS → LIVE_1H → HT → LIVE_2H → FT → SETTLED, más ET, PEN, VAR, GOAL_CANCELLED,
SUSPENDED, POSTPONED y CANCELLED. Las transiciones permitidas están en una tabla (diccionario de conjuntos), así
que validar una es O(1); una transición no permitida responde 409 con la lista de las que sí se pueden. Desde VAR
y SUSPENDED se vuelve al estado de juego anterior. Cada estado decide si los mercados están abiertos, suspendidos
o cerrados.

**WebSocket** en `/v1/ws?token=...` (sesión) o `?api_key=...`:

```jsonc
{"subscribe": [312]}                      // responde una foto (snapshot) del partido
{"subscribe": [312], "last_id": "1765..."} // reconexión: manda "resume" y solo los eventos que faltaban
{"unsubscribe": [312]}
{"ping": 1}
```

Los mensajes son `odds`, `status`, `event`, `market`, `signal` (arbitraje, alertas y +EV calculados en vivo) y
`bet` (las apuestas del usuario). Cada uno trae `id`, `received_at` y `sent_at`. Un cliente puede seguir hasta
10 partidos.

| Ruta | Qué hace |
|---|---|
| `POST /v1/auth/register`, `/login`, `/logout` | Cuentas y sesiones (contraseña con scrypt, token guardado como hash). Tras 5 contraseñas fallidas de un correo responde 429 y permite un intento por minuto |
| `GET /v1/wallet` | Saldo, movimientos y límites |
| `POST /v1/bets`, `GET /v1/bets` | Apostar (entre 1 y 200 créditos, 500 por día) y ver mis apuestas |
| `GET /v1/matches/{id}/events` | Goles, VAR y cambios de estado del partido |
| `POST /v1/replays`, `GET /v1/replays` | Iniciar y listar reproducciones |
| `POST /v1/admin/matches/{id}/status`, `/goals`, `/settle`, `/correct` | Administración (solo rol admin) |
| `GET /v1/admin/settlements` | Registro de liquidaciones |

Al apostar se envía la cuota que se vio. Si la mejor cuota actual bajó, responde 409 `cuota_cambio` con la nueva;
si es igual o mejor, la apuesta se acepta y se fija la cuota actual. El saldo nunca se guarda: es la suma de
`wallet_moves`. `settlement_log` solo crece: una corrección agrega filas nuevas que apuntan a las que corrigen,
y los movimientos de saldo que la compensan.

Para nombrar un administrador (puede cambiar estados, validar y corregir resultados):

```powershell
.venv\Scripts\python -m API.usuarios admin correo@ejemplo.com
```

**Latencia (RNF-01: p95 ≤ 2 s).** Con el servidor levantado:

```powershell
.venv\Scripts\python -m API.tiempo_real.latencia --partido 1
```

Reproduce un partido, lo sigue por WebSocket, corta la conexión a propósito y se reconecta con `last_id`.
Escribe `datos/latencia.json`. En esta PC: p50 de 15 ms y p95 de 279 ms en 249 mensajes, sin mensajes
perdidos ni repetidos al reconectar.

## Compartir Kancha por internet (túnel temporal)

Para que otras personas entren a la plataforma desde cualquier red, sin servidor ni dominio, se usa un túnel
gratuito de Cloudflare. No hace falta crear cuenta ni cambiar el código: el servidor sigue escuchando solo en
`127.0.0.1` y la página `/app` ya usa `https` y `wss` cuando se abre por el túnel.

Instalar una sola vez (luego cerrar y volver a abrir PowerShell):

```powershell
winget install --id Cloudflare.cloudflared
```

Cada vez que se quiera mostrar, con dos ventanas de PowerShell en la carpeta Version5:

```powershell
.venv\Scripts\python -m API.servidor
```

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

La segunda ventana muestra un enlace como `https://palabras-al-azar.trycloudflare.com`. Los demás entran a ese
enlace con `/app` al final.

- El enlace cambia cada vez que se reinicia el túnel, así que hay que volver a compartirlo.
- Solo funciona mientras la laptop, el servidor y el túnel estén prendidos.
- Mientras el túnel esté abierto, cualquiera con el enlace puede registrarse. Se cierra con Ctrl+C.
- La plataforma es una simulación con créditos ficticios y solo para mayores de 18 años; la página lo avisa.

**Alternativa: localhost.run.** Si el túnel de Cloudflare falla (ver abajo), funciona con el SSH que ya trae
Windows, sin instalar nada:

```powershell
ssh -o ServerAliveInterval=30 -R 80:127.0.0.1:8000 nokey@localhost.run
```

Muestra un enlace `https://….lhr.life`; igual que antes, se entra con `/app` al final. La opción
`ServerAliveInterval=30` hace falta: sin ella la conexión se corta con «tunnel activity timeout». El plan
gratuito es lento y el enlace también cambia en cada conexión.

### Solución de problemas (probado el 15-12-2026)

| Qué pasó | Causa | Qué hacer |
|---|---|---|
| `cloudflared : El término 'cloudflared' no se reconoce…` | La terminal se abrió antes de instalarlo y no ve el nuevo PATH. En la terminal de VS Code no basta con abrir otra pestaña. | Cerrar VS Code por completo y volver a abrirlo, o usar la ruta completa `& "C:\Program Files (x86)\cloudflared\cloudflared.exe" tunnel --url http://127.0.0.1:8000`. |
| El enlace `trycloudflare.com` da `DNS_PROBE_FINISHED_NXDOMAIN`, también en el celular con datos | El nombre del túnel rápido no llegó a publicarse o tardó en propagarse; no es un problema de la red de quien entra. | Esperar un minuto y recargar; si sigue, reiniciar el túnel para obtener otro enlace. |
| Al reiniciar, Cloudflare responde `429 Too Many Requests` | Los túneles rápidos sin cuenta tienen un límite de creaciones seguidas. | Esperar unos minutos antes de reintentar, o usar localhost.run. |
| localhost.run se cierra con `tunnel activity timeout` | La conexión SSH queda inactiva y el servicio la corta. | Agregar `-o ServerAliveInterval=30`, como en el comando de arriba. |
| El registro del servidor muestra `GET /favicon.ico 404` | El navegador pide el ícono de la pestaña. | Ya corregido: el servidor sirve `API/web/favicon.svg`. |
| Los compañeros no entran con `http://127.0.0.1:8000` | `127.0.0.1` siempre es la propia computadora de quien lo abre. | Compartir el enlace del túnel, nunca `127.0.0.1`. |

Más adelante se piensa pasar a un servidor 24/7 con dominio propio (candidato `kanchaperu.com`).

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
