"""Base de datos de la API (SQLite por ahora; mismas tablas que el capítulo 7 del documento)."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from API.ligas import LIGAS as CATALOGO

RUTA_POR_DEFECTO = Path(os.environ.get("API_DB", "datos/api.db"))
_ESQUEMA = Path(__file__).with_name("esquema.sql")

LIGAS = [
    # id, nombre, país, nivel: salen del catálogo (API/ligas.py)
    *((liga.id, liga.nombre, liga.pais, liga.nivel) for liga in CATALOGO.values()),
    # Copias de partidos jugados que se vuelven a emitir como si fueran en vivo (modo de reproducción).
    # Van en una liga aparte para no mezclarse con los datos reales ni con el modelo.
    ("demo-replay", "Reproducciones (demo)", "Perú", 1),
]


def conectar(ruta: str | Path | None = None) -> sqlite3.Connection:
    """Abre la base (la crea si no existe) con filas accesibles por nombre de columna."""
    ruta = Path(ruta or RUTA_POR_DEFECTO)
    if str(ruta) != ":memory:":
        ruta.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(ruta, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(_ESQUEMA.read_text(encoding="utf-8"))
    con.executemany(
        "INSERT OR IGNORE INTO leagues (id, nombre, pais, nivel, temporada_actual) VALUES (?, ?, ?, ?, 'current')", LIGAS
    )
    con.commit()
    return con
