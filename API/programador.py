"""Programación de consultas de la ingesta (documento, secc. 9.1 y 10).

Cada partido es una tarea con la hora de su próxima consulta. Las tareas viven en un montículo
binario (heapq) ordenado por esa hora: sacar la siguiente cuesta O(log m) en vez de recorrer las
m tareas. Reprogramar una tarea no la busca dentro del montículo: se agrega otra entrada y la vieja
se descarta al salir (borrado perezoso), porque su versión ya no coincide.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass, field
from datetime import datetime, timedelta


def frecuencia(inicio: datetime | None, ahora: datetime) -> timedelta:
    """Cada cuánto consultar un partido según cuánto falta: en vivo seguido, la próxima semana una vez al día."""
    if inicio is None:
        return timedelta(days=1)
    falta = inicio - ahora
    if falta < timedelta(hours=-3):
        return timedelta(days=7)  # ya terminó: solo para corregir resultados
    if falta < timedelta(0):
        return timedelta(minutes=2)  # en vivo
    if falta < timedelta(hours=2):
        return timedelta(minutes=10)
    if falta < timedelta(days=1):
        return timedelta(hours=1)
    if falta < timedelta(days=3):
        return timedelta(hours=6)
    return timedelta(days=1)


@dataclass(order=True)
class _Entrada:
    hora: datetime
    version: int
    tarea: str = field(compare=False)


class ColaConsultas:
    def __init__(self) -> None:
        self.monticulo: list[_Entrada] = []
        self.versiones: dict[str, int] = {}  # tabla hash tarea -> versión vigente

    def programar(self, tarea: str, hora: datetime) -> None:
        """Agrega o reprograma una tarea. O(log m)."""
        version = self.versiones.get(tarea, 0) + 1
        self.versiones[tarea] = version
        heapq.heappush(self.monticulo, _Entrada(hora, version, tarea))

    def quitar(self, tarea: str) -> None:
        self.versiones.pop(tarea, None)

    def siguiente(self, ahora: datetime) -> str | None:
        """La tarea más urgente si ya le toca (y la saca); si no, None. O(log m) amortizado."""
        while self.monticulo:
            e = self.monticulo[0]
            if self.versiones.get(e.tarea) != e.version:
                heapq.heappop(self.monticulo)  # entrada vieja: la tarea se reprogramó o se quitó
                continue
            if e.hora > ahora:
                return None
            heapq.heappop(self.monticulo)
            del self.versiones[e.tarea]
            return e.tarea
        return None

    def proxima_hora(self) -> datetime | None:
        while self.monticulo and self.versiones.get(self.monticulo[0].tarea) != self.monticulo[0].version:
            heapq.heappop(self.monticulo)
        return self.monticulo[0].hora if self.monticulo else None

    def __len__(self) -> int:
        return len(self.versiones)


class ListaConsultas:
    """Versión ingenua para el experimento: busca la más urgente recorriendo todas las tareas, O(m)."""

    def __init__(self) -> None:
        self.tareas: dict[str, datetime] = {}

    def programar(self, tarea: str, hora: datetime) -> None:
        self.tareas[tarea] = hora

    def siguiente(self, ahora: datetime) -> str | None:
        if not self.tareas:
            return None
        tarea = min(self.tareas, key=self.tareas.__getitem__)
        if self.tareas[tarea] > ahora:
            return None
        del self.tareas[tarea]
        return tarea
