"""Qué resultado ganó en cada mercado, según el marcador final."""

from __future__ import annotations


def ganador(clave: str, goles_local: int | None, goles_visita: int | None) -> str | None:
    if goles_local is None or goles_visita is None:
        return None
    if clave == "1x2":
        return "1" if goles_local > goles_visita else "2" if goles_visita > goles_local else "X"
    if clave == "over_under_2_5":
        return "odds_over" if goles_local + goles_visita > 2.5 else "odds_under"
    if clave == "btts":
        return "btts_yes" if goles_local > 0 and goles_visita > 0 else "btts_no"
    return None
