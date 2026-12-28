"""Lectura y escritura en la base de datos. Todo el SQL del proyecto vive aquí."""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
import sqlite3
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urldefrag

from API.fuentes import Partido
from API.ligas import NOMBRES_OFICIALES
from API.normalizacion import TablaAlias, normalizar


def iso(fecha: datetime | None) -> str | None:
    """Hora en UTC como texto ISO 8601 sin microsegundos: se compara bien como texto."""
    return fecha.astimezone(UTC).isoformat(timespec="seconds") if fecha else None


def ahora() -> str:
    return iso(datetime.now(UTC))


def hash_clave(clave: str) -> str:
    return hashlib.sha256(clave.encode()).hexdigest()


def cursor_codificar(inicio: str | None, match_id: int) -> str:
    return base64.urlsafe_b64encode(json.dumps([inicio or "", match_id]).encode()).decode()


def cursor_decodificar(cursor: str) -> tuple[str, int]:
    inicio, match_id = json.loads(base64.urlsafe_b64decode(cursor.encode()))
    return str(inicio), int(match_id)


class Repositorio:
    def __init__(self, con: sqlite3.Connection):
        self.con = con
        self._casas: dict[str, int] = {}  # nombre -> id, para no consultar la base por cada cuota

    # ================================================================ escritura
    def iniciar_ejecucion(self, fuente: str, version: str) -> int:
        cur = self.con.execute(
            "INSERT INTO collector_runs (fuente, version, inicio) VALUES (?, ?, ?)", (fuente, version, ahora())
        )
        self.con.commit()
        return cur.lastrowid

    def terminar_ejecucion(self, run_id: int, estado: str, filas: int, errores: str | None = None) -> None:
        self.con.execute(
            "UPDATE collector_runs SET fin = ?, estado = ?, filas = ?, errores = ? WHERE id = ?",
            (ahora(), estado, filas, errores, run_id),
        )
        self.con.commit()

    def guardar_crudo(self, run_id: int, crudo: dict[str, Any]) -> None:
        enlaces = crudo.get("parametros", {}).get("match_links") or []
        self.con.execute(
            "INSERT INTO raw_payloads (fuente, collector_run_id, obtenido_utc, url, contenido) VALUES (?, ?, ?, ?, ?)",
            (
                crudo["fuente"],
                run_id,
                crudo["obtenido_utc"],
                enlaces[0] if len(enlaces) == 1 else crudo.get("url"),
                json.dumps(crudo, ensure_ascii=False, default=str),
            ),
        )

    def equipo_id(self, nombre: str, fuente: str, pais: str | None = None) -> int:
        """Busca el equipo por su alias normalizado; si no existe, lo crea con ese alias aceptado.

        Con varias ligas, dos clubes de países distintos pueden llamarse igual (Arsenal de Inglaterra y de
        Argentina). El segundo se guarda con el país en el alias («arsenal argentina»), para no mezclarlos.
        """
        alias = normalizar(nombre)
        alias_pais = f"{alias} {normalizar(pais)}" if pais else alias
        homonimo = False
        for clave in dict.fromkeys((alias, alias_pais)):  # dos búsquedas por clave primaria como mucho
            fila = self.con.execute(
                """SELECT a.team_id, t.pais FROM id_mappings a JOIN teams t ON t.id = a.team_id
                   WHERE a.alias_normalizado = ? AND a.fuente = ?""", (clave, fuente)
            ).fetchone()
            if fila and (pais is None or fila["pais"] is None or fila["pais"] == pais):
                return fila["team_id"]
            homonimo = homonimo or fila is not None
        oficial = NOMBRES_OFICIALES.get((pais, nombre), nombre)
        team_id = self.con.execute(
            "INSERT INTO teams (nombre_oficial, pais) VALUES (?, ?)",
            (f"{oficial} ({pais})" if homonimo else oficial, pais)).lastrowid
        self.con.execute(
            "INSERT INTO id_mappings (alias_normalizado, fuente, team_id, estado, revisado_por)"
            " VALUES (?, ?, ?, 'aceptado', 'recolector')",
            (alias_pais if homonimo else alias, fuente, team_id),
        )
        if oficial != nombre:  # también se encuentra por su nombre completo
            self.con.execute(
                "INSERT OR IGNORE INTO id_mappings (alias_normalizado, fuente, team_id, estado, revisado_por)"
                " VALUES (?, ?, ?, 'aceptado', 'catalogo')", (normalizar(oficial), fuente, team_id))
        return team_id

    def agregar_alias(self, alias: str, fuente: str, team_id: int, estado: str = "aceptado", revisor: str = "admin"):
        self.con.execute(
            "INSERT OR REPLACE INTO id_mappings (alias_normalizado, fuente, team_id, estado, revisado_por)"
            " VALUES (?, ?, ?, ?, ?)",
            (normalizar(alias), fuente, team_id, estado, revisor),
        )
        self.con.commit()

    def _casa_id(self, nombre: str) -> int:
        if nombre not in self._casas:
            self.con.execute("INSERT OR IGNORE INTO bookmakers (nombre) VALUES (?)", (nombre,))
            fila = self.con.execute("SELECT id FROM bookmakers WHERE nombre = ?", (nombre,)).fetchone()
            self._casas[nombre] = fila["id"]
        return self._casas[nombre]

    def _mercado_id(self, match_id: int, clave: str, tipo: str, periodo: str, estado: str) -> int:
        self.con.execute(
            "INSERT INTO markets (match_id, clave, tipo, periodo, estado) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT (match_id, clave, periodo) DO UPDATE SET estado = excluded.estado",
            (match_id, clave, tipo, periodo, estado),
        )
        return self.con.execute(
            "SELECT id FROM markets WHERE match_id = ? AND clave = ? AND periodo = ?", (match_id, clave, periodo)
        ).fetchone()["id"]

    def guardar_partido(self, p: Partido, run_id: int, pais: str | None = None) -> tuple[int, int]:
        """Guarda (o actualiza) un partido y agrega sus cuotas nuevas. Devuelve (match_id, filas de cuota nuevas)."""
        o = p.origen
        origen = (o.fuente, iso(o.obtenido_utc), run_id, o.version)
        evento = urldefrag(p.url).fragment or p.url
        local, visita = self.equipo_id(p.local, o.fuente, pais), self.equipo_id(p.visitante, o.fuente, pais)
        estado = "FT" if p.jugado else "NS"
        self.con.execute(
            """INSERT INTO matches (fuente_evento, league_id, temporada, local_id, visita_id, inicio_utc, estado,
                                    goles_local, goles_visita, url, fuente, obtenido_utc, collector_run_id, version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT (fuente_evento) DO UPDATE SET
                   inicio_utc = COALESCE(excluded.inicio_utc, inicio_utc), estado = excluded.estado,
                   goles_local = excluded.goles_local, goles_visita = excluded.goles_visita,
                   temporada = COALESCE(excluded.temporada, temporada), obtenido_utc = excluded.obtenido_utc,
                   collector_run_id = excluded.collector_run_id, version = excluded.version""",
            (evento, p.liga, p.temporada, local, visita, iso(p.inicio_utc), estado,
             p.goles_local, p.goles_visitante, p.url, *origen),
        )
        match_id = self.con.execute("SELECT id FROM matches WHERE fuente_evento = ?", (evento,)).fetchone()["id"]

        # submercado -> (clave, periodo): el historial solo trae el nombre del submercado.
        mercados = {c.submercado: (c.mercado, c.periodo) for c in p.cuotas}
        estado_mercado = "cerrado" if p.jugado else "abierto"
        puntos = [(m.submercado, m.casa, m.resultado, iso(m.hora_utc), m.decimal, False) for m in p.historial]
        puntos += [(c.submercado, c.casa, c.resultado, origen[1], c.decimal, c.bloqueada) for c in p.cuotas]
        nuevas = 0
        for sub, casa, resultado, hora, cuota, bloqueada in sorted(puntos, key=lambda x: x[3]):
            if sub not in mercados:
                continue
            clave, periodo = mercados[sub]
            market_id = self._mercado_id(match_id, clave, sub, periodo, estado_mercado)
            casa_id = self._casa_id(casa)
            nuevas += self._agregar_cuota(market_id, casa_id, resultado, cuota, bloqueada, hora, origen)
        self.con.commit()
        return match_id, nuevas

    def _agregar_cuota(self, market_id, casa_id, resultado, cuota, bloqueada, hora, origen) -> int:
        """Agrega la fila solo si la cuota cambió respecto a la anterior en el tiempo (secc. 6.3, paso 4)."""
        previa = self.con.execute(
            """SELECT cuota_decimal, bloqueada FROM odds_history
               WHERE market_id = ? AND bookmaker_id = ? AND resultado = ? AND observada_utc <= ?
               ORDER BY observada_utc DESC LIMIT 1""",
            (market_id, casa_id, resultado, hora),
        ).fetchone()
        if previa and previa["cuota_decimal"] == cuota and bool(previa["bloqueada"]) == bloqueada:
            return 0
        cur = self.con.execute(
            """INSERT OR IGNORE INTO odds_history (market_id, bookmaker_id, resultado, cuota_decimal, bloqueada,
                   observada_utc, fuente, obtenido_utc, collector_run_id, version)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (market_id, casa_id, resultado, cuota, int(bloqueada), hora, *origen),
        )
        return cur.rowcount

    # ================================================================ claves de API
    def crear_clave(self, nombre: str, plan: str = "academico") -> str:
        """Crea una clave y la devuelve. Solo se guarda su hash: no se puede volver a mostrar."""
        clave = "sk_" + secrets.token_urlsafe(24)
        self.con.execute(
            "INSERT INTO api_keys (nombre, hash_clave, plan, creada_utc) VALUES (?, ?, ?, ?)",
            (nombre, hash_clave(clave), plan, ahora()),
        )
        self.con.commit()
        return clave

    def clave(self, clave: str) -> sqlite3.Row | None:
        return self.con.execute(
            "SELECT * FROM api_keys WHERE hash_clave = ? AND activa = 1", (hash_clave(clave),)
        ).fetchone()

    def registrar_uso(self, key_id: int) -> None:
        self.con.execute("UPDATE api_keys SET peticiones = peticiones + 1, ultimo_uso = ? WHERE id = ?", (ahora(), key_id))
        self.con.commit()

    # ================================================================ lectura
    def ligas(self) -> list[sqlite3.Row]:
        return self.con.execute(
            """SELECT l.*, COUNT(m.id) AS partidos,
                      (SELECT u.temporada FROM matches u WHERE u.league_id = l.id AND u.temporada IS NOT NULL
                       ORDER BY u.inicio_utc DESC LIMIT 1) AS ultima_temporada
               FROM leagues l LEFT JOIN matches m ON m.league_id = l.id
               GROUP BY l.id ORDER BY l.id = 'demo-replay', l.rowid"""  # en el orden del catálogo; reproducciones al final
        ).fetchall()

    def liga(self, league_id: str) -> sqlite3.Row | None:
        return self.con.execute("SELECT * FROM leagues WHERE id = ?", (league_id,)).fetchone()

    _PARTIDO_SQL = """SELECT m.*, tl.nombre_oficial AS local, tv.nombre_oficial AS visita
                      FROM matches m JOIN teams tl ON tl.id = m.local_id JOIN teams tv ON tv.id = m.visita_id"""

    def partidos(
        self,
        league_id: str,
        desde: str | None = None,
        hasta: str | None = None,
        estado: str | None = None,
        equipo_id: int | None = None,
        limite: int = 20,
        cursor: str | None = None,
        con_cuotas: bool = False,
        temporada: str | None = None,
    ) -> tuple[list[sqlite3.Row], str | None]:
        """Partidos del más reciente al más antiguo, con paginación por cursor (clave compuesta inicio, id)."""
        condiciones, valores = ["m.league_id = ?"], [league_id]
        if con_cuotas:
            condiciones.append("EXISTS (SELECT 1 FROM markets k WHERE k.match_id = m.id)")
        if temporada:
            condiciones.append("m.temporada = ?")
            valores.append(temporada)
        if desde:
            condiciones.append("m.inicio_utc >= ?")
            valores.append(desde)
        if hasta:
            condiciones.append("m.inicio_utc < ?")
            valores.append(hasta)
        if estado:
            condiciones.append("m.estado = ?")
            valores.append(estado)
        if equipo_id:
            condiciones.append("(m.local_id = ? OR m.visita_id = ?)")
            valores += [equipo_id, equipo_id]
        if cursor:
            condiciones.append("(COALESCE(m.inicio_utc, ''), m.id) < (?, ?)")
            valores += list(cursor_decodificar(cursor))
        filas = self.con.execute(
            f"{self._PARTIDO_SQL} WHERE {' AND '.join(condiciones)}"
            " ORDER BY COALESCE(m.inicio_utc, '') DESC, m.id DESC LIMIT ?",
            (*valores, limite + 1),
        ).fetchall()
        siguiente = None
        if len(filas) > limite:
            filas = filas[:limite]
            siguiente = cursor_codificar(filas[-1]["inicio_utc"], filas[-1]["id"])
        return filas, siguiente

    def partido(self, match_id: int) -> sqlite3.Row | None:
        return self.con.execute(f"{self._PARTIDO_SQL} WHERE m.id = ?", (match_id,)).fetchone()

    def mercados(self, match_id: int) -> list[sqlite3.Row]:
        return self.con.execute(
            "SELECT * FROM markets WHERE match_id = ? ORDER BY clave, periodo", (match_id,)
        ).fetchall()

    def mercado(self, match_id: int, clave: str) -> sqlite3.Row | None:
        return self.con.execute(
            "SELECT * FROM markets WHERE match_id = ? AND clave = ? ORDER BY periodo LIMIT 1", (match_id, clave)
        ).fetchone()

    def cuotas_vigentes(self, market_id: int) -> list[sqlite3.Row]:
        """La última cuota de cada casa y resultado (la vigente)."""
        return self.con.execute(
            """SELECT * FROM (
                   SELECT o.*, b.nombre AS casa, ROW_NUMBER() OVER (
                       PARTITION BY o.bookmaker_id, o.resultado ORDER BY o.observada_utc DESC, o.id DESC) AS n
                   FROM odds_history o JOIN bookmakers b ON b.id = o.bookmaker_id
                   WHERE o.market_id = ?)
               WHERE n = 1 ORDER BY casa, resultado""",
            (market_id,),
        ).fetchall()

    def historial(
        self, market_id: int, desde: str | None = None, hasta: str | None = None, casa: str | None = None
    ) -> list[sqlite3.Row]:
        condiciones, valores = ["o.market_id = ?"], [market_id]
        if desde:
            condiciones.append("o.observada_utc >= ?")
            valores.append(desde)
        if hasta:
            condiciones.append("o.observada_utc < ?")
            valores.append(hasta)
        if casa:
            condiciones.append("b.nombre = ?")
            valores.append(casa)
        return self.con.execute(
            f"""SELECT o.*, b.nombre AS casa FROM odds_history o JOIN bookmakers b ON b.id = o.bookmaker_id
                WHERE {' AND '.join(condiciones)} ORDER BY o.observada_utc, b.nombre, o.resultado""",
            valores,
        ).fetchall()

    def buscar_equipos(self, q: str, limite: int = 10) -> list[dict[str, Any]]:
        """Alias exacto (índice de la clave primaria), luego prefijo, luego candidatos del árbol BK."""
        clave = normalizar(q)
        encontrados: dict[int, dict[str, Any]] = {}

        def agregar(filas, coincidencia, distancia=0):
            for f in filas:
                if f["id"] not in encontrados:
                    encontrados[f["id"]] = {"id": f["id"], "nombre": f["nombre_oficial"], "pais": f["pais"],
                                            "coincidencia": coincidencia, "distancia": distancia}

        base = """SELECT DISTINCT t.* FROM teams t JOIN id_mappings a ON a.team_id = t.id
                  WHERE a.estado = 'aceptado' AND """
        agregar(self.con.execute(base + "a.alias_normalizado = ?", (clave,)).fetchall(), "exacta")
        agregar(self.con.execute(base + "a.alias_normalizado LIKE ? ORDER BY t.nombre_oficial",
                                 (clave + "%",)).fetchall(), "prefijo")
        if len(encontrados) < limite:
            arbol, por_alias = self._arbol_alias()
            for d, a in arbol.buscar(clave, tolerancia=2):
                for team_id in por_alias[a]:
                    agregar(self.con.execute("SELECT * FROM teams WHERE id = ?", (team_id,)).fetchall(), "aproximada", d)
        return list(encontrados.values())[:limite]

    def _arbol_alias(self):
        """Árbol BK de los alias aceptados. Se reconstruye solo cuando cambia la cantidad de alias."""
        total = self.con.execute("SELECT COUNT(*) FROM id_mappings WHERE estado = 'aceptado'").fetchone()[0]
        if getattr(self, "_arbol_cache", (None, -1))[1] != total:
            tabla = TablaAlias()
            por_alias: dict[str, list[int]] = {}  # un alias puede venir de dos fuentes
            for f in self.con.execute("SELECT alias_normalizado, team_id FROM id_mappings WHERE estado = 'aceptado'"):
                tabla.arbol.insertar(f["alias_normalizado"])
                por_alias.setdefault(f["alias_normalizado"], []).append(f["team_id"])
            self._arbol_cache = ((tabla.arbol, por_alias), total)
        return self._arbol_cache[0]

    def ultima_ejecucion(self, fuente: str) -> sqlite3.Row | None:
        return self.con.execute(
            "SELECT * FROM collector_runs WHERE fuente = ? ORDER BY id DESC LIMIT 1", (fuente,)
        ).fetchone()

    # ---------------------------------------------------------- fase 4: motor de valor
    def senales(
        self, tipo: str | None = None, match_id: int | None = None, limite: int = 20, cursor: str | None = None
    ) -> tuple[list[sqlite3.Row], str | None]:
        """Señales de valor, de la más reciente a la más antigua, con el mismo cursor que los partidos."""
        condiciones, valores = ["1 = 1"], []
        if tipo:
            condiciones.append("s.tipo = ?")
            valores.append(tipo)
        if match_id:
            condiciones.append("s.match_id = ?")
            valores.append(match_id)
        if cursor:
            condiciones.append("(s.detectada_utc, s.id) < (?, ?)")
            valores += list(cursor_decodificar(cursor))
        filas = self.con.execute(
            f"""SELECT s.*, k.clave AS mercado, b.nombre AS casa, tl.nombre_oficial AS local, tv.nombre_oficial AS visita,
                       m.inicio_utc
                FROM value_signals s JOIN markets k ON k.id = s.market_id JOIN matches m ON m.id = s.match_id
                JOIN teams tl ON tl.id = m.local_id JOIN teams tv ON tv.id = m.visita_id
                LEFT JOIN bookmakers b ON b.id = s.bookmaker_id
                WHERE {' AND '.join(condiciones)} ORDER BY s.detectada_utc DESC, s.id DESC LIMIT ?""",
            (*valores, limite + 1),
        ).fetchall()
        siguiente = None
        if len(filas) > limite:
            filas = filas[:limite]
            siguiente = cursor_codificar(filas[-1]["detectada_utc"], filas[-1]["id"])
        return filas, siguiente

    def modelo(self, league_id: str, hasta: str | None = None) -> sqlite3.Row | None:
        """El modelo ajustado más reciente que solo usa partidos anteriores a `hasta` (o el último de todos)."""
        if hasta:
            return self.con.execute(
                """SELECT * FROM model_fits WHERE league_id = ? AND substr(hasta_utc, 1, 10) <= substr(?, 1, 10)
                   ORDER BY hasta_utc DESC LIMIT 1""", (league_id, hasta)).fetchone()
        return self.con.execute(
            "SELECT * FROM model_fits WHERE league_id = ? ORDER BY hasta_utc DESC LIMIT 1", (league_id,)
        ).fetchone()

    def conteos(self) -> dict[str, int]:
        tablas = ["matches", "teams", "bookmakers", "markets", "odds_history", "raw_payloads", "collector_runs",
                  "value_signals", "model_fits"]
        return {t: self.con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in tablas}
