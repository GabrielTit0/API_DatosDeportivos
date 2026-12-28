"""Límite de uso por clave con una cubeta de fichas (documento, secc. 8.5; EdA 7.2 y 11.6).

Cada clave tiene una cubeta con `capacidad` fichas que se rellena a ritmo constante.
Cada petición gasta una ficha; sin fichas, la respuesta es 429. El estado de todas las
claves vive en una tabla hash (dict), así que cada petición cuesta O(1).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Hashable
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
        self._cubetas: dict[Hashable, tuple[float, float]] = {}  # clave -> (fichas, última recarga)

    def tomar(self, clave: Hashable) -> Decision:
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

    def consultar(self, clave: Hashable) -> int:
        """Fichas que le quedan a una clave, sin gastar ninguna."""
        fichas, antes = self._cubetas.get(clave, (float(self.capacidad), self.reloj()))
        return int(min(self.capacidad, fichas + (self.reloj() - antes) * self.recarga_por_s))

    def espera(self, clave: Hashable) -> int:
        """Segundos hasta la próxima ficha, sin gastar ninguna (0 si ya hay una)."""
        fichas, antes = self._cubetas.get(clave, (float(self.capacidad), self.reloj()))
        fichas += (self.reloj() - antes) * self.recarga_por_s
        return 0 if fichas >= 1 else math.ceil((1 - fichas) / self.recarga_por_s)

    def tamano(self) -> int:
        return len(self._cubetas)

    def olvidar(self, clave: Hashable) -> None:
        self._cubetas.pop(clave, None)

    def descartar_llenas(self) -> None:
        """Quita las cubetas que ya se rellenaron: equivalen a no tener registro."""
        for clave in [c for c in self._cubetas if self.consultar(c) >= self.capacidad]:
            del self._cubetas[clave]


class LimiteIntentos:
    """Frena a quien prueba contraseñas: tras `intentos` fallos seguidos hay que esperar un minuto por cada uno más.

    La cuenta es por correo y no por dirección IP, porque con un túnel todas las visitas llegan desde 127.0.0.1.
    """

    def __init__(self, intentos: int = 5, por_minuto: int = 1, reloj: Callable[[], float] = time.monotonic,
                 maximo_correos: int = 10_000):
        self.maximo_correos = maximo_correos
        self._fallos = CubetaFichas(intentos, por_minuto, reloj)

    def espera_s(self, correo: str) -> int:
        """Segundos que faltan para poder intentar de nuevo (0 = puede intentar)."""
        return self._fallos.espera(correo)

    def fallo(self, correo: str) -> None:
        self._fallos.tomar(correo)
        if self._fallos.tamano() > self.maximo_correos:
            self._fallos.descartar_llenas()  # que probar correos inventados no llene la memoria

    def acierto(self, correo: str) -> None:
        self._fallos.olvidar(correo)
