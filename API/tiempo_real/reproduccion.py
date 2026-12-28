"""Modo de reproducción (documento, secc. 9.4; RF-20; C5).

Toma un partido ya jugado y lo vuelve a emitir como si fuera en vivo, por el mismo camino que un
partido real: cuotas -> motor de valor -> flujo -> WebSocket, y estados -> liquidación de apuestas.

- Crea una copia del partido en la liga "demo-replay", con sus mercados abiertos, para no mezclarla
  con los datos reales ni con el modelo. Todos sus mensajes llevan replay = true.
- Previa: el historial real de cuotas se comprime en `previa_s` segundos, respetando el orden y la
  proporción entre los cambios. El motor de valor usa las horas originales (la ventana de 10 minutos
  de las alertas se refiere al mercado real).
- Partido: el marcador final es el real. OddsHarvester no entrega en qué minuto fue cada gol, así que los
  minutos se generan (con semilla fija) y van marcados como simulados. Con `con_var`, además se agrega un
  gol que el VAR anula, para mostrar VAR -> GOAL_CANCELLED -> estado anterior sin cambiar el resultado.
- Al terminar: FT y luego SETTLED, validado como "reproduccion", y se liquidan las apuestas.
"""

from __future__ import annotations

import asyncio
import json
import random
import sqlite3
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from API.db.repositorio import Repositorio, ahora, iso
from API.tiempo_real.centro import CentroPartidos, Origen, Reloj
from API.valor.cuotas import kelly, valor_esperado
from API.valor.en_vivo import MotorMercado
from API.valor.modelo import ModeloDixonColes

LIGA_REPRODUCCION = "demo-replay"
VERSION = "reproduccion-1"
EV_MINIMO = 0.05


def _fecha(texto: str) -> datetime:
    return datetime.fromisoformat(texto)


def _iso_ms() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@dataclass(order=True)
class Paso:
    t: float  # segundos desde que empieza la reproducción
    orden: int
    accion: str = field(compare=False)
    datos: dict[str, Any] = field(compare=False, default_factory=dict)


