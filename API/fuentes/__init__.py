"""Fábrica de fuentes: nombre en la configuración -> clase (búsqueda O(1) en una tabla hash)."""

from .base import Cuota, Fuente, Movimiento, Origen, Partido
from .oddsharvester_fuente import OddsHarvesterFuente

FUENTES: dict[str, type[Fuente]] = {
    "oddsharvester": OddsHarvesterFuente,  # prototipo
}


def crear_fuente(nombre: str, **cfg) -> Fuente:
    return FUENTES[nombre](**cfg)


__all__ = ["FUENTES", "Cuota", "Fuente", "Movimiento", "OddsHarvesterFuente", "Origen", "Partido", "crear_fuente"]
