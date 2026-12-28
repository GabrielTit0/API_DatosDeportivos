r"""Calcula las señales de valor a partir de lo que ya está en la base y las guarda en value_signals.

    .venv\Scripts\python -m API.valor.procesador                 # umbrales del documento
    .venv\Scripts\python -m API.valor.procesador --liga spain-laliga   # solo una liga
    .venv\Scripts\python -m API.valor.procesador --ev 0.05 --umbral 0.08 --minutos 10

Para cada mercado se vuelve a recorrer su historial de cuotas en orden de hora, como si llegara en vivo:
- la mejor cuota se mantiene cambio por cambio (MejoresCuotas) y con ella se vigila el arbitraje,
- cada cambio pasa por el detector de movimientos (ventana con colas dobles monótonas).
Para el +EV se ajusta el modelo de Dixon y Coles SOLO con los partidos jugados antes de cada partido
(validación hacia adelante), así un partido ya jugado se evalúa como si aún no se supiera el resultado.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from itertools import groupby
from pathlib import Path
from typing import Any

from API.db import conectar
from API.db.repositorio import ahora, iso
from API.ligas import LIGAS
from API.valor.alertas import DetectorMovimientos
from API.valor.cuotas import MejoresCuotas, arbitraje, kelly, shin, valor_esperado
from API.valor.modelo import ModeloDixonColes, Resultado
from API.valor.resultados import ganador

LIGA = "peru-liga-1"
MIN_PARTIDOS_MODELO = 60  # con menos, el modelo no conoce bien a todos los equipos


def _fecha(texto: str) -> datetime:
    return datetime.fromisoformat(texto)


class Procesador:
    def __init__(self, con: sqlite3.Connection, ev_minimo: float = 0.05, minutos: float = 10, umbral: float = 0.08):
        self.con = con
        self.ev_minimo = ev_minimo
        self.minutos = minutos
        self.umbral = umbral
        self.senales: list[dict[str, Any]] = []
        self.modelos: dict[tuple[str, str], tuple[int | None, ModeloDixonColes | None]] = {}  # caché por (liga, día)
        self.casas = {r["nombre"]: r["id"] for r in con.execute("SELECT id, nombre FROM bookmakers")}

    # ------------------------------------------------------------ datos
    def _resultados(self, liga: str) -> list[sqlite3.Row]:
        return self.con.execute(
            """SELECT m.inicio_utc, tl.nombre_oficial AS local, tv.nombre_oficial AS visita, m.goles_local, m.goles_visita
               FROM matches m JOIN teams tl ON tl.id = m.local_id JOIN teams tv ON tv.id = m.visita_id
               WHERE m.league_id = ? AND m.goles_local IS NOT NULL AND m.inicio_utc IS NOT NULL
               ORDER BY m.inicio_utc""",
            (liga,),
        ).fetchall()

    def modelo_hasta(self, liga: str, corte: str) -> tuple[int | None, ModeloDixonColes | None]:
        """Modelo ajustado con los partidos que empezaron antes de `corte` (por día, para reusarlo)."""
        dia = corte[:10]
        clave = (liga, dia)  # cada liga tiene su propio modelo
        if clave in self.modelos:
            return self.modelos[clave]
        filas = [r for r in self._resultados(liga) if r["inicio_utc"][:10] < dia]
        if len(filas) < MIN_PARTIDOS_MODELO:
            self.modelos[clave] = (None, None)
            return self.modelos[clave]
        resultados = [
            Resultado(r["local"], r["visita"], r["goles_local"], r["goles_visita"], _fecha(r["inicio_utc"])) for r in filas
        ]
        modelo = ModeloDixonColes.ajustar(resultados, hoy=_fecha(corte))
        fit_id = self.con.execute(
            "INSERT INTO model_fits (league_id, modelo, hasta_utc, partidos, parametros, calculado_utc) VALUES (?,?,?,?,?,?)",
            (liga, "dixon-coles", corte, modelo.partidos, json.dumps(asdict(modelo)), ahora()),
        ).lastrowid
        self.modelos[clave] = (fit_id, modelo)
        return self.modelos[clave]

    # ------------------------------------------------------------ señales
    def procesar(self, liga: str = LIGA) -> dict[str, int]:
        self.senales = []  # las de esta liga: cada liga se guarda por separado
        self.modelos = {}
        with self.con:
            self.con.execute("DELETE FROM value_signals WHERE match_id IN (SELECT id FROM matches WHERE league_id = ?)", (liga,))
            self.con.execute("DELETE FROM model_fits WHERE league_id = ?", (liga,))
            partidos = self.con.execute(
                """SELECT m.id, m.inicio_utc, m.goles_local, m.goles_visita,
                          tl.nombre_oficial AS local, tv.nombre_oficial AS visita
                   FROM matches m JOIN teams tl ON tl.id = m.local_id JOIN teams tv ON tv.id = m.visita_id
                   WHERE m.league_id = ? AND EXISTS (SELECT 1 FROM markets k WHERE k.match_id = m.id)""",
                (liga,),
            ).fetchall()
            for p in partidos:
                for mercado in self.con.execute("SELECT * FROM markets WHERE match_id = ?", (p["id"],)).fetchall():
                    self._mercado(liga, p, mercado)
            self.modelo_hasta(liga, ahora())  # el modelo con todos los resultados: para próximos partidos y fuerzas
            momento = ahora()
            self.con.executemany(
                """INSERT INTO value_signals (tipo, match_id, market_id, bookmaker_id, resultado, detectada_utc,
                       hasta_utc, valor, detalle, model_fit_id, calculado_utc)
                   VALUES (:tipo, :match_id, :market_id, :bookmaker_id, :resultado, :detectada_utc,
                       :hasta_utc, :valor, :detalle, :model_fit_id, :calculado_utc)""",
                [{**s, "detalle": json.dumps(s["detalle"]), "calculado_utc": momento} for s in self.senales],
            )
        conteo: dict[str, int] = defaultdict(int)
        for s in self.senales:
            conteo[s["tipo"]] += 1
        return {"partidos": len(partidos), **conteo}

    def _senal(self, tipo, partido, mercado, detectada, valor, detalle, casa=None, resultado=None, hasta=None, fit=None):
        self.senales.append({
            "tipo": tipo, "match_id": partido["id"], "market_id": mercado["id"],
            "bookmaker_id": self.casas.get(casa) if casa else None, "resultado": resultado,
            "detectada_utc": detectada, "hasta_utc": hasta, "valor": round(valor, 6), "detalle": detalle,
            "model_fit_id": fit,
        })

    def _mercado(self, liga: str, partido: sqlite3.Row, mercado: sqlite3.Row) -> None:
        filas = self.con.execute(
            """SELECT o.*, b.nombre AS casa FROM odds_history o JOIN bookmakers b ON b.id = o.bookmaker_id
               WHERE o.market_id = ? ORDER BY o.observada_utc, o.id""",
            (mercado["id"],),
        ).fetchall()
        mejores = MejoresCuotas()
        detector = DetectorMovimientos(self.minutos, self.umbral)
        resultados = {f["resultado"] for f in filas}
        arb: dict[str, Any] | None = None  # arbitraje abierto
        # Los cambios con la misma hora llegaron juntos: se aplican todos antes de mirar el arbitraje,
        # para no ver un estado intermedio que nunca existió.
        for hora, grupo in groupby(filas, key=lambda f: f["observada_utc"]):
            for f in grupo:
                mejores.actualizar(f["casa"], f["resultado"], None if f["bloqueada"] else f["cuota_decimal"])
                if not f["bloqueada"]:
                    detector.cambio(f["casa"], f["resultado"], _fecha(hora), f["cuota_decimal"])
            cuotas = mejores.cuotas()
            if len(cuotas) == len(resultados) and len(resultados) >= 2:
                a = arbitraje(cuotas)
                if a.existe and arb is None:
                    arb = {"desde": hora, "mejor": a, "cuotas": dict(mejores.mejor)}
                elif a.existe and a.ganancia > arb["mejor"].ganancia:
                    arb["mejor"], arb["cuotas"] = a, dict(mejores.mejor)
                elif not a.existe and arb is not None:
                    self._arbitraje(partido, mercado, arb, hora)
                    arb = None
        if arb is not None:
            self._arbitraje(partido, mercado, arb, None)
        for al in detector.todas():
            self._senal(
                "alert", partido, mercado, iso(al.inicio), al.variacion,
                {"desde": al.desde, "hasta": al.hasta, "ventana_min": self.minutos, "umbral": self.umbral,
                 "direccion": al.direccion},
                casa=al.casa, resultado=al.resultado, hasta=iso(al.fin),
            )
        if partido["inicio_utc"]:
            self._valor(liga, partido, mercado, filas)

    def _arbitraje(self, partido, mercado, arb, hasta) -> None:
        a = arb["mejor"]
        self._senal(
            "arbitrage", partido, mercado, arb["desde"], a.ganancia,
            {"suma_inversas": round(a.suma_inversas, 6), "reparto": {r: round(v, 4) for r, v in a.reparto.items()},
             "cuotas": {r: {"cuota": c, "casa": k} for r, (c, k) in arb["cuotas"].items()}},
            hasta=hasta,
        )

    def _valor(self, liga, partido, mercado, filas) -> None:
        fit_id, modelo = self.modelo_hasta(liga, partido["inicio_utc"])
        if modelo is None or not modelo.confiable(partido["local"], partido["visita"]):
            return
        probs = modelo.probabilidades(partido["local"], partido["visita"]).get(mercado["clave"])
        if not probs:
            return
        # Cuotas vigentes al inicio del partido (la última de cada casa y resultado antes de empezar)
        vigentes: dict[tuple[str, str], sqlite3.Row] = {}
        for f in filas:
            if f["observada_utc"] <= partido["inicio_utc"]:
                vigentes[(f["casa"], f["resultado"])] = f
        mejores = {}
        for (casa, res), f in vigentes.items():
            if not f["bloqueada"] and f["cuota_decimal"] > mejores.get(res, (0, ""))[0]:
                mejores[res] = (f["cuota_decimal"], casa)
        if set(mejores) != set(probs):
            return
        mercado_shin, _ = shin({r: c for r, (c, _) in mejores.items()})
        gano = ganador(mercado["clave"], partido["goles_local"], partido["goles_visita"])
        for res, (cuota, casa) in mejores.items():
            ev = valor_esperado(probs[res], cuota)
            if ev >= self.ev_minimo:
                self._senal(
                    "ev", partido, mercado, vigentes[(casa, res)]["observada_utc"], ev,
                    {"cuota": cuota, "p_modelo": round(probs[res], 4), "p_mercado_shin": round(mercado_shin[res], 4),
                     "kelly": round(kelly(probs[res], cuota), 4), "resultado_real": gano,
                     "acerto": None if gano is None else gano == res},
                    casa=casa, resultado=res, fit=fit_id,
                )


def main() -> None:
    parser = argparse.ArgumentParser(description="Calcula arbitrajes, apuestas +EV y alertas de movimiento.")
    parser.add_argument("--db", type=Path, default=None)
    parser.add_argument("--ev", type=float, default=0.05, help="EV mínimo para señalar una cuota (0.05 = 5 %%)")
    parser.add_argument("--minutos", type=float, default=10, help="ventana de las alertas (10)")
    parser.add_argument("--umbral", type=float, default=0.08, help="variación que dispara una alerta (0.08)")
    parser.add_argument("--liga", action="append", choices=list(LIGAS), help="solo esta liga (se puede repetir)")
    args = parser.parse_args()
    con = conectar(args.db)
    procesador = Procesador(con, args.ev, args.minutos, args.umbral)
    con_partidos = {r["league_id"] for r in con.execute("SELECT DISTINCT league_id FROM matches")}
    for liga in args.liga or [x for x in LIGAS if x in con_partidos]:
        print(f"{LIGAS[liga].nombre} ({LIGAS[liga].pais}):", json.dumps(procesador.procesar(liga), ensure_ascii=False))


if __name__ == "__main__":
    main()
