"""Cálculos sobre cuotas ya normalizadas (motor de valor, EdA 11.3).

Todo se hace con tablas hash (dict) en una sola pasada sobre las cuotas: O(n).
"""

from __future__ import annotations

from collections import defaultdict

from API.fuentes import Partido


def mejores_cuotas(partido: Partido, submercado: str | None = None) -> dict[tuple[str, str], tuple[float, str]]:
    """(submercado, resultado) -> (mejor cuota, casa que la ofrece). Ignora cuotas bloqueadas."""
    mejor: dict[tuple[str, str], tuple[float, str]] = {}
    for c in partido.cuotas:
        if c.bloqueada or (submercado and c.submercado != submercado):
            continue
        clave = (c.submercado, c.resultado)
        if clave not in mejor or c.decimal > mejor[clave][0]:
            mejor[clave] = (c.decimal, c.casa)
    return mejor


def cuotas_por_casa(partido: Partido, submercado: str) -> dict[str, dict[str, float]]:
    """casa -> {resultado: cuota} de un submercado, sin cuotas bloqueadas."""
    tabla: dict[str, dict[str, float]] = defaultdict(dict)
    for c in partido.cuotas:
        if c.submercado == submercado and not c.bloqueada:
            tabla[c.casa][c.resultado] = c.decimal
    return dict(tabla)


def margen(cuotas: dict[str, float]) -> float:
    """Margen de la casa: suma de probabilidades implícitas menos 1 (0.05 = 5 %)."""
    return sum(1 / c for c in cuotas.values()) - 1


def probabilidades(cuotas: dict[str, float]) -> dict[str, float]:
    """Probabilidad implícita de cada resultado, quitando el margen (normalización proporcional)."""
    inversas = {r: 1 / c for r, c in cuotas.items()}
    total = sum(inversas.values())
    return {r: v / total for r, v in inversas.items()}


def margen_promedio_por_casa(partidos: list[Partido], submercado: str = "1X2", resultados: int = 3) -> dict[str, float]:
    """casa -> margen promedio en los partidos donde ofreció todos los resultados del submercado."""
    suma: dict[str, float] = defaultdict(float)
    cuenta: dict[str, int] = defaultdict(int)
    for p in partidos:
        for casa, cuotas in cuotas_por_casa(p, submercado).items():
            if len(cuotas) == resultados:
                suma[casa] += margen(cuotas)
                cuenta[casa] += 1
    return dict(sorted(((c, suma[c] / cuenta[c]) for c in suma), key=lambda x: x[1]))


def acierto_del_favorito(partidos: list[Partido]) -> tuple[int, int]:
    """(veces que ganó el resultado con la cuota promedio más baja, partidos evaluados) en 1X2."""
    aciertos = evaluados = 0
    for p in partidos:
        if not p.jugado:
            continue
        por_resultado: dict[str, list[float]] = defaultdict(list)
        for c in p.cuotas:
            if c.submercado == "1X2":
                por_resultado[c.resultado].append(c.decimal)
        if len(por_resultado) != 3:
            continue
        favorito = min(por_resultado, key=lambda r: sum(por_resultado[r]) / len(por_resultado[r]))
        real = "1" if p.goles_local > p.goles_visitante else "2" if p.goles_local < p.goles_visitante else "X"
        evaluados += 1
        aciertos += favorito == real
    return aciertos, evaluados


def series_historial(partido: Partido, submercado: str, resultado: str) -> dict[str, list[tuple]]:
    """casa -> [(hora_utc, cuota), ...] ordenado en el tiempo, para graficar."""
    series: dict[str, list[tuple]] = defaultdict(list)
    for m in partido.historial:
        if m.submercado == submercado and m.resultado == resultado:
            series[m.casa].append((m.hora_utc, m.decimal))
    return {casa: sorted(puntos) for casa, puntos in series.items()}
