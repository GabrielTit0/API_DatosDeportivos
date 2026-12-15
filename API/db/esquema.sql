-- Modelo de datos (documento del proyecto, capítulo 7), versión SQLite.
-- Las horas se guardan como texto ISO 8601 en UTC ("2026-12-13T22:00:00+00:00").
-- «+ origen» = fuente, obtenido_utc, collector_run_id y version (RNF-03).

CREATE TABLE IF NOT EXISTS leagues (
    id               TEXT PRIMARY KEY,          -- "peru-liga-1"
    nombre           TEXT NOT NULL,
    pais             TEXT NOT NULL,
    nivel            INTEGER NOT NULL DEFAULT 1,
    temporada_actual TEXT
);

CREATE TABLE IF NOT EXISTS teams (
    id             INTEGER PRIMARY KEY,
    nombre_oficial TEXT NOT NULL,
    pais           TEXT
);

-- Tabla de alias: nombre normalizado de cada fuente -> equipo (EdA 5.2 y 11.1).
CREATE TABLE IF NOT EXISTS id_mappings (
    alias_normalizado TEXT NOT NULL,
    fuente            TEXT NOT NULL,
    team_id           INTEGER NOT NULL REFERENCES teams(id),
    estado            TEXT NOT NULL DEFAULT 'aceptado' CHECK (estado IN ('aceptado', 'pendiente')),
    revisado_por      TEXT,
    PRIMARY KEY (alias_normalizado, fuente)
);

CREATE TABLE IF NOT EXISTS collector_runs (
    id      INTEGER PRIMARY KEY,
    fuente  TEXT NOT NULL,
    version TEXT NOT NULL,
    inicio  TEXT NOT NULL,
    fin     TEXT,
    estado  TEXT NOT NULL DEFAULT 'en_curso' CHECK (estado IN ('en_curso', 'ok', 'error')),
    filas   INTEGER NOT NULL DEFAULT 0,
    errores TEXT
);

CREATE TABLE IF NOT EXISTS raw_payloads (
    id               INTEGER PRIMARY KEY,
    fuente           TEXT NOT NULL,
    collector_run_id INTEGER NOT NULL REFERENCES collector_runs(id),
    obtenido_utc     TEXT NOT NULL,
    url              TEXT,
    contenido        TEXT NOT NULL              -- JSON (JSONB en PostgreSQL)
);

CREATE TABLE IF NOT EXISTS matches (
    id               INTEGER PRIMARY KEY,
    fuente_evento    TEXT NOT NULL UNIQUE,      -- id del evento en la fuente (fragmento de la URL)
    league_id        TEXT NOT NULL REFERENCES leagues(id),
    temporada        TEXT,
    local_id         INTEGER NOT NULL REFERENCES teams(id),
    visita_id        INTEGER NOT NULL REFERENCES teams(id),
    inicio_utc       TEXT,
    estado           TEXT NOT NULL,             -- NS (sin empezar) o FT (terminado)
    goles_local      INTEGER,
    goles_visita     INTEGER,
    url              TEXT NOT NULL,
    fuente           TEXT NOT NULL,
    obtenido_utc     TEXT NOT NULL,
    collector_run_id INTEGER NOT NULL REFERENCES collector_runs(id),
    version          TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_matches_liga_inicio ON matches (league_id, inicio_utc);

CREATE TABLE IF NOT EXISTS bookmakers (
    id     INTEGER PRIMARY KEY,
    nombre TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS markets (
    id       INTEGER PRIMARY KEY,
    match_id INTEGER NOT NULL REFERENCES matches(id),
    clave    TEXT NOT NULL,                     -- "1x2", "over_under_2_5", "btts"
    tipo     TEXT NOT NULL,                     -- nombre de la fuente: "1X2", "Over/Under +2.5"
    periodo  TEXT NOT NULL,
    estado   TEXT NOT NULL DEFAULT 'abierto' CHECK (estado IN ('abierto', 'suspendido', 'cerrado')),
    UNIQUE (match_id, clave, periodo)
);

-- Solo crece: no se actualiza ni se borra. Una fila por cada valor distinto observado.
CREATE TABLE IF NOT EXISTS odds_history (
    id               INTEGER PRIMARY KEY,
    market_id        INTEGER NOT NULL REFERENCES markets(id),
    bookmaker_id     INTEGER NOT NULL REFERENCES bookmakers(id),
    resultado        TEXT NOT NULL,
    cuota_decimal    REAL NOT NULL CHECK (cuota_decimal > 1),
    bloqueada        INTEGER NOT NULL DEFAULT 0,
    observada_utc    TEXT NOT NULL,
    fuente           TEXT NOT NULL,
    obtenido_utc     TEXT NOT NULL,
    collector_run_id INTEGER NOT NULL REFERENCES collector_runs(id),
    version          TEXT NOT NULL,
    UNIQUE (market_id, bookmaker_id, resultado, observada_utc)
);
-- Índice B por (market_id, observada_utc), como pide el documento.
CREATE INDEX IF NOT EXISTS ix_odds_mercado_hora ON odds_history (market_id, observada_utc);

CREATE TABLE IF NOT EXISTS api_keys (
    id          INTEGER PRIMARY KEY,
    nombre      TEXT NOT NULL,
    hash_clave  TEXT NOT NULL UNIQUE,           -- SHA-256: la clave se muestra una sola vez
    plan        TEXT NOT NULL DEFAULT 'academico',
    activa      INTEGER NOT NULL DEFAULT 1,
    creada_utc  TEXT NOT NULL,
    peticiones  INTEGER NOT NULL DEFAULT 0,
    ultimo_uso  TEXT
);

-- Fase 4: motor de valor. Son datos derivados: se recalculan desde odds_history y matches
-- cada vez que corre API.valor.procesador, así que cada cálculo reemplaza al anterior.
CREATE TABLE IF NOT EXISTS model_fits (
    id           INTEGER PRIMARY KEY,
    league_id    TEXT NOT NULL REFERENCES leagues(id),
    modelo       TEXT NOT NULL,                 -- "dixon-coles"
    hasta_utc    TEXT NOT NULL,                 -- solo usa partidos anteriores a esta hora
    partidos     INTEGER NOT NULL,
    parametros   TEXT NOT NULL,                 -- JSON: mu, ventaja_local, rho, ataque, defensa
    calculado_utc TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS value_signals (
    id            INTEGER PRIMARY KEY,
    tipo          TEXT NOT NULL CHECK (tipo IN ('arbitrage', 'ev', 'alert')),
    match_id      INTEGER NOT NULL REFERENCES matches(id),
    market_id     INTEGER NOT NULL REFERENCES markets(id),
    bookmaker_id  INTEGER REFERENCES bookmakers(id),   -- NULL en arbitraje (mezcla casas)
    resultado     TEXT,                                -- NULL en arbitraje (todos los resultados)
    detectada_utc TEXT NOT NULL,
    hasta_utc     TEXT,                                -- fin de la alerta o del arbitraje
    valor         REAL NOT NULL,                       -- ganancia, EV o variación, según el tipo
    detalle       TEXT NOT NULL,                       -- JSON con los números que la explican
    model_fit_id  INTEGER REFERENCES model_fits(id),
    calculado_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_senales_tipo_hora ON value_signals (tipo, detectada_utc);
CREATE INDEX IF NOT EXISTS ix_senales_partido ON value_signals (match_id);
