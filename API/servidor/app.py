"""API REST v1 (documento del proyecto, capítulo 8), fase 3.

Levantar desde la carpeta Version5:
    .venv\\Scripts\\python -m API.servidor
Documentación interactiva: http://127.0.0.1:8000/docs
"""

# Sin "from __future__ import annotations": FastAPI necesita leer los tipos de las funciones internas
# (por ejemplo Depends(autenticar)) en el momento de definirlas.
import sqlite3
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import APIKeyHeader
from starlette.exceptions import HTTPException as StarletteHTTPException

from API import analisis
from API.db import conectar
from API.db.repositorio import Repositorio
from API.fuentes import FUENTES
from API.servidor import esquemas as E
from API.servidor.seguridad import CubetaFichas

LIMITE_POR_MINUTO = 120
SITIO_DE_FUENTE = {"oddsharvester": "oddsportal"}
ORDEN_RESULTADOS = {"1": 0, "X": 1, "2": 2, "odds_over": 0, "odds_under": 1, "btts_yes": 0, "btts_no": 1}
# Declarada como esquema de seguridad para que /docs muestre el botón "Authorize".
ESQUEMA_CLAVE = APIKeyHeader(name="X-API-Key", auto_error=False,
                             description="Clave creada con `python -m API.claves crear`")
CODIGOS = {400: "solicitud_invalida", 401: "sin_clave", 403: "clave_invalida", 404: "no_encontrado",
           422: "parametros_invalidos", 429: "limite_excedido"}


class ErrorAPI(HTTPException):
    def __init__(self, estado: int, mensaje: str, detalle=None, headers: dict[str, str] | None = None):
        super().__init__(estado, detail={"codigo": CODIGOS.get(estado, "error"), "mensaje": mensaje,
                                         "detalle": detalle}, headers=headers)


# ------------------------------------------------------------------ conversión de filas a respuestas
def _provenance(fila: sqlite3.Row) -> dict:
    return {
        "source": SITIO_DE_FUENTE.get(fila["fuente"], fila["fuente"]),
        "prototype_only": getattr(FUENTES.get(fila["fuente"]), "prototipo", True),
        "collector_version": f"{fila['fuente']}-{fila['version']}",
        "run_id": fila["collector_run_id"],
        "obtained_at": fila["obtenido_utc"],
    }


def _partido(fila: sqlite3.Row) -> dict:
    jugado = fila["goles_local"] is not None and fila["goles_visita"] is not None
    return {
        "id": fila["id"],
        "league_id": fila["league_id"],
        "season": fila["temporada"],
        "home": {"id": fila["local_id"], "name": fila["local"]},
        "away": {"id": fila["visita_id"], "name": fila["visita"]},
        "kickoff_utc": fila["inicio_utc"],
        "status": fila["estado"],
        "score": {"home": fila["goles_local"], "away": fila["goles_visita"]} if jugado else None,
        "url": fila["url"],
        "provenance": _provenance(fila),
    }


def _ordenado(d: dict) -> dict:
    """Resultados en el orden de siempre: 1, X, 2 (o más/menos, sí/no)."""
    return dict(sorted(d.items(), key=lambda kv: (ORDEN_RESULTADOS.get(kv[0], 9), kv[0])))


def _utc(fecha: datetime | None) -> str | None:
    if fecha is None:
        return None
    fecha = fecha if fecha.tzinfo else fecha.replace(tzinfo=UTC)
    return fecha.astimezone(UTC).isoformat(timespec="seconds")


