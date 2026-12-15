"""Mejor cuota incremental, arbitraje, probabilidades (proporcional y Shin) y criterio de Kelly.

Documento del proyecto, secc. 9.3 y 10 (EdA 5.3, 8.1, 8.2, 11.3 y 11.4).
"""

from __future__ import annotations

import math
from dataclasses import dataclass


class MejoresCuotas:
    """Mejor cuota de cada resultado de UN mercado, actualizada cambio por cambio.

    Guarda la cuota vigente de cada casa (tabla hash casa:resultado -> cuota) y un arreglo
    con el máximo de cada resultado. Un cambio cuesta O(1); solo si baja la cuota que era
    la mejor hay que buscar el nuevo máximo entre las b casas: O(b).
    La versión ingenua recalcula todos los máximos en cada cambio: O(r·b).
    """

    def __init__(self) -> None:
        self.vigentes: dict[str, dict[str, float]] = {}  # resultado -> {casa: cuota}
        self.mejor: dict[str, tuple[float, str]] = {}  # resultado -> (cuota, casa)
        self.recalculos = 0  # cuántas veces hizo falta el caso O(b), para el informe

    def actualizar(self, casa: str, resultado: str, cuota: float | None) -> None:
        """Registra la cuota nueva de una casa. `None` significa que la casa la retiró (bloqueada)."""
        casas = self.vigentes.setdefault(resultado, {})
        if cuota is None:
            casas.pop(casa, None)
        else:
            casas[casa] = cuota
        actual = self.mejor.get(resultado)
        if cuota is not None and (actual is None or cuota > actual[0]):
            self.mejor[resultado] = (cuota, casa)  # sube o empata: O(1)
        elif actual is not None and actual[1] == casa:  # bajó (o se retiró) la que era la mejor: O(b)
            self.recalculos += 1
            if casas:
                c, mejor_casa = max((c, k) for k, c in casas.items())
                self.mejor[resultado] = (c, mejor_casa)
            else:
                del self.mejor[resultado]

    def cuotas(self) -> dict[str, float]:
        return {r: c for r, (c, _) in self.mejor.items()}


def mejores_ingenuo(vigentes: dict[str, dict[str, float]]) -> dict[str, tuple[float, str]]:
    """Versión ingenua para el experimento: recorre todas las casas de todos los resultados."""
    return {r: max((c, k) for k, c in casas.items()) for r, casas in vigentes.items() if casas}


@dataclass
class Arbitraje:
    suma_inversas: float  # S = Σ 1/c_máx
    existe: bool  # S < 1
    reparto: dict[str, float]  # fracción del monto total a apostar en cada resultado
    ganancia: float  # ganancia segura por unidad apostada: 1/S − 1


def arbitraje(mejores: dict[str, float]) -> Arbitraje:
    """Ecuación (2) del EdA: apostar a cada resultado en proporción a 1/c asegura el mismo retorno 1/S. O(r)."""
    s = sum(1 / c for c in mejores.values())
    return Arbitraje(s, s < 1, {r: (1 / c) / s for r, c in mejores.items()}, 1 / s - 1)


def proporcional(cuotas: dict[str, float]) -> dict[str, float]:
    """Probabilidad implícita quitando el margen en proporción a 1/c."""
    inversas = {r: 1 / c for r, c in cuotas.items()}
    total = sum(inversas.values())
    return {r: v / total for r, v in inversas.items()}


def shin(cuotas: dict[str, float], tolerancia: float = 1e-12) -> tuple[dict[str, float], float]:
    """Método de Shin (1993): supone una fracción z de apostadores con información privilegiada.

    p_i = (sqrt(z² + 4(1−z)·π_i²/Σπ) − z) / (2(1−z)), con π_i = 1/c_i.
    z se busca con bisección para que Σ p_i = 1. A diferencia del método proporcional,
    quita más margen a los resultados poco probables (sesgo del favorito y el batacazo).
    Devuelve (probabilidades, z).
    """
    pi = {r: 1 / c for r, c in cuotas.items()}
    total = sum(pi.values())
    if total <= 1:  # sin margen (o arbitraje): no hay nada que quitar
        return {r: v / total for r, v in pi.items()}, 0.0

    def probs(z: float) -> dict[str, float]:
        return {r: (math.sqrt(z * z + 4 * (1 - z) * v * v / total) - z) / (2 * (1 - z)) for r, v in pi.items()}

    bajo, alto = 0.0, 0.999
    while alto - bajo > tolerancia:
        z = (bajo + alto) / 2
        if sum(probs(z).values()) > 1:
            bajo = z
        else:
            alto = z
    z = (bajo + alto) / 2
    return probs(z), z


def valor_esperado(p: float, cuota: float) -> float:
    """Ganancia esperada por unidad apostada: p·c − 1 (> 0 es una apuesta de valor, +EV)."""
    return p * cuota - 1


def kelly(p: float, cuota: float) -> float:
    """Fracción del saldo que maximiza el crecimiento: f* = (p·c − 1)/(c − 1). Solo informativa; 0 si no hay valor."""
    return max(0.0, (p * cuota - 1) / (cuota - 1))