class Reproductor:
    def __init__(self, centro: CentroPartidos, repo: Repositorio,
                 dormir: Callable[[float], Awaitable[None]] = asyncio.sleep):
        self.centro = centro
        self.repo = repo
        self.con: sqlite3.Connection = repo.con
        self.dormir = dormir
        self.tareas: dict[int, asyncio.Task] = {}

    # ------------------------------------------------------------ preparación
    def preparar(self, origen_id: int, velocidad: float = 60, previa_s: float = 90, con_var: bool = True,
                 semilla: int | None = None) -> tuple[int, list[Paso]]:
        o = self.con.execute("SELECT * FROM matches WHERE id = ?", (origen_id,)).fetchone()
        if o is None:
            raise KeyError(origen_id)
        if o["goles_local"] is None or o["inicio_utc"] is None:
            raise ValueError("Solo se puede reproducir un partido ya jugado y con hora de inicio")
        mercados = self.con.execute("SELECT * FROM markets WHERE match_id = ?", (origen_id,)).fetchall()
        if not mercados:
            raise ValueError("El partido no tiene cuotas que reproducir")
        run_id = self.repo.iniciar_ejecucion("replay", VERSION)
        inicio = datetime.now(UTC) + timedelta(seconds=previa_s)
        with self.con:
            copia = self.con.execute(
                """INSERT INTO matches (fuente_evento, league_id, temporada, local_id, visita_id, inicio_utc, estado, url,
                                        fuente, obtenido_utc, collector_run_id, version)
                   VALUES (?, ?, ?, ?, ?, ?, 'NS', ?, 'replay', ?, ?, ?)""",
                (f"replay:{o['fuente_evento']}:{run_id}", LIGA_REPRODUCCION, o["temporada"], o["local_id"],
                 o["visita_id"], iso(inicio), o["url"], ahora(), run_id, VERSION)).lastrowid
            ids = {}
            for m in mercados:
                ids[m["id"]] = self.con.execute(
                    "INSERT INTO markets (match_id, clave, tipo, periodo, estado) VALUES (?, ?, ?, ?, 'abierto')",
                    (copia, m["clave"], m["tipo"], m["periodo"])).lastrowid
        pasos = self._pasos_previa(o, mercados, ids, previa_s)
        pasos += self._pasos_partido(o, previa_s, velocidad, con_var, semilla if semilla is not None else origen_id)
        pasos.sort()
        self.centro.reproducciones[copia] = {
            "source_match_id": origen_id, "speed": velocidad, "prematch_seconds": previa_s, "with_var": con_var,
            "run_id": run_id, "started_at": ahora(), "duration_s": round(pasos[-1].t, 1),
            "note": "Cuotas y resultado reales; minutos de los goles y horas de los estados simulados.",
        }
        return copia, pasos

    def _pasos_previa(self, o, mercados, ids: dict[int, int], previa_s: float) -> list[Paso]:
        filas = self.con.execute(
            f"""SELECT o.*, b.nombre AS casa, k.clave FROM odds_history o JOIN bookmakers b ON b.id = o.bookmaker_id
                JOIN markets k ON k.id = o.market_id WHERE o.market_id IN ({','.join('?' * len(ids))})
                ORDER BY o.observada_utc, o.id""", list(ids)).fetchall()
        claves = {f["market_id"]: f["clave"] for f in filas}
        inicio = _fecha(o["inicio_utc"])
        t0 = min((_fecha(f["observada_utc"]) for f in filas), default=inicio)
        tramo = max((inicio - t0).total_seconds(), 1)
        vistos: set[tuple[int, str, str]] = set()
        lotes: dict[tuple[float, int, datetime], list[dict[str, Any]]] = {}  # cambios que llegaron juntos
        for f in filas:
            hora = _fecha(f["observada_utc"])
            clave = (f["market_id"], f["casa"], f["resultado"])
            if clave not in vistos and hora >= inicio:
                t, hora = 0.0, t0  # sin historial: la cuota no se movió, estaba así desde la apertura
            elif hora >= inicio:
                t, hora = previa_s - 3, inicio - timedelta(seconds=1)  # cuota de cierre
            else:
                t = (hora - t0).total_seconds() / tramo * (previa_s - 5)
            vistos.add(clave)
            lotes.setdefault((t, f["market_id"], hora), []).append(
                {"casa": f["casa"], "resultado": f["resultado"], "cuota": f["cuota_decimal"],
                 "bloqueada": bool(f["bloqueada"])})
        pasos = [Paso(t, i, "cuotas", {"market_id": ids[market_id], "clave": claves[market_id], "hora_original": hora,
                                       "cambios": cambios})
                 for i, ((t, market_id, hora), cambios) in enumerate(lotes.items())]
        pasos.append(Paso(previa_s - 1, len(filas), "valor_esperado", {"origen": dict(o)}))
        return pasos

    def _pasos_partido(self, o, previa_s: float, velocidad: float, con_var: bool, semilla: int) -> list[Paso]:
        mps = velocidad / 60  # minutos de partido por segundo
        rnd = random.Random(semilla)

        def t(minuto: float) -> float:  # segundo de la reproducción en que ocurre ese minuto
            return previa_s + (minuto if minuto <= 45 else minuto + 15) / mps  # 15 minutos de entretiempo

        n = 10_000
        pasos = [Paso(previa_s, n, "estado", {"hacia": "LIVE_1H", "minuto": 0}),
                 Paso(t(45), n + 1, "estado", {"hacia": "HT", "minuto": 45}),
                 Paso(t(45) + 15 / mps, n + 2, "estado", {"hacia": "LIVE_2H", "minuto": 45}),
                 Paso(t(90), n + 3, "estado", {"hacia": "FT", "minuto": 90}),
                 Paso(t(90) + 3, n + 4, "estado", {"hacia": "SETTLED", "minuto": 90})]
        goles = ["local"] * o["goles_local"] + ["visita"] * o["goles_visita"]
        minutos = sorted(rnd.sample([m for m in range(1, 90) if m != 45], len(goles)))
        rnd.shuffle(goles)
        for k, (minuto, equipo) in enumerate(zip(minutos, goles)):
            pasos.append(Paso(t(minuto), n + 10 + k, "gol", {"equipo": equipo, "minuto": minuto}))
        if con_var:
            libres = [m for m in range(10, 85) if m != 45 and all(abs(m - x) > 3 for x in minutos) and not 43 <= m <= 47]
            m = rnd.choice(libres)
            equipo = rnd.choice(["local", "visita"])
            pasos += [Paso(t(m), n + 50, "gol", {"equipo": equipo, "minuto": m}),
                      Paso(t(m + 0.5), n + 51, "estado", {"hacia": "VAR", "minuto": m}),
                      Paso(t(m + 2), n + 52, "anular", {"minuto": m + 2, "motivo": "fuera de juego"}),
                      Paso(t(m + 2) + 0.01, n + 53, "estado", {"hacia": "ANTERIOR", "minuto": m + 2})]
        return pasos

    # ------------------------------------------------------------ ejecución
    def recuperar_interrumpidas(self) -> int:
        """Al arrancar el servidor: una reproducción que quedó a medias (el servidor se cerró) se suspende,
        o se liquida si ya había terminado (FT). Las apuestas de una suspendida quedan pendientes."""
        filas = self.con.execute("SELECT id FROM matches WHERE league_id = ? AND estado NOT IN ('SETTLED', 'SUSPENDED')",
                                 (LIGA_REPRODUCCION,)).fetchall()
        origen = Origen("replay", None, VERSION, simulado=True, reproduccion=True)
        for f in filas:
            ciclo = self.centro.ciclo(f["id"])
            hacia = "SETTLED" if ciclo.estado == "FT" else "SUSPENDED"
            if ciclo.puede(hacia):
                self.centro.pasar(f["id"], hacia, origen, validacion="reproduccion")
        return len(filas)

    def iniciar(self, origen_id: int, **opciones) -> int:
        copia, pasos = self.preparar(origen_id, **opciones)
        self.tareas[copia] = asyncio.get_running_loop().create_task(self.correr(copia, pasos))
        return copia

    async def correr(self, copia: int, pasos: list[Paso]) -> None:
        info = self.centro.reproducciones[copia]
        origen = Origen("replay", info["run_id"], VERSION, simulado=True, reproduccion=True)
        mps = info["speed"] / 60
        motores: dict[int, MotorMercado] = {}
        resultados: dict[int, set[str]] = {}
        for p in pasos:
            if p.accion == "cuotas":
                resultados.setdefault(p.datos["market_id"], set()).update(c["resultado"] for c in p.datos["cambios"])
        comienzo = time.monotonic()
        try:
            for p in pasos:
                espera = p.t - (time.monotonic() - comienzo)
                if espera > 0:
                    await self.dormir(espera)
                if p.accion == "cuotas":
                    d = p.datos
                    motor = motores.setdefault(d["market_id"], MotorMercado(resultados[d["market_id"]]))
                    self._cuotas(copia, d, motor, origen)
                elif p.accion == "valor_esperado":
                    self._valor_esperado(copia, p.datos["origen"], origen)
                elif p.accion == "estado":
                    hacia, minuto = p.datos["hacia"], p.datos["minuto"]
                    # El reloj corre solo en LIVE_1H y LIVE_2H; en los demás estados queda en `minuto`.
                    self.centro.relojes[copia] = Reloj(minuto, time.monotonic(), mps)
                    self.centro.pasar(copia, hacia, origen, minuto, validacion="reproduccion")
                elif p.accion == "gol":
                    self.centro.gol(copia, p.datos["equipo"], p.datos["minuto"], origen)
                elif p.accion == "anular":
                    self.centro.anular_gol(copia, p.datos["minuto"], p.datos["motivo"], origen)
            info["finished_at"] = ahora()
            self.repo.terminar_ejecucion(info["run_id"], "ok", len(pasos))
        except asyncio.CancelledError:
            self.repo.terminar_ejecucion(info["run_id"], "error", 0, "cancelada al cerrar el servidor")
            raise
        except Exception as e:  # noqa: BLE001 - se registra en collector_runs
            self.repo.terminar_ejecucion(info["run_id"], "error", 0, f"{type(e).__name__}: {e}")
            raise

    def _cuotas(self, copia: int, d: dict[str, Any], motor: MotorMercado, origen: Origen) -> None:
        momento = _iso_ms()
        for c in d["cambios"]:
            self.repo._agregar_cuota(d["market_id"], self.repo._casa_id(c["casa"]), c["resultado"], c["cuota"],
                                     c["bloqueada"], momento, (origen.fuente, momento, origen.run_id, origen.version))
        self.con.commit()
        senales = motor.lote([(c["casa"], c["resultado"], None if c["bloqueada"] else c["cuota"]) for c in d["cambios"]],
                             d["hora_original"])
        mejores = motor.mejores_dict()
        for c in d["cambios"]:
            self.centro.flujo.agregar(copia, "odds", {
                "market": d["clave"], "bookmaker": c["casa"], "outcome": c["resultado"], "odds": c["cuota"],
                "blocked": c["bloqueada"], "best": mejores, "original_time": iso(d["hora_original"])}, True)
        for s in senales:
            self._senal(copia, d["market_id"], d["clave"], s, momento, d["hora_original"])

    def _senal(self, copia: int, market_id: int, clave: str, s: dict[str, Any], momento: str, hora_original) -> None:
        if s["event"] == "start":
            casa_id = self.repo._casa_id(s["bookmaker"]) if s["bookmaker"] else None
            with self.con:
                self.con.execute(
                    """INSERT INTO value_signals (tipo, match_id, market_id, bookmaker_id, resultado, detectada_utc, valor,
                                                  detalle, calculado_utc) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (s["type"], copia, market_id, casa_id, s["outcome"], momento[:19] + "+00:00", s["value"],
                     json.dumps({**s["detail"], "hora_original": iso(hora_original), "reproduccion": True}), momento))
        self.centro.flujo.agregar(copia, "signal", {**s, "market": clave, "original_time": iso(hora_original)}, True)

    def _valor_esperado(self, copia: int, original: dict[str, Any], origen: Origen) -> None:
        """Antes del inicio: +EV con el modelo ajustado solo con partidos anteriores al original."""
        fila = self.repo.modelo(original["league_id"], original["inicio_utc"])
        if fila is None:
            return
        modelo = ModeloDixonColes(**json.loads(fila["parametros"]))
        equipos = self.con.execute(
            """SELECT tl.nombre_oficial AS local, tv.nombre_oficial AS visita FROM matches m
               JOIN teams tl ON tl.id = m.local_id JOIN teams tv ON tv.id = m.visita_id WHERE m.id = ?""",
            (copia,)).fetchone()
        if not modelo.confiable(equipos["local"], equipos["visita"]):
            return
        probs = modelo.probabilidades(equipos["local"], equipos["visita"])
        for m in self.con.execute("SELECT * FROM markets WHERE match_id = ?", (copia,)).fetchall():
            for res, p in probs.get(m["clave"], {}).items():
                mejor = self.centro.mejores(m["id"]).get(res)
                if not mejor:
                    continue
                ev = valor_esperado(p, mejor["odds"])
                if ev >= EV_MINIMO:
                    s = {"type": "ev", "event": "start", "bookmaker": mejor["bookmaker"], "outcome": res,
                         "value": round(ev, 4), "detail": {"cuota": mejor["odds"], "p_modelo": round(p, 4),
                                                           "kelly": round(kelly(p, mejor["odds"]), 4)}}
                    self._senal(copia, m["id"], m["clave"], s, _iso_ms(), _fecha(original["inicio_utc"]))
