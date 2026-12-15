"""Alertas de movimiento de cuotas (documento, secc. 9.3 y 10; EdA 8.3 y 11.5).

Para cada cuota (casa, resultado) se mira una ventana de los últimos Δ minutos. Hay alerta si
(máx − mín) / mín dentro de la ventana supera un umbral. Valores iniciales: Δ = 10 min, 8 %.

El máximo y el mínimo de la ventana se mantienen con dos colas dobles monótonas:
- la de máximos guarda valores decrecientes; al llegar uno nuevo se sacan por detrás los menores,
- la de mínimos guarda valores crecientes; se sacan por detrás los mayores,
- por delante salen los que ya quedaron fuera de la ventana.
Cada valor entra y sale una sola vez de cada cola, así que cada cambio cuesta O(1) amortizado.
La versión ingenua recorre toda la ventana en cada cambio: O(w).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta


class VentanaMonotona:
    def __init__(self, duracion: timedelta):
        self.duracion = duracion
        self.maximos: deque[tuple[datetime, float]] = deque()
        self.minimos: deque[tuple[datetime, float]] = deque()
        self.operaciones = 0  # entradas + salidas de las colas, para el informe

    def agregar(self, hora: datetime, valor: float) -> tuple[float, float]:
        """Agrega un valor y devuelve (máximo, mínimo) de la ventana que termina en `hora`."""
        while self.maximos and self.maximos[-1][1] <= valor:
            self.maximos.pop()
            self.operaciones += 1
        while self.minimos and self.minimos[-1][1] >= valor:
            self.minimos.pop()
            self.operaciones += 1
        self.maximos.append((hora, valor))
        self.minimos.append((hora, valor))
        self.operaciones += 2
        limite = hora - self.duracion
        while self.maximos[0][0] < limite:
            self.maximos.popleft()
            self.operaciones += 1
        while self.minimos[0][0] < limite:
            self.minimos.popleft()
            self.operaciones += 1
        return self.maximos[0][1], self.minimos[0][1]

    @property
    def direccion(self) -> str:
        """"sube" si el máximo de la ventana llegó después que el mínimo; si no, "baja"."""
        return "sube" if self.maximos[0][0] > self.minimos[0][0] else "baja"


class VentanaIngenua:
    """Para el experimento: guarda todos los valores y recorre la ventana completa en cada cambio."""

    def __init__(self, duracion: timedelta):
        self.duracion = duracion
        self.valores: deque[tuple[datetime, float]] = deque()
        self.operaciones = 0

    def agregar(self, hora: datetime, valor: float) -> tuple[float, float]:
        self.valores.append((hora, valor))
        while self.valores[0][0] < hora - self.duracion:
            self.valores.popleft()
        self.operaciones += len(self.valores)
        return max(v for _, v in self.valores), min(v for _, v in self.valores)


@dataclass
class Alerta:
    casa: str
    resultado: str
    inicio: datetime  # cuando el movimiento superó el umbral
    fin: datetime  # último momento en que lo seguía superando
    variacion: float  # mayor (máx − mín)/mín visto durante la alerta
    desde: float  # mínimo de la ventana en ese momento
    hasta: float  # máximo de la ventana en ese momento
    direccion: str  # "sube" o "baja"


class DetectorMovimientos:
    """Una ventana por (casa, resultado) en una tabla hash; una alerta abierta mientras se supera el umbral."""

    def __init__(self, minutos: float = 10, umbral: float = 0.08):
        self.duracion = timedelta(minutes=minutos)
        self.umbral = umbral
        self.ventanas: dict[tuple[str, str], VentanaMonotona] = {}
        self.abiertas: dict[tuple[str, str], Alerta] = {}
        self.cerradas: list[Alerta] = []

    def cambio(self, casa: str, resultado: str, hora: datetime, cuota: float) -> Alerta | None:
        """Procesa un cambio de cuota; devuelve la alerta si este cambio la abrió."""
        clave = (casa, resultado)
        ventana = self.ventanas.setdefault(clave, VentanaMonotona(self.duracion))
        maximo, minimo = ventana.agregar(hora, cuota)
        variacion = (maximo - minimo) / minimo
        abierta = self.abiertas.get(clave)
        if variacion > self.umbral:
            if abierta is None:
                self.abiertas[clave] = Alerta(casa, resultado, hora, hora, variacion, minimo, maximo, ventana.direccion)
                return self.abiertas[clave]
            abierta.fin = hora
            if variacion > abierta.variacion:
                abierta.variacion, abierta.desde, abierta.hasta = variacion, minimo, maximo
                abierta.direccion = ventana.direccion
        elif abierta is not None:
            abierta.fin = hora
            self.cerradas.append(self.abiertas.pop(clave))
        return None

    def todas(self) -> list[Alerta]:
        return self.cerradas + list(self.abiertas.values())
