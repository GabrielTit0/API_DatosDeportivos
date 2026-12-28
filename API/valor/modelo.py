"""Modelo de goles de Poisson con la corrección de Dixon y Coles (1997). Documento, secc. 9.3 (EdA 8.1).

Goles del local    ~ Poisson(λ), λ = exp(μ + v + a_local + d_visitante)
Goles del visitante ~ Poisson(γ), γ = exp(μ + a_visitante + d_local)

a = ataque de cada equipo, d = defensa (más negativo = defiende mejor), v = ventaja de local.
Las a suman 0 y las d suman 0 para que el modelo tenga una sola solución.
Dixon y Coles multiplican la probabilidad de 0-0, 1-0, 0-1 y 1-1 por τ(ρ), porque en el fútbol esos
marcadores no son independientes; y dan más peso a los partidos recientes con exp(−ξ·días).
Los parámetros se ajustan por máxima verosimilitud (scipy, L-BFGS-B).
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
from scipy.optimize import minimize
from scipy.stats import poisson

MAX_GOLES = 10  # la matriz de marcadores va de 0-0 a 10-10
MIN_PARTIDOS_EQUIPO = 10  # con menos partidos de un equipo (p. ej. recién ascendido) no se dan señales de valor


@dataclass
class Resultado:
    local: str
    visitante: str
    goles_local: int
    goles_visitante: int
    fecha: datetime


def _tau(x: np.ndarray, y: np.ndarray, lam: np.ndarray, gam: np.ndarray, rho: float) -> np.ndarray:
    t = np.ones_like(lam)
    t = np.where((x == 0) & (y == 0), 1 - lam * gam * rho, t)
    t = np.where((x == 0) & (y == 1), 1 + lam * rho, t)
    t = np.where((x == 1) & (y == 0), 1 + gam * rho, t)
    t = np.where((x == 1) & (y == 1), 1 - rho, t)
    return t


@dataclass
class ModeloDixonColes:
    equipos: list[str] = field(default_factory=list)
    ataque: dict[str, float] = field(default_factory=dict)
    defensa: dict[str, float] = field(default_factory=dict)
    mu: float = 0.0
    ventaja_local: float = 0.0
    rho: float = 0.0
    partidos: int = 0
    log_verosimilitud: float = 0.0
    partidos_equipo: dict[str, int] = field(default_factory=dict)

    @classmethod
    def ajustar(cls, resultados: list[Resultado], xi: float = 0.0019, hoy: datetime | None = None) -> ModeloDixonColes:
        """Ajusta el modelo. ξ = 0.0019 por día da a un partido de hace un año la mitad del peso."""
        equipos = sorted({r.local for r in resultados} | {r.visitante for r in resultados})
        if len(equipos) < 3 or len(resultados) < len(equipos):
            raise ValueError(f"muy pocos datos para ajustar: {len(resultados)} partidos, {len(equipos)} equipos")
        indice = {e: i for i, e in enumerate(equipos)}  # tabla hash equipo -> posición en el vector
        n = len(equipos)
        loc = np.array([indice[r.local] for r in resultados])
        vis = np.array([indice[r.visitante] for r in resultados])
        x = np.array([r.goles_local for r in resultados])
        y = np.array([r.goles_visitante for r in resultados])
        hoy = hoy or max(r.fecha for r in resultados)
        peso = np.exp(-xi * np.array([(hoy - r.fecha).total_seconds() / 86400 for r in resultados]))

        def desempacar(t: np.ndarray):
            a = np.append(t[: n - 1], -t[: n - 1].sum())  # la última es menos la suma de las demás
            d = np.append(t[n - 1 : 2 * n - 2], -t[n - 1 : 2 * n - 2].sum())
            return a, d, t[-3], t[-2], t[-1]

        def menos_log_v(t: np.ndarray) -> float:
            a, d, mu, v, rho = desempacar(t)
            lam = np.exp(mu + v + a[loc] + d[vis])
            gam = np.exp(mu + a[vis] + d[loc])
            tau = np.clip(_tau(x, y, lam, gam, rho), 1e-10, None)
            lv = np.log(tau) + poisson.logpmf(x, lam) + poisson.logpmf(y, gam)
            return -float(np.sum(peso * lv))

        inicio = np.concatenate([np.zeros(2 * n - 2), [math.log(max(np.mean(np.r_[x, y]), 0.1)), 0.2, -0.05]])
        limites = [(-3, 3)] * (2 * n - 2) + [(-3, 3), (-1, 1), (-0.3, 0.3)]
        sol = minimize(menos_log_v, inicio, method="L-BFGS-B", bounds=limites)
        a, d, mu, v, rho = desempacar(sol.x)
        return cls(
            equipos=equipos,
            ataque=dict(zip(equipos, a.tolist())),
            defensa=dict(zip(equipos, d.tolist())),
            mu=float(mu), ventaja_local=float(v), rho=float(rho),
            partidos=len(resultados), log_verosimilitud=-float(sol.fun),
            partidos_equipo=dict(Counter(e for r in resultados for e in (r.local, r.visitante))),
        )

    def goles_esperados(self, local: str, visitante: str) -> tuple[float, float]:
        lam = math.exp(self.mu + self.ventaja_local + self.ataque[local] + self.defensa[visitante])
        gam = math.exp(self.mu + self.ataque[visitante] + self.defensa[local])
        return lam, gam

    def marcadores(self, local: str, visitante: str) -> np.ndarray:
        """Matriz P[i][j] = probabilidad de que termine i-j (local-visitante)."""
        lam, gam = self.goles_esperados(local, visitante)
        g = np.arange(MAX_GOLES + 1)
        m = np.outer(poisson.pmf(g, lam), poisson.pmf(g, gam))
        m[0, 0] *= 1 - lam * gam * self.rho
        m[0, 1] *= 1 + lam * self.rho
        m[1, 0] *= 1 + gam * self.rho
        m[1, 1] *= 1 - self.rho
        return m / m.sum()

    def probabilidades(self, local: str, visitante: str) -> dict[str, dict[str, float]]:
        """Probabilidades del modelo con las mismas claves que usan los mercados de la base."""
        m = self.marcadores(local, visitante)
        total = np.add.outer(np.arange(MAX_GOLES + 1), np.arange(MAX_GOLES + 1))
        mas = float(m[total > 2.5].sum())
        ambos = float(m[1:, 1:].sum())
        return {
            "1x2": {"1": float(np.tril(m, -1).sum()), "X": float(np.trace(m)), "2": float(np.triu(m, 1).sum())},
            "over_under_2_5": {"odds_over": mas, "odds_under": 1 - mas},
            "btts": {"btts_yes": ambos, "btts_no": 1 - ambos},
        }

    def marcador_probable(self, local: str, visitante: str) -> tuple[int, int, float]:
        m = self.marcadores(local, visitante)
        i, j = np.unravel_index(int(m.argmax()), m.shape)
        return int(i), int(j), float(m[i, j])

    def conoce(self, *equipos: str) -> bool:
        return all(e in self.ataque for e in equipos)

    def confiable(self, *equipos: str) -> bool:
        """El modelo vio suficientes partidos de cada equipo como para comparar su probabilidad con el mercado."""
        return all(self.partidos_equipo.get(e, 0) >= MIN_PARTIDOS_EQUIPO for e in equipos)
