"""Centro de partidos: une la máquina de estados, la base de datos, el flujo de eventos y la liquidación.

Todo cambio en vivo pasa por aquí: se valida con la tabla de transiciones, se guarda (match_events solo
crece), se actualiza el estado de los mercados y se agrega al flujo del partido para la puerta WebSocket.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from typing import Any

from API.db.repositorio import ahora
from API.plataforma.cuentas import Plataforma
from API.tiempo_real.estados import DESCRIPCION, CicloPartido, Gol, TransicionInvalida
from API.tiempo_real.flujo import FlujoEventos

ORDEN = {"1": 0, "X": 1, "2": 2, "odds_over": 0, "odds_under": 1, "btts_yes": 0, "btts_no": 1}


@dataclass
class Origen:
    fuente: str = "admin"
    run_id: int | None = None
    version: str = "manual"
    simulado: bool = False
    reproduccion: bool = False


@dataclass
class Reloj:
    """Minuto del partido: base + minutos por segundo transcurridos (en una reproducción es acelerado)."""
    minuto: float
    desde: float
    minutos_por_s: float = 1 / 60

    def ahora(self) -> int:
        return int(self.minuto + (time.monotonic() - self.desde) * self.minutos_por_s)


def resultado_reservado(league_id: str, estado: str) -> bool:
    """Un partido real ya terminado: su resultado no se muestra a quien puede apostar en su reproducción."""
    return estado in ("FT", "SETTLED") and league_id != "demo-replay"


class CentroPartidos:
    def __init__(self, con: sqlite3.Connection, flujo: FlujoEventos, plataforma: Plataforma):
        self.con = con
        self.flujo = flujo
        self.plataforma = plataforma
        self.ciclos: dict[int, CicloPartido] = {}  # tabla hash match_id -> estado vivo
        self.relojes: dict[int, Reloj] = {}
        self.reproducciones: dict[int, dict[str, Any]] = {}  # match_id de la copia -> datos de la reproducción

    # ------------------------------------------------------------ estado
    def ciclo(self, match_id: int) -> CicloPartido:
        if match_id not in self.ciclos:
            p = self.con.execute("SELECT estado, goles_local, goles_visita FROM matches WHERE id = ?", (match_id,)).fetchone()
            if p is None:
                raise KeyError(match_id)
            goles = [Gol("local", None)] * (p["goles_local"] or 0) + [Gol("visita", None)] * (p["goles_visita"] or 0)
            self.ciclos[match_id] = CicloPartido(estado=p["estado"], goles=list(goles))
        return self.ciclos[match_id]

    def estado_mercado(self, market_id: int) -> str:
        """Para la plataforma: el estado de un mercado según la máquina de estados de su partido."""
        fila = self.con.execute("SELECT match_id, estado FROM markets WHERE id = ?", (market_id,)).fetchone()
        return self.ciclo(fila["match_id"]).mercados if fila else "cerrado"

    def _evento(self, match_id: int, tipo: str, origen: Origen, minuto: int | None = None,
                equipo: str | None = None, detalle: dict[str, Any] | None = None) -> None:
        self.con.execute(
            """INSERT INTO match_events (match_id, minuto, tipo, equipo, detalle, simulado, fuente, obtenido_utc,
                                         collector_run_id, version) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (match_id, minuto, tipo, equipo, json.dumps(detalle or {}, ensure_ascii=False), int(origen.simulado),
             origen.fuente, ahora(), origen.run_id, origen.version))

    def _guardar_marcador(self, match_id: int, c: CicloPartido) -> None:
        gl, gv = c.marcador
        self.con.execute("UPDATE matches SET estado = ?, goles_local = ?, goles_visita = ? WHERE id = ?",
                         (c.estado, gl, gv, match_id))

    def _mercados(self, match_id: int, c: CicloPartido, origen: Origen) -> None:
        nuevo = c.mercados
        cambiados = self.con.execute("SELECT id, clave FROM markets WHERE match_id = ? AND estado != ?",
                                     (match_id, nuevo)).fetchall()
        if cambiados:
            self.con.execute("UPDATE markets SET estado = ? WHERE match_id = ?", (nuevo, match_id))
            self.flujo.agregar(match_id, "market", {"status": nuevo, "markets": [m["clave"] for m in cambiados]},
                               origen.reproduccion)

    def pasar(self, match_id: int, hacia: str, origen: Origen | None = None, minuto: int | None = None,
              validacion: str | None = None) -> dict[str, Any]:
        """Cambia el estado del partido. Una transición que la tabla no permite lanza TransicionInvalida."""
        origen = origen or Origen()
        c = self.ciclo(match_id)
        desde, hacia = c.pasar(hacia)
        minuto = minuto if minuto is not None else self.minuto(match_id)
        with self.con:
            self._guardar_marcador(match_id, c)
            self._evento(match_id, "estado", origen, minuto, None, {"desde": desde, "hacia": hacia})
            self._mercados(match_id, c, origen)
        datos = {"from": desde, "status": hacia, "description": DESCRIPCION.get(hacia, hacia), "minute": minuto,
                 "score": self._marcador(c), "markets": c.mercados}
        if match_id in self.relojes:
            datos["clock"] = {"minute": self.relojes[match_id].minuto,
                              "minutes_per_second": self.relojes[match_id].minutos_por_s,
                              "running": hacia in ("LIVE_1H", "LIVE_2H", "ET")}
        self.flujo.agregar(match_id, "status", datos, origen.reproduccion)
        if hacia == "SETTLED":
            liquidadas = self.plataforma.liquidar(match_id, validacion or origen.fuente)
            datos["settled_bets"] = len(liquidadas)
        return datos

    def gol(self, match_id: int, equipo: str, minuto: int, origen: Origen | None = None) -> dict[str, Any]:
        origen = origen or Origen()
        c = self.ciclo(match_id)
        c.gol(equipo, minuto, origen.simulado)
        with self.con:
            self._guardar_marcador(match_id, c)
            self._evento(match_id, "gol", origen, minuto, equipo)
        datos = {"kind": "goal", "team": equipo, "minute": minuto, "score": self._marcador(c),
                 "simulated_minute": origen.simulado}
        self.flujo.agregar(match_id, "event", datos, origen.reproduccion)
        return datos

    def anular_gol(self, match_id: int, minuto: int, motivo: str, origen: Origen | None = None) -> dict[str, Any]:
        """En VAR: GOAL_CANCELLED, se quita el último gol y se avisa; luego hay que volver al estado anterior."""
        origen = origen or Origen()
        c = self.ciclo(match_id)
        if c.estado != "VAR":
            raise TransicionInvalida(c.estado, "GOAL_CANCELLED")
        quitado = c.anular_gol()
        with self.con:
            self._guardar_marcador(match_id, c)
            self._evento(match_id, "gol_anulado", origen, minuto, quitado.equipo, {"motivo": motivo})
            self._evento(match_id, "estado", origen, minuto, None, {"desde": "VAR", "hacia": "GOAL_CANCELLED"})
        datos = {"kind": "goal_cancelled", "team": quitado.equipo, "minute": minuto, "reason": motivo,
                 "score": self._marcador(c), "simulated_minute": origen.simulado}
        self.flujo.agregar(match_id, "event", datos, origen.reproduccion)
        self.flujo.agregar(match_id, "status", {"from": "VAR", "status": "GOAL_CANCELLED",
                                                "description": DESCRIPCION["GOAL_CANCELLED"], "minute": minuto,
                                                "score": self._marcador(c), "markets": c.mercados}, origen.reproduccion)
        return datos

    def evento_simple(self, match_id: int, tipo: str, equipo: str | None, minuto: int, origen: Origen,
                      detalle: dict[str, Any] | None = None) -> None:
        """Tarjetas u otros avisos que no cambian el estado."""
        with self.con:
            self._evento(match_id, tipo, origen, minuto, equipo, detalle)
        self.flujo.agregar(match_id, "event", {"kind": tipo, "team": equipo, "minute": minuto, **(detalle or {}),
                                               "simulated_minute": origen.simulado}, origen.reproduccion)

    def corregir(self, match_id: int, goles_local: int, goles_visita: int, validacion: str) -> list[dict[str, Any]]:
        """Corrección del resultado ya liquidado (CU-11): filas nuevas, nunca se edita lo anterior."""
        c = self.ciclo(match_id)
        c.goles = [Gol("local", None)] * goles_local + [Gol("visita", None)] * goles_visita
        cambios = self.plataforma.corregir(match_id, goles_local, goles_visita, validacion)
        with self.con:
            self._evento(match_id, "correccion", Origen(validacion), None, None,
                         {"marcador": f"{goles_local}-{goles_visita}", "apuestas_corregidas": len(cambios)})
        self.flujo.agregar(match_id, "event", {"kind": "correction", "score": self._marcador(c),
                                               "corrected_bets": len(cambios)})
        return cambios

    # ------------------------------------------------------------ lectura
    @staticmethod
    def _marcador(c: CicloPartido) -> dict[str, int]:
        gl, gv = c.marcador
        return {"home": gl, "away": gv}

    def minuto(self, match_id: int) -> int | None:
        reloj = self.relojes.get(match_id)
        c = self.ciclos.get(match_id)
        if reloj is None or c is None:
            return None
        if c.estado in ("LIVE_1H", "LIVE_2H", "ET"):
            return reloj.ahora()
        return int(reloj.minuto)

    def mejores(self, market_id: int) -> dict[str, dict[str, Any]]:
        filas = self.con.execute(
            """SELECT * FROM (
                   SELECT o.resultado, o.cuota_decimal, o.bloqueada, o.observada_utc, b.nombre AS casa,
                          ROW_NUMBER() OVER (PARTITION BY o.bookmaker_id, o.resultado
                                             ORDER BY o.observada_utc DESC, o.id DESC) AS n
                   FROM odds_history o JOIN bookmakers b ON b.id = o.bookmaker_id WHERE o.market_id = ?)
               WHERE n = 1 AND bloqueada = 0""", (market_id,)).fetchall()
        mejores: dict[str, dict[str, Any]] = {}
        for f in filas:
            if f["resultado"] not in mejores or f["cuota_decimal"] > mejores[f["resultado"]]["odds"]:
                mejores[f["resultado"]] = {"odds": f["cuota_decimal"], "bookmaker": f["casa"]}
        return dict(sorted(mejores.items(), key=lambda kv: ORDEN.get(kv[0], 9)))

    def reservado(self, match_id: int) -> bool:
        liga = self.con.execute("SELECT league_id FROM matches WHERE id = ?", (match_id,)).fetchone()["league_id"]
        return resultado_reservado(liga, self.ciclo(match_id).estado)

    def foto(self, match_id: int) -> dict[str, Any]:
        """Lo que recibe un cliente al suscribirse: estado, marcador, minuto, cuotas vigentes y señales."""
        p = self.con.execute(
            """SELECT m.*, tl.nombre_oficial AS local, tv.nombre_oficial AS visita FROM matches m
               JOIN teams tl ON tl.id = m.local_id JOIN teams tv ON tv.id = m.visita_id WHERE m.id = ?""",
            (match_id,)).fetchone()
        c = self.ciclo(match_id)
        mercados = {m["clave"]: {"status": c.mercados, "best": self.mejores(m["id"])}
                    for m in self.con.execute("SELECT * FROM markets WHERE match_id = ? ORDER BY clave", (match_id,))}
        senales = self.con.execute(
            """SELECT s.tipo, s.resultado, s.valor, s.detectada_utc, s.hasta_utc, s.detalle, b.nombre AS casa, k.clave
               FROM value_signals s JOIN markets k ON k.id = s.market_id LEFT JOIN bookmakers b ON b.id = s.bookmaker_id
               WHERE s.match_id = ? ORDER BY s.id DESC LIMIT 20""", (match_id,)).fetchall()
        eventos = self.con.execute(
            "SELECT minuto, tipo, equipo, detalle, simulado FROM match_events WHERE match_id = ? AND tipo != 'estado' ORDER BY id",
            (match_id,)).fetchall()
        reloj = self.relojes.get(match_id)
        return {
            "match": {"id": p["id"], "league_id": p["league_id"], "home": p["local"], "away": p["visita"],
                      "kickoff_utc": p["inicio_utc"]},
            "status": c.estado, "description": DESCRIPCION.get(c.estado, c.estado), "score": self._marcador(c),
            "minute": self.minuto(match_id),
            "clock": {"minute": reloj.minuto, "minutes_per_second": reloj.minutos_por_s,
                      "running": c.estado in ("LIVE_1H", "LIVE_2H", "ET")} if reloj else None,
            "markets": mercados,
            "events": [{"minute": e["minuto"], "kind": e["tipo"], "team": e["equipo"], **json.loads(e["detalle"]),
                        "simulated_minute": bool(e["simulado"])} for e in eventos],
            "signals": [{"type": s["tipo"], "market": s["clave"], "bookmaker": s["casa"], "outcome": s["resultado"],
                         "value": s["valor"], "detected_at": s["detectada_utc"], "until": s["hasta_utc"],
                         "detail": json.loads(s["detalle"])} for s in senales],
            "replay": self.reproducciones.get(match_id),
        }
