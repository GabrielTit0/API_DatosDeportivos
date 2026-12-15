"""Interfaz común de todas las fuentes de datos (documento del proyecto, sección 9).

Cada fuente (OddsHarvester, una API con licencia, etc.) es una clase que hereda de
`Fuente` y entrega los datos ya normalizados: cuotas decimales, horas en UTC y el
origen de cada fila (fuente, hora de obtención, versión). Así el resto del sistema
nunca depende de cómo trabaja una fuente concreta.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class Origen:
    """Trazabilidad de un dato (RNF-03): de dónde vino y cuándo se obtuvo."""

    fuente: str
    version: str
    obtenido_utc: datetime
    url: str | None = None
    prototipo: bool = True


@dataclass(frozen=True)
class Cuota:
    """Una cuota decimal de una casa de apuestas para un resultado de un mercado."""

    mercado: str  # p. ej. "1x2", "over_under_2_5"
    submercado: str  # p. ej. "1X2", "Over/Under +2.5"
    periodo: str  # p. ej. "FullTime"
    casa: str  # casa de apuestas
    resultado: str  # p. ej. "1", "X", "2", "odds_over"
    decimal: float
    bloqueada: bool = False  # la casa ya no la ofrece (la fuente la muestra tachada)


@dataclass(frozen=True)
class Movimiento:
    """Un punto del historial de una cuota: qué valía en cierto momento."""

    submercado: str
    casa: str
    resultado: str
    hora_utc: datetime
    decimal: float


@dataclass
class Partido:
    """Un partido con su marcador (si ya se jugó) y todas sus cuotas."""

    liga: str
    temporada: str | None
    local: str
    visitante: str
    inicio_utc: datetime | None
    goles_local: int | None
    goles_visitante: int | None
    url: str
    origen: Origen
    cuotas: list[Cuota] = field(default_factory=list)
    historial: list[Movimiento] = field(default_factory=list)

    @property
    def jugado(self) -> bool:
        return self.goles_local is not None and self.goles_visitante is not None


class Fuente(ABC):
    """Lo que toda fuente debe saber hacer."""

    nombre: str = "fuente"
    prototipo: bool = True

    @abstractmethod
    async def proximos_partidos(self, liga: str, mercados: list[str] | None = None) -> list[Partido]:
        """Partidos que aún no empiezan, con sus cuotas."""

    @abstractmethod
    async def resultados(
        self, liga: str, temporada: str = "current", mercados: list[str] | None = None, limite: int | None = None
    ) -> list[Partido]:
        """Partidos ya jugados de una temporada, con marcador y cuotas de cierre."""