# ------------------------------------------------------------------ aplicación
def crear_app(ruta_db: str | None = None, cubeta: CubetaFichas | None = None) -> FastAPI:
    app = FastAPI(
        title="API de Datos Deportivos (Liga 1)",
        version="0.3.0",
        description="Partidos, resultados y cuotas de la Liga 1 de Perú, normalizados (cuotas decimales, horas UTC) "
        "y con el origen de cada dato. Todas las rutas /v1 piden la cabecera `X-API-Key`.",
        responses={k: {"model": E.Error} for k in (401, 403, 404, 422, 429)},
    )
    app.state.repo = Repositorio(conectar(ruta_db))
    app.state.cubeta = cubeta or CubetaFichas(LIMITE_POR_MINUTO, LIMITE_POR_MINUTO)

    # Un solo formato de error para todo (secc. 8.1).
    @app.exception_handler(StarletteHTTPException)
    async def _error_http(request: Request, exc: StarletteHTTPException):
        cuerpo = exc.detail if isinstance(exc.detail, dict) else {
            "codigo": CODIGOS.get(exc.status_code, "error"), "mensaje": str(exc.detail), "detalle": None}
        return JSONResponse(cuerpo, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def _error_validacion(request: Request, exc: RequestValidationError):
        detalle = [{"campo": ".".join(map(str, e["loc"][1:])), "problema": e["msg"]} for e in exc.errors()]
        return JSONResponse({"codigo": "parametros_invalidos", "mensaje": "Parámetros inválidos",
                             "detalle": detalle}, status_code=422)

    def repo() -> Repositorio:
        return app.state.repo

    async def autenticar(
        response: Response,
        x_api_key: Annotated[str | None, Security(ESQUEMA_CLAVE)] = None,
    ) -> sqlite3.Row:
        if not x_api_key:
            raise ErrorAPI(401, "Falta la cabecera X-API-Key")
        clave = repo().clave(x_api_key)
        if clave is None:
            raise ErrorAPI(403, "La clave no existe o está desactivada")
        decision = app.state.cubeta.tomar(clave["id"])
        cabeceras = {"RateLimit-Limit": str(LIMITE_POR_MINUTO), "RateLimit-Remaining": str(decision.restantes),
                     "RateLimit-Reset": str(decision.reinicio_s)}
        if not decision.permitida:
            raise ErrorAPI(429, f"Máximo {LIMITE_POR_MINUTO} peticiones por minuto",
                           {"reintentar_en_s": decision.espera_s},
                           headers={**cabeceras, "Retry-After": str(decision.espera_s)})
        response.headers.update(cabeceras)
        repo().registrar_uso(clave["id"])
        return clave

    v1 = APIRouter(prefix="/v1", dependencies=[Depends(autenticar)])

    @app.get("/", include_in_schema=False)
    async def inicio():
        return RedirectResponse("/docs")

    @app.get("/salud", tags=["sistema"], summary="Estado del servicio (sin clave)")
    async def salud():
        return {"estado": "ok", "base_de_datos": repo().conteos()}

    @v1.get("/leagues", response_model=list[E.League], tags=["ligas"], summary="Ligas disponibles")
    async def ligas():
        return [{"id": f["id"], "name": f["nombre"], "country": f["pais"], "level": f["nivel"],
                 "current_season": f["temporada_actual"], "matches": f["partidos"]} for f in repo().ligas()]

    @v1.get("/leagues/{league_id}/matches", response_model=E.MatchPage, tags=["partidos"],
            summary="Partidos de una liga, del más reciente al más antiguo")
    async def partidos_de_liga(
        league_id: str,
        date_from: Annotated[datetime | None, Query(description="Desde (incluida), UTC si no lleva zona")] = None,
        date_to: Annotated[datetime | None, Query(description="Hasta (excluida)")] = None,
        status: Annotated[str | None, Query(pattern="^(NS|FT)$")] = None,
        team_id: int | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: str | None = None,
    ):
        if repo().liga(league_id) is None:
            raise ErrorAPI(404, f"No existe la liga {league_id}")
        try:
            filas, siguiente = repo().partidos(league_id, _utc(date_from), _utc(date_to), status, team_id, limit, cursor)
        except (ValueError, TypeError):
            raise ErrorAPI(400, "El cursor no es válido") from None
        return {"items": [_partido(f) for f in filas], "next_cursor": siguiente}

    def _partido_o_404(match_id: int) -> sqlite3.Row:
        fila = repo().partido(match_id)
        if fila is None:
            raise ErrorAPI(404, f"No existe el partido {match_id}")
        return fila

    def _mercado_o_404(match_id: int, market: str) -> sqlite3.Row:
        mercado = repo().mercado(match_id, market)
        if mercado is None:
            disponibles = [m["clave"] for m in repo().mercados(match_id)]
            raise ErrorAPI(404, f"El partido {match_id} no tiene el mercado {market}", {"disponibles": disponibles})
        return mercado

    @v1.get("/matches/{match_id}", response_model=E.MatchDetail, tags=["partidos"], summary="Detalle de un partido")
    async def partido(match_id: int):
        fila = _partido_o_404(match_id)
        mercados = [{"key": m["clave"], "name": m["tipo"], "period": m["periodo"], "status": m["estado"]}
                    for m in repo().mercados(match_id)]
        return {**_partido(fila), "markets": mercados}

    @v1.get("/matches/{match_id}/odds", response_model=E.MatchOdds, tags=["cuotas"],
            summary="Cuotas vigentes por casa, mejor cuota, probabilidad implícita, margen y arbitraje")
    async def cuotas(match_id: int, market: str = "1x2"):
        _partido_o_404(match_id)
        mercado = _mercado_o_404(match_id, market)
        filas = repo().cuotas_vigentes(mercado["id"])
        resultados = {f["resultado"] for f in filas}
        por_casa: dict[str, dict] = {}
        for f in filas:
            casa = por_casa.setdefault(f["casa"], {"name": f["casa"], "odds": {}, "blocked": [], "observed_at": ""})
            casa["odds"][f["resultado"]] = f["cuota_decimal"]
            if f["bloqueada"]:
                casa["blocked"].append(f["resultado"])
            casa["observed_at"] = max(casa["observed_at"], f["observada_utc"])
        mejores: dict[str, dict] = {}
        for casa in por_casa.values():
            abiertas = {r: c for r, c in casa["odds"].items() if r not in casa["blocked"]}
            casa["margin"] = round(analisis.margen(abiertas), 4) if len(abiertas) == len(resultados) else None
            for r, c in abiertas.items():
                if r not in mejores or c > mejores[r]["odds"]:
                    mejores[r] = {"odds": c, "bookmaker": casa["name"]}
        for casa in por_casa.values():
            casa["odds"] = _ordenado(casa["odds"])
            casa["blocked"] = list(_ordenado(dict.fromkeys(casa["blocked"])))
        mejores = _ordenado(mejores)
        completo = len(mejores) == len(resultados) and mejores
        suma = round(sum(1 / m["odds"] for m in mejores.values()), 4) if completo else None
        reciente = max(filas, key=lambda f: f["obtenido_utc"])
        return {
            "match_id": match_id, "market": market, "period": mercado["periodo"], "status": mercado["estado"],
            "best": mejores,
            "implied_probability": {r: round(p, 4) for r, p in analisis.probabilidades(
                {r: m["odds"] for r, m in mejores.items()}).items()} if completo else {},
            "bookmakers": list(por_casa.values()),
            "arbitrage": {"sum_inverse": suma, "exists": bool(suma and suma < 1)},
            "provenance": _provenance(reciente),
        }

    @v1.get("/matches/{match_id}/odds/history", response_model=E.OddsHistory, tags=["cuotas"],
            summary="Historial de un mercado entre dos horas")
    async def historial(
        match_id: int,
        market: str = "1x2",
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        bookmaker: str | None = None,
    ):
        _partido_o_404(match_id)
        mercado = _mercado_o_404(match_id, market)
        filas = repo().historial(mercado["id"], _utc(date_from), _utc(date_to), bookmaker)
        return {"match_id": match_id, "market": market, "points": [
            {"bookmaker": f["casa"], "outcome": f["resultado"], "odds": f["cuota_decimal"],
             "blocked": bool(f["bloqueada"]), "observed_at": f["observada_utc"]} for f in filas]}

    @v1.get("/teams", response_model=list[E.TeamMatch], tags=["equipos"],
            summary="Buscar equipos por nombre o alias (tolera errores de escritura)")
    async def equipos(q: Annotated[str, Query(min_length=2)], limit: Annotated[int, Query(ge=1, le=50)] = 10):
        return [{"id": e["id"], "name": e["nombre"], "country": e["pais"], "match": e["coincidencia"],
                 "distance": e["distancia"]} for e in repo().buscar_equipos(q, limit)]

    @v1.get("/sources", response_model=list[E.Source], tags=["sistema"],
            summary="Fuentes, su uso y el estado de su última ejecución")
    async def fuentes():
        respuesta = []
        for nombre, clase in FUENTES.items():
            ultima = repo().ultima_ejecucion(nombre)
            respuesta.append({
                "name": nombre, "site": SITIO_DE_FUENTE.get(nombre, nombre),
                "usage": "prototipo" if clase.prototipo else "produccion",
                "last_run": {k: ultima[k] for k in ("id", "version", "inicio", "fin", "estado", "filas", "errores")}
                if ultima else None,
            })
        return respuesta

    @v1.get("/me/usage", response_model=E.Usage, tags=["sistema"], summary="Consumo y límites de tu clave")
    async def uso(clave: Annotated[sqlite3.Row, Depends(autenticar)]):
        fila = repo().con.execute("SELECT * FROM api_keys WHERE id = ?", (clave["id"],)).fetchone()
        return {"key_name": fila["nombre"], "plan": fila["plan"], "limit_per_minute": LIMITE_POR_MINUTO,
                "remaining": app.state.cubeta.consultar(fila["id"]), "total_requests": fila["peticiones"],
                "last_used": fila["ultimo_uso"]}

    app.include_router(v1)
    return app

