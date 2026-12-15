"""Límite de uso por clave con una cubeta de fichas (documento, secc. 8.5; EdA 7.2 y 11.6).

Cada clave tiene una cubeta con `capacidad` fichas que se rellena a ritmo constante.
Cada petición gasta una ficha; sin fichas, la respuesta es 429. El estado de todas las
claves vive en una tabla hash (dict), así que cada petición cuesta O(1).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class Decision:
    permitida: bool
    restantes: int
    reinicio_s: int  # segundos hasta tener la cubeta llena otra vez
    espera_s: int  # segundos hasta la próxima ficha (si no se permitió)


class CubetaFichas:
    def __init__(self, capacidad: int = 120, por_minuto: int = 120, reloj: Callable[[], float] = time.monotonic):
        self.capacidad = capacidad
        self.recarga_por_s = por_minuto / 60
        self.reloj = reloj
        self._cubetas: dict[int, tuple[float, float]] = {}  # clave -> (fichas, última recarga)

    def tomar(self, clave: int) -> Decision:
        ahora = self.reloj()
        fichas, antes = self._cubetas.get(clave, (float(self.capacidad), ahora))
        fichas = min(self.capacidad, fichas + (ahora - antes) * self.recarga_por_s)
        permitida = fichas >= 1
        if permitida:
            fichas -= 1
        self._cubetas[clave] = (fichas, ahora)
        return Decision(
            permitida=permitida,
            restantes=int(fichas),
            reinicio_s=math.ceil((self.capacidad - fichas) / self.recarga_por_s),
            espera_s=0 if permitida else math.ceil((1 - fichas) / self.recarga_por_s),
        )

    def consultar(self, clave: int) -> int:
        """Fichas que le quedan a una clave, sin gastar ninguna."""
        fichas, antes = self._cubetas.get(clave, (float(self.capacidad), self.reloj()))
        return int(min(self.capacidad, fichas + (self.reloj() - antes) * self.recarga_por_s))
