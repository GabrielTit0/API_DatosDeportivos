"""Adaptador de OddsHarvester (fuente de prototipo, scrapea OddsPortal).

No usa la terminal: importa OddsHarvester como un módulo de Python y llama a
`run_scraper()`. El código de OddsHarvester está en la carpeta `OddsHarvester/`
de este proyecto, instalado en modo editable, así que cualquier cambio que se le
haga allí se usa aquí de inmediato.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any

import oddsharvester
from oddsharvester.core.scraper_app import run_scraper

from .base import Cuota, Fuente, Origen, Partido

# Claves de una fila de mercado que no son resultados.
_CLAVES_NO_RESULTADO = {"bookmaker_name", "period", "submarket_name"}


def a_decimal(valor: Any) -> float | None:
    """Convierte una cuota a decimal (ecuación 1 del EdA 5.3).

    Acepta decimal ("2.40"), fraccional ("7/5") y americana ("+140", "-250").
    Devuelve None si la fuente no dio cuota (celda vacía o "-").
    """
    if valor is None:
        return None
    texto = str(valor).strip()
    if texto in {"", "-"}:
        return None
    if "/" in texto:  # fraccional: 7/5 -> 1 + 7/5
        return round(1 + float(Fraction(texto)), 3)
    if texto.startswith(("+", "-")):  # americana
        n = float(texto)
        return round(1 + (n / 100 if n > 0 else 100 / -n), 3)
    return float(texto)


def a_utc(texto: str | None) -> datetime | None:
    """'2026-11-29 20:00:00 UTC' -> datetime con zona UTC."""
    if not texto:
        return None
    return datetime.strptime(texto.replace(" UTC", ""), "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


def _a_int(valor: Any) -> int | None:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


class OddsHarvesterFuente(Fuente):
    nombre = "oddsharvester"
    prototipo = True

    def __init__(self, carpeta_crudos: str | Path | None = "datos/crudos", headless: bool = True, **opciones: Any):
        """
        carpeta_crudos: dónde guardar la respuesta original de cada consulta (RF-04). None para no guardar.
        opciones: cualquier otro parámetro de `run_scraper` (proxy_url, request_delay, concurrency_tasks...).
        """
        self.carpeta_crudos = Path(carpeta_crudos) if carpeta_crudos else None
        self.headless = headless
        self.opciones = opciones

    # ----------------------------------------------------------- interfaz Fuente
    async def proximos_partidos(self, liga: str, mercados: list[str] | None = None) -> list[Partido]:
        crudos = await self._ejecutar("scrape_upcoming", leagues=[liga], markets=mercados)
        return [self._a_partido(m, liga) for m in crudos]

    async def resultados(
        self, liga: str, temporada: str = "current", mercados: list[str] | None = None, limite: int | None = None
    ) -> list[Partido]:
        if limite is None:
            crudos = await self._ejecutar("scrape_historic", leagues=[liga], seasons=[temporada], markets=mercados)
        else:
            # Primero solo los enlaces (rápido) y luego el detalle de los primeros `limite` partidos.
            enlaces = await self.enlaces(liga, temporada)
            crudos = await self.partidos_por_enlace(enlaces[:limite], temporada=temporada, mercados=mercados)
        return [self._a_partido(m, liga) for m in crudos]

    # ----------------------------------------------------------- extras de OddsHarvester
    async def enlaces(self, liga: str, temporada: str = "current") -> list[str]:
        """Solo la lista de enlaces de partidos de una temporada (fase de listado)."""
        filas = await self._ejecutar(
            "scrape_historic", leagues=[liga], seasons=[temporada], links_only=True, guardar=False
        )
        return [f["match_link"] for f in filas]

    async def partidos_por_enlace(
        self,
        enlaces: list[str],
        temporada: str | None = None,
        mercados: list[str] | None = None,
        historial: bool = False,
        casa: str | None = None,
    ) -> list[dict[str, Any]]:
        """Detalle de partidos concretos. `historial=True` trae también la evolución de cada cuota."""
        if not enlaces:
            return []
        return await self._ejecutar(
            "scrape_historic",
            match_links=enlaces,
            seasons=[temporada] if temporada else None,
            markets=mercados,
            scrape_odds_history=historial,
            target_bookmaker=casa,
        )

    # ----------------------------------------------------------- internos
    async def _ejecutar(self, comando: str, guardar: bool = True, **parametros: Any) -> list[dict[str, Any]]:
        parametros = {k: v for k, v in parametros.items() if v is not None}
        resultado = await run_scraper(
            comando, sport="football", headless=self.headless, **self.opciones, **parametros
        )
        if resultado is None:
            raise RuntimeError(f"OddsHarvester no pudo completar '{comando}' (revisa el log).")
        if guardar and self.carpeta_crudos is not None:
            self._guardar_crudo(comando, parametros, resultado.success)
        return resultado.success

    def _guardar_crudo(self, comando: str, parametros: dict[str, Any], filas: list[dict[str, Any]]) -> None:
        self.carpeta_crudos.mkdir(parents=True, exist_ok=True)
        ahora = datetime.now(UTC)
        archivo = self.carpeta_crudos / f"{ahora:%Y%m%dT%H%M%SZ}_{comando}.json"
        contenido = {
            "fuente": self.nombre,
            "version": oddsharvester.__version__,
            "obtenido_utc": ahora.isoformat(),
            "parametros": parametros,
            "filas": filas,
        }
        archivo.write_text(json.dumps(contenido, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    def _a_partido(self, crudo: dict[str, Any], liga: str) -> Partido:
        origen = Origen(
            fuente=self.nombre,
            version=oddsharvester.__version__,
            obtenido_utc=a_utc(crudo.get("scraped_date")) or datetime.now(UTC),
            url=crudo.get("match_link"),
            prototipo=self.prototipo,
        )
        return Partido(
            liga=liga,
            temporada=crudo.get("season"),
            local=crudo.get("home_team", ""),
            visitante=crudo.get("away_team", ""),
            inicio_utc=a_utc(crudo.get("match_date")),
            goles_local=_a_int(crudo.get("home_score")),
            goles_visitante=_a_int(crudo.get("away_score")),
            url=crudo.get("match_link", ""),
            origen=origen,
            cuotas=list(self._cuotas(crudo)),
        )

    @staticmethod
    def _cuotas(crudo: dict[str, Any]):
        for clave, filas in crudo.items():
            if not clave.endswith("_market") or not isinstance(filas, list):
                continue
            mercado = clave.removesuffix("_market")
            for fila in filas:
                for resultado, valor in fila.items():
                    if resultado in _CLAVES_NO_RESULTADO or isinstance(valor, (list, dict)):
                        continue
                    decimal = a_decimal(valor)
                    if decimal is None:
                        continue
                    yield Cuota(
                        mercado=mercado,
                        submercado=fila.get("submarket_name", mercado),
                        periodo=fila.get("period", ""),
                        casa=fila.get("bookmaker_name", ""),
                        resultado=resultado,
                        decimal=decimal,
                    )
