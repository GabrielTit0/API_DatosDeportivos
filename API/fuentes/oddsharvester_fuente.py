"""Adaptador de OddsHarvester (fuente de prototipo, scrapea OddsPortal).

No usa la terminal: importa OddsHarvester como un módulo de Python y llama a sus
funciones (`run_scraper`, `run_search`, `run_teams`, `run_match_community`). El
código de OddsHarvester está en la carpeta `OddsHarvester/` de este proyecto,
instalado en modo editable, así que cualquier cambio que se le haga allí se usa
aquí de inmediato.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import oddsharvester
from oddsharvester.core.community.match_community_scraper import run_match_community
from oddsharvester.core.scraper_app import run_scraper
from oddsharvester.core.search.search_scraper import run_search
from oddsharvester.core.team.team_scraper import run_teams

from .base import Cuota, Fuente, Movimiento, Origen, Partido

# Claves de una fila de mercado que no son resultados.
_CLAVES_NO_RESULTADO = {"bookmaker_name", "period", "submarket_name", "odds_history_data", "blocked_outcomes"}

# Desde Perú, oddsportal.com redirige a su espejo regional y pierde la ruta en las páginas
# de búsqueda, equipo y comunidad. Por eso esas consultas van directo al espejo.
ESPEJO_PERU = "https://www.cuotasahora.com"
ZONA_PERU = "America/Lima"


def a_decimal(valor: Any) -> float | None:
    """Convierte una cuota a decimal (ecuación 1 del EdA 5.3).

    Acepta decimal ("2.40"), fraccional ("7/5") y americana ("+140", "-250").
    Devuelve None si la fuente no dio cuota (celda vacía o "-").
    """
    if valor is None:
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor).strip()
    if texto in {"", "-"}:
        return None
    if "/" in texto:  # fraccional: 7/5 -> 1 + 7/5
        return round(1 + float(Fraction(texto)), 3)
    if texto.startswith(("+", "-")):  # americana
        n = float(texto)
        return round(1 + (n / 100 if n > 0 else 100 / -n), 3)
    return float(texto)


def a_utc(texto: str | None, zona: str = "UTC") -> datetime | None:
    """Fecha de OddsHarvester -> datetime en UTC.

    Acepta '2026-11-29 20:00:00 UTC' y la hora local ISO sin zona del historial
    ('2026-12-08T17:56:00'), que se interpreta en `zona`.
    """
    if not texto:
        return None
    if texto.endswith(" UTC"):
        return datetime.strptime(texto[:-4], "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)
    fecha = datetime.fromisoformat(texto)
    if fecha.tzinfo is None:
        fecha = fecha.replace(tzinfo=ZoneInfo(zona))
    return fecha.astimezone(UTC)


def _a_int(valor: Any) -> int | None:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


class OddsHarvesterFuente(Fuente):
    nombre = "oddsharvester"
    prototipo = True

    def __init__(
        self,
        carpeta_crudos: str | Path | None = "datos/crudos",
        headless: bool = True,
        zona: str = ZONA_PERU,
        espejo: str = ESPEJO_PERU,
        **opciones: Any,
    ):
        """
        carpeta_crudos: dónde guardar la respuesta original de cada consulta (RF-04). None para no guardar.
        zona: zona horaria del navegador; las horas locales que da la página se pasan a UTC con ella.
        espejo: sitio regional para búsqueda, equipos y comunidad.
        opciones: cualquier otro parámetro de `run_scraper` (proxy_url, request_delay, concurrency_tasks...).
        """
        self.carpeta_crudos = Path(carpeta_crudos) if carpeta_crudos else None
        self.headless = headless
        self.zona = zona
        self.espejo = espejo
        self.opciones = opciones
        # Respuestas originales de esta instancia, para que el recolector las guarde en raw_payloads.
        self.crudos: list[dict[str, Any]] = []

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
            crudos = await self._detalle(enlaces[:limite], temporada=temporada, mercados=mercados)
        return [self._a_partido(m, liga) for m in crudos]

    # ----------------------------------------------------------- extras de OddsHarvester
    async def enlaces(self, liga: str, temporada: str = "current") -> list[str]:
        """Solo la lista de enlaces de partidos de una temporada (fase de listado, rápida)."""
        filas = await self._ejecutar(
            "scrape_historic", leagues=[liga], seasons=[temporada], links_only=True, guardar=False
        )
        return [f["match_link"] for f in filas]

    async def partido(
        self, enlace: str, liga: str, mercados: list[str] | None = None, historial: bool = False
    ) -> Partido | None:
        """Un partido concreto. Con `historial=True` trae también cómo se movió cada cuota."""
        crudos = await self._detalle([enlace], mercados=mercados, historial=historial)
        return self._a_partido(crudos[0], liga) if crudos else None

    async def buscar_equipos(self, nombre: str) -> list[dict[str, Any]]:
        """Equipos de fútbol cuyo nombre coincide, el más relevante primero."""
        return await run_search(query=nombre, sport="football", **self._navegador())

    async def partidos_de_equipo(self, team_id: str, paginas: int = 1) -> list[dict[str, Any]]:
        """Próximos partidos y últimos resultados de un equipo (20 por página), con hora en UTC."""
        return await run_search(team_id=team_id, max_pages=paginas, **self._navegador())

    async def ficha_equipo(self, team_id: str) -> dict[str, Any] | None:
        """Ficha del equipo: nombre completo, estadio, DT, forma y promedios de goles."""
        resultado = await run_teams([team_id], **self._navegador())
        return resultado.success[0] if resultado.success else None

    async def resultados_temporada(
        self, liga: str, equipo_inicial: str, ruta_liga: str = "/peru/liga-1/", anio: int = 2026, paginas: int = 3
    ) -> list[Partido]:
        """Todos los resultados de la temporada, sin cuotas, recorriendo los equipos en anchura (BFS).

        La búsqueda de un equipo da sus últimos partidos con marcador y los ids de los rivales; cada rival
        nuevo de la misma liga entra a la cola. Así no hace falta conocer la lista de equipos de antemano.
        Es mucho más rápido que abrir cada partido: 20 resultados por página.
        """
        from collections import deque

        vistos, cola = {equipo_inicial}, deque([equipo_inicial])
        partidos: dict[str, Partido] = {}
        while cola:
            filas = await self.partidos_de_equipo(cola.popleft(), paginas)
            self._guardar_crudo("search_team", {"liga": liga}, filas)
            for f in filas:
                if ruta_liga not in (f.get("league_url") or "") or not (f.get("kickoff_utc") or "").startswith(str(anio)):
                    continue
                for rival in (f.get("home_team_id"), f.get("away_team_id")):
                    if rival and rival not in vistos:
                        vistos.add(rival)
                        cola.append(rival)
                if f.get("home_score") in (None, "") or f.get("tab") != "results":
                    continue
                crudo = {
                    "scraped_date": None, "match_date": f["kickoff_utc"], "season": "current",
                    "match_link": f["match_link"], "home_team": f["home_team"], "away_team": f["away_team"],
                    "home_score": f["home_score"], "away_score": f["away_score"],
                }
                partido = self._a_partido(crudo, liga)
                partidos[partido.url.split("#")[-1]] = partido
        return sorted(partidos.values(), key=lambda p: p.inicio_utc or datetime.min.replace(tzinfo=UTC))

    async def comunidad(self, enlace: str) -> dict[str, Any]:
        """Votos de los usuarios de OddsPortal para cada resultado de un partido."""
        return await run_match_community(enlace, **self._navegador())

    # ----------------------------------------------------------- internos
    def _navegador(self) -> dict[str, Any]:
        return {
            "headless": self.headless,
            "base_url": self.espejo,
            "browser_locale_timezone": "es-PE",
            "browser_timezone_id": self.zona,
        }

    async def _detalle(
        self,
        enlaces: list[str],
        temporada: str | None = None,
        mercados: list[str] | None = None,
        historial: bool = False,
    ) -> list[dict[str, Any]]:
        if not enlaces:
            return []
        return await self._ejecutar(
            "scrape_historic",
            match_links=enlaces,
            seasons=[temporada] if temporada else None,
            markets=mercados,
            scrape_odds_history=historial,
        )

    async def _ejecutar(self, comando: str, guardar: bool = True, **parametros: Any) -> list[dict[str, Any]]:
        parametros = {k: v for k, v in parametros.items() if v is not None}
        resultado = await run_scraper(
            comando,
            sport="football",
            headless=self.headless,
            browser_timezone_id=self.zona,
            **self.opciones,
            **parametros,
        )
        if resultado is None:
            raise RuntimeError(f"OddsHarvester no pudo completar '{comando}' (revisa el log).")
        if guardar:
            self._guardar_crudo(comando, parametros, resultado.success)
        return resultado.success

    def _guardar_crudo(self, comando: str, parametros: dict[str, Any], filas: list[dict[str, Any]]) -> None:
        ahora = datetime.now(UTC)
        contenido = {
            "fuente": self.nombre,
            "version": oddsharvester.__version__,
            "comando": comando,
            "obtenido_utc": ahora.isoformat(),
            "parametros": parametros,
            "filas": filas,
        }
        self.crudos.append(contenido)
        if self.carpeta_crudos is not None:
            self.carpeta_crudos.mkdir(parents=True, exist_ok=True)
            archivo = self.carpeta_crudos / f"{ahora:%Y%m%dT%H%M%S%fZ}_{comando}.json"
            archivo.write_text(json.dumps(contenido, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    def desde_crudo(self, crudo: dict[str, Any], liga: str) -> Partido:
        """Rehace un Partido desde una fila guardada (para reprocesar sin internet, RF-04)."""
        return self._a_partido(crudo, liga)

    def _a_partido(self, crudo: dict[str, Any], liga: str) -> Partido:
        origen = Origen(
            fuente=self.nombre,
            version=oddsharvester.__version__,
            obtenido_utc=a_utc(crudo.get("scraped_date")) or datetime.now(UTC),
            url=crudo.get("match_link"),
            prototipo=self.prototipo,
        )
        cuotas, historial = self._cuotas(crudo)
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
            cuotas=cuotas,
            historial=historial,
        )

    def _cuotas(self, crudo: dict[str, Any]) -> tuple[list[Cuota], list[Movimiento]]:
        cuotas: list[Cuota] = []
        historial: list[Movimiento] = []
        for clave, filas in crudo.items():
            if not clave.endswith("_market") or not isinstance(filas, list):
                continue
            mercado = clave.removesuffix("_market")
            for fila in filas:
                submercado = fila.get("submarket_name", mercado)
                casa = fila.get("bookmaker_name", "")
                bloqueados = set(fila.get("blocked_outcomes") or [])
                resultados = [r for r in fila if r not in _CLAVES_NO_RESULTADO and not isinstance(fila[r], (list, dict))]
                for resultado in resultados:
                    decimal = a_decimal(fila[resultado])
                    if decimal is not None:
                        cuotas.append(
                            Cuota(mercado, submercado, fila.get("period", ""), casa, resultado, decimal,
                                  bloqueada=resultado in bloqueados)
                        )
                # odds_history_data trae un bloque por resultado, en el mismo orden de las columnas.
                for resultado, bloque in zip(resultados, fila.get("odds_history_data") or [], strict=False):
                    for punto in bloque.get("odds_history") or []:
                        hora, valor = a_utc(punto.get("timestamp"), self.zona), a_decimal(punto.get("odds"))
                        if hora is not None and valor is not None:
                            historial.append(Movimiento(submercado, casa, resultado, hora, valor))
        return cuotas, historial
