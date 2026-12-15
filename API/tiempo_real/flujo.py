"""Flujo de eventos de cada partido, con la misma forma que Redis Streams (documento, secc. 7.3 y 9.4).

Cada evento recibe un identificador "milisegundos-secuencia" que solo crece, como XADD. Un cliente que
se reconecta manda el último que recibió y se le reenvía solo lo que le falta, como XRANGE: se recorre
el flujo desde el final hacia atrás hasta llegar a ese id, así que cuesta O(k) para k eventos pendientes,
no O(n) para todo el historial. Cada flujo tiene un tope de longitud, como XADD ... MAXLEN.

Esta PC no tiene Redis, así que los flujos viven en memoria del servidor. La interfaz (agregar,
leer_desde, ultimo_id) es la que se cambiaría por XADD y XRANGE al instalar Redis.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any


def id_a_tupla(evento_id: str | None) -> tuple[int, int]:
    if not evento_id:
        return (0, 0)
    ms, _, seq = evento_id.partition("-")
    return (int(ms), int(seq or 0))


@dataclass
class Evento:
    id: str
    match_id: int
    tipo: str  # odds, status, event, market, signal (snapshot y bet no pasan por el flujo)
    datos: dict[str, Any]
    recibido_utc: str  # cuándo el sistema recibió el cambio (para medir la latencia, RNF-01)
    reproduccion: bool = False
    clave: tuple[int, int] = field(default=(0, 0), repr=False)

    def mensaje(self) -> dict[str, Any]:
        return {"id": self.id, "match_id": self.match_id, "type": self.tipo, "data": self.datos,
                "received_at": self.recibido_utc, "replay": self.reproduccion}


class FlujoEventos:
    def __init__(self, tope: int = 5000, reloj_ms: Callable[[], int] | None = None):
        self.tope = tope
        self.flujos: dict[int, deque[Evento]] = {}  # tabla hash match_id -> flujo
        self.reloj_ms = reloj_ms or (lambda: time.time_ns() // 1_000_000)
        self.ultimo: tuple[int, int] = (0, 0)
        self.oyentes: list[Callable[[Evento], None]] = []  # la puerta WebSocket se registra aquí

    def _nuevo_id(self) -> tuple[int, int]:
        ms = self.reloj_ms()
        self.ultimo = (ms, 0) if ms > self.ultimo[0] else (self.ultimo[0], self.ultimo[1] + 1)
        return self.ultimo

    def agregar(self, match_id: int, tipo: str, datos: dict[str, Any], reproduccion: bool = False) -> Evento:
        """XADD: agrega al final del flujo del partido y avisa a los oyentes. O(1)."""
        clave = self._nuevo_id()
        evento = Evento(f"{clave[0]}-{clave[1]}", match_id, tipo, datos,
                        datetime.now(UTC).isoformat(timespec="milliseconds"), reproduccion, clave)
        self.flujos.setdefault(match_id, deque(maxlen=self.tope)).append(evento)
        for oyente in self.oyentes:
            oyente(evento)
        return evento

    def leer_desde(self, match_id: int, ultimo_id: str | None) -> tuple[list[Evento], bool]:
        """XRANGE (ultimo_id, +]: los eventos posteriores a `ultimo_id`, en orden. O(k).

        Devuelve también si faltan eventos porque el tope ya los descartó (entonces solo sirve la foto).
        """
        flujo = self.flujos.get(match_id)
        if not flujo:
            return [], False
        desde = id_a_tupla(ultimo_id)
        pendientes = []
        for evento in reversed(flujo):  # desde el final: se detiene al llegar a lo que el cliente ya tiene
            if evento.clave <= desde:
                break
            pendientes.append(evento)
        pendientes.reverse()
        incompleto = bool(ultimo_id) and len(pendientes) == len(flujo) and flujo[0].clave > desde and len(flujo) == self.tope
        return pendientes, incompleto

    def leer_todo(self, match_id: int) -> list[Evento]:
        """Versión ingenua para el experimento: reenviar el historial completo."""
        return list(self.flujos.get(match_id, ()))

    def ultimo_id(self, match_id: int) -> str | None:
        flujo = self.flujos.get(match_id)
        return flujo[-1].id if flujo else None
