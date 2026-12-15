"""Formas de las respuestas JSON (Pydantic). FastAPI las usa para validar y para la documentación /docs.

Los nombres de los campos siguen el ejemplo de la secc. 8.3 del documento; el formato de error,
la secc. 8.1 (codigo, mensaje, detalle).
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class Error(BaseModel):
    codigo: str = Field(examples=["no_encontrado"])
    mensaje: str = Field(examples=["No existe el partido 999"])
    detalle: Any = None


class Provenance(BaseModel):
    source: str = Field(description="Sitio de donde vienen los datos", examples=["oddsportal"])
    prototype_only: bool = Field(description="True si la fuente solo sirve para el prototipo (sin licencia)")
    collector_version: str = Field(examples=["oddsharvester-0.20.0"])
    run_id: int = Field(description="Ejecución del recolector (collector_runs)")
    obtained_at: str = Field(description="Hora UTC en que se obtuvo el dato")


class League(BaseModel):
    id: str = Field(examples=["peru-liga-1"])
    name: str
    country: str
    level: int
    current_season: str | None
    matches: int


class Team(BaseModel):
    id: int
    name: str
    country: str | None = None


class TeamMatch(Team):
    match: str = Field(description="exacta, prefijo o aproximada (árbol BK)")
    distance: int = Field(description="Ediciones de distancia (0 si no es aproximada)")


class Match(BaseModel):
    id: int
    league_id: str
    season: str | None
    home: Team
    away: Team
    kickoff_utc: str | None
    status: str = Field(description="NS = sin empezar, FT = terminado")
    score: dict[str, int] | None
    url: str
    provenance: Provenance


class MarketInfo(BaseModel):
    key: str = Field(examples=["1x2"])
    name: str = Field(examples=["1X2"])
    period: str
    status: str


class MatchDetail(Match):
    markets: list[MarketInfo]


class MatchPage(BaseModel):
    items: list[Match]
    next_cursor: str | None = Field(description="Pásalo como ?cursor= para la página siguiente; null si no hay más")


class BestOdd(BaseModel):
    odds: float
    bookmaker: str


class BookmakerOdds(BaseModel):
    name: str
    odds: dict[str, float]
    blocked: list[str] = Field(description="Resultados que la casa ya no ofrece")
    margin: float | None = Field(description="Σ 1/cuota − 1; null si la casa no ofrece todos los resultados")
    observed_at: str


class Arbitrage(BaseModel):
    sum_inverse: float | None = Field(description="Σ 1/mejor cuota; menor que 1 significa arbitraje")
    exists: bool


class MatchOdds(BaseModel):
    match_id: int
    market: str
    period: str
    status: str
    best: dict[str, BestOdd]
    implied_probability: dict[str, float] = Field(description="De las mejores cuotas, sin margen")
    bookmakers: list[BookmakerOdds]
    arbitrage: Arbitrage
    provenance: Provenance


class OddsPoint(BaseModel):
    bookmaker: str
    outcome: str
    odds: float
    blocked: bool
    observed_at: str


class OddsHistory(BaseModel):
    match_id: int
    market: str
    points: list[OddsPoint]


class Source(BaseModel):
    name: str
    site: str
    usage: str = Field(description="produccion o prototipo")
    last_run: dict[str, Any] | None


class Usage(BaseModel):
    key_name: str
    plan: str
    limit_per_minute: int
    remaining: int
    total_requests: int
    last_used: str | None
