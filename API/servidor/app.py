"""API REST v1 (documento del proyecto, capítulo 8), fases 3 a 5.

Levantar desde la carpeta Version5:
    .venv\\Scripts\\python -m API.servidor
Documentación interactiva: http://127.0.0.1:8000/docs
"""

# Sin "from __future__ import annotations": FastAPI necesita leer los tipos de las funciones internas
# (por ejemplo Depends(autenticar)) en el momento de definirlas.
import json
import math
import sqlite3
from datetime import UTC, datetime
from typing import Annotated

from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response, Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from starlette.exceptions import HTTPException as StarletteHTTPException

from API import analisis
from API.db import conectar
from API.db.repositorio import Repositorio
from API.fuentes import FUENTES
from API.servidor import esquemas as E
from API.plataforma.cuentas import ErrorPlataforma, Plataforma
from API.servidor.seguridad import CubetaFichas, LimiteIntentos
from API.tiempo_real.centro import CentroPartidos, resultado_reservado
from API.tiempo_real.estados import TransicionInvalida
from API.tiempo_real.flujo import FlujoEventos
from API.tiempo_real.puerta import Puerta
from API.tiempo_real.reproduccion import Reproductor
from API.valor.cuotas import kelly, proporcional, shin, valor_esperado
from API.valor.modelo import ModeloDixonColes

LIMITE_POR_MINUTO = 120
SITIO_DE_FUENTE = {"oddsharvester": "oddsportal", "football-data": "football-data.co.uk"}
ORDEN_RESULTADOS = {"1": 0, "X": 1, "2": 2, "odds_over": 0, "odds_under": 1, "btts_yes": 0, "btts_no": 1}
# Declarada como esquema de seguridad para que /docs muestre el botón "Authorize".
ESQUEMA_CLAVE = APIKeyHeader(name="X-API-Key", auto_error=False,
                             description="Clave creada con `python -m API.claves crear`")
ESQUEMA_SESION = HTTPBearer(auto_error=False, description="Token de sesión de la plataforma (POST /v1/auth/login)")
CODIGOS = {400: "solicitud_invalida", 401: "sin_clave", 403: "clave_invalida", 404: "no_encontrado",
           409: "conflicto", 422: "parametros_invalidos", 429: "limite_excedido"}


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


def _partido(fila: sqlite3.Row, ocultar_final: bool = False) -> dict:
    """Con `ocultar_final`, un partido real ya terminado va sin marcador: quien apuesta en su reproducción
    no debe conocer el resultado. Las reproducciones sí muestran el suyo, porque se está emitiendo."""
    jugado = fila["goles_local"] is not None and fila["goles_visita"] is not None
    oculto = ocultar_final and resultado_reservado(fila["league_id"], fila["estado"])
    return {
        "id": fila["id"],
        "league_id": fila["league_id"],
        "season": fila["temporada"],
        "home": {"id": fila["local_id"], "name": fila["local"]},
        "away": {"id": fila["visita_id"], "name": fila["visita"]},
        "kickoff_utc": fila["inicio_utc"],
        "status": fila["estado"],
        "score": {"home": fila["goles_local"], "away": fila["goles_visita"]} if jugado and not oculto else None,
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
    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI):
        app.state.reproductor.recuperar_interrumpidas()
        yield
        for tarea in app.state.reproductor.tareas.values():
            tarea.cancel()

    app = FastAPI(
        title="API de Datos Deportivos (Kancha)",
        version="0.5.0",
        description="Partidos, resultados y cuotas de la Liga 1 de Perú y otras ligas de fútbol, normalizados (cuotas decimales, horas UTC) "
        "y con el origen de cada dato. Las rutas de datos piden la cabecera `X-API-Key` (o el token de sesión de la "
        "plataforma). La plataforma de apuestas es una **simulación con créditos ficticios, sin dinero real**.",
        responses={k: {"model": E.Error} for k in (401, 403, 404, 422, 429)},
        lifespan=ciclo_de_vida,
    )
    app.state.repo = Repositorio(conectar(ruta_db))
    app.state.cubeta = cubeta or CubetaFichas(LIMITE_POR_MINUTO, LIMITE_POR_MINUTO)
    # Fase 5: flujo de eventos, máquina de estados, plataforma, puerta WebSocket y reproducción.
    con = app.state.repo.con
    app.state.flujo = FlujoEventos()
    app.state.plataforma = Plataforma(con)
    app.state.intentos = LimiteIntentos()
    app.state.centro = CentroPartidos(con, app.state.flujo, app.state.plataforma)
    app.state.puerta = Puerta(app.state.centro, app.state.flujo)
    app.state.plataforma.estado_mercado = app.state.centro.estado_mercado
    app.state.plataforma.avisar = app.state.puerta.avisar_usuario
    app.state.reproductor = Reproductor(app.state.centro, app.state.repo)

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

    @app.exception_handler(ErrorPlataforma)
    async def _error_plataforma(request: Request, exc: ErrorPlataforma):
        return JSONResponse({"codigo": exc.codigo, "mensaje": exc.mensaje, "detalle": exc.detalle},
                            status_code=exc.estado)

    @app.exception_handler(TransicionInvalida)
    async def _error_transicion(request: Request, exc: TransicionInvalida):
        return JSONResponse({"codigo": "transicion_invalida", "mensaje": str(exc),
                             "detalle": {"desde": exc.desde, "hacia": exc.hacia, "permitidos": exc.permitidos}},
                            status_code=409)

    def repo() -> Repositorio:
        return app.state.repo

    async def autenticar(
        request: Request,
        response: Response,
        x_api_key: Annotated[str | None, Security(ESQUEMA_CLAVE)] = None,
        sesion: Annotated[HTTPAuthorizationCredentials | None, Security(ESQUEMA_SESION)] = None,
    ) -> sqlite3.Row:
        """Clave de API o, para la plataforma web, el token de sesión de un usuario."""
        if not x_api_key and sesion:
            usuario = app.state.plataforma.usuario_de_token(sesion.credentials)
            if usuario is None:
                raise ErrorAPI(401, "La sesión no existe o expiró")
            cuenta = -usuario["id"]  # las cubetas de usuarios no chocan con las de claves
            clave = None
        else:
            if not x_api_key:
                raise ErrorAPI(401, "Falta la cabecera X-API-Key")
            clave = repo().clave(x_api_key)
            if clave is None:
                raise ErrorAPI(403, "La clave no existe o está desactivada")
            cuenta = clave["id"]
        request.state.con_sesion = clave is None  # la plataforma web no recibe los marcadores finales
        decision = app.state.cubeta.tomar(cuenta)
        cabeceras = {"RateLimit-Limit": str(LIMITE_POR_MINUTO), "RateLimit-Remaining": str(decision.restantes),
                     "RateLimit-Reset": str(decision.reinicio_s)}
        if not decision.permitida:
            raise ErrorAPI(429, f"Máximo {LIMITE_POR_MINUTO} peticiones por minuto",
                           {"reintentar_en_s": decision.espera_s},
                           headers={**cabeceras, "Retry-After": str(decision.espera_s)})
        response.headers.update(cabeceras)
        if clave is None:
            return usuario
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
                 "current_season": f["ultima_temporada"] or f["temporada_actual"], "matches": f["partidos"]} for f in repo().ligas()]

    @v1.get("/leagues/{league_id}/matches", response_model=E.MatchPage, tags=["partidos"],
            summary="Partidos de una liga, del más reciente al más antiguo")
    async def partidos_de_liga(
        request: Request,
        league_id: str,
        date_from: Annotated[datetime | None, Query(description="Desde (incluida), UTC si no lleva zona")] = None,
        date_to: Annotated[datetime | None, Query(description="Hasta (excluida)")] = None,
        status: Annotated[str | None, Query(pattern="^[A-Z_0-9]{2,15}$", description="NS, LIVE_1H, HT, FT, SETTLED...")] = None,
        team_id: int | None = None,
        with_odds: Annotated[bool, Query(description="Solo partidos con cuotas")] = False,
        season: Annotated[str | None, Query(max_length=20, description="Una temporada, como `current_season` de la liga")] = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: str | None = None,
    ):
        if repo().liga(league_id) is None:
            raise ErrorAPI(404, f"No existe la liga {league_id}")
        try:
            filas, siguiente = repo().partidos(league_id, _utc(date_from), _utc(date_to), status, team_id, limit, cursor,
                                               with_odds, season)
        except (ValueError, TypeError):
            raise ErrorAPI(400, "El cursor no es válido") from None
        return {"items": [_partido(f, request.state.con_sesion) for f in filas], "next_cursor": siguiente}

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
    async def partido(request: Request, match_id: int):
        fila = _partido_o_404(match_id)
        mercados = [{"key": m["clave"], "name": m["tipo"], "period": m["periodo"], "status": m["estado"]}
                    for m in repo().mercados(match_id)]
        return {**_partido(fila, request.state.con_sesion), "markets": mercados}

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
        if "hash_clave" not in clave.keys():
            raise ErrorAPI(400, "Esta ruta es para claves de API; con sesión usa GET /v1/wallet")
        fila = repo().con.execute("SELECT * FROM api_keys WHERE id = ?", (clave["id"],)).fetchone()
        return {"key_name": fila["nombre"], "plan": fila["plan"], "limit_per_minute": LIMITE_POR_MINUTO,
                "remaining": app.state.cubeta.consultar(fila["id"]), "total_requests": fila["peticiones"],
                "last_used": fila["ultimo_uso"]}

    # ------------------------------------------------------------ fase 4: motor de valor
    def _modelo(fila: sqlite3.Row) -> ModeloDixonColes:
        return ModeloDixonColes(**json.loads(fila["parametros"]))

    @v1.get("/signals", response_model=E.SignalPage, tags=["valor"],
            summary="Señales de valor: arbitrajes, apuestas +EV y alertas de movimiento")
    async def senales(
        request: Request,
        type: Annotated[str | None, Query(pattern="^(arbitrage|ev|alert)$")] = None,
        match_id: int | None = None,
        limit: Annotated[int, Query(ge=1, le=100)] = 20,
        cursor: str | None = None,
    ):
        try:
            filas, siguiente = repo().senales(type, match_id, limit, cursor)
        except (ValueError, TypeError):
            raise ErrorAPI(400, "El cursor no es válido") from None
        reservado = {"resultado_real", "acerto"} if request.state.con_sesion else set()  # delatan cómo terminó
        return {"next_cursor": siguiente, "items": [{
            "id": f["id"], "type": f["tipo"], "match_id": f["match_id"], "match": f"{f['local']} vs {f['visita']}",
            "kickoff_utc": f["inicio_utc"], "market": f["mercado"], "bookmaker": f["casa"], "outcome": f["resultado"],
            "detected_at": f["detectada_utc"], "until": f["hasta_utc"], "value": f["valor"],
            "detail": {k: v for k, v in json.loads(f["detalle"]).items() if k not in reservado}, "model_fit_id": f["model_fit_id"]} for f in filas]}

    @v1.get("/matches/{match_id}/prediction", response_model=E.Prediction, tags=["valor"],
            summary="Pronóstico del modelo Dixon y Coles frente al mercado, con valor esperado y Kelly")
    async def pronostico(match_id: int, market: Annotated[str, Query(pattern="^(1x2|over_under_2_5|btts)$")] = "1x2"):
        p = _partido_o_404(match_id)
        fila = repo().modelo(p["league_id"], p["inicio_utc"])
        if fila is None:
            raise ErrorAPI(404, "Todavía no hay un modelo ajustado con partidos anteriores a este",
                           {"sugerencia": "python -m API.recolector --temporada y luego python -m API.valor.procesador"})
        modelo = _modelo(fila)
        if not modelo.conoce(p["local"], p["visita"]):
            raise ErrorAPI(404, "El modelo no conoce a alguno de los dos equipos")
        probs = modelo.probabilidades(p["local"], p["visita"])[market]
        lam, gam = modelo.goles_esperados(p["local"], p["visita"])
        i, j, pm = modelo.marcador_probable(p["local"], p["visita"])
        mejores: dict[str, tuple[float, str]] = {}
        mercado = repo().mercado(match_id, market)
        for f in repo().cuotas_vigentes(mercado["id"]) if mercado else []:
            if not f["bloqueada"] and f["cuota_decimal"] > mejores.get(f["resultado"], (0, ""))[0]:
                mejores[f["resultado"]] = (f["cuota_decimal"], f["casa"])
        completo = set(mejores) == set(probs)
        prop = proporcional({r: c for r, (c, _) in mejores.items()}) if completo else {}
        sh, z = shin({r: c for r, (c, _) in mejores.items()}) if completo else ({}, None)
        comparable = modelo.confiable(p["local"], p["visita"])  # con pocos partidos, el valor esperado engaña
        salida = {}
        for r, pr in probs.items():
            c, casa = mejores.get(r, (None, None))
            salida[r] = {
                "model": round(pr, 4), "market_proportional": round(prop[r], 4) if r in prop else None,
                "market_shin": round(sh[r], 4) if r in sh else None, "best_odds": c, "bookmaker": casa,
                "fair_odds": round(1 / pr, 3), "expected_value": round(valor_esperado(pr, c), 4) if c and comparable else None,
                "kelly": round(kelly(pr, c), 4) if c and comparable else None,
            }
        return {"match_id": match_id, "market": market, "model": fila["modelo"], "model_fit_id": fila["id"],
                "trained_until": fila["hasta_utc"], "trained_matches": fila["partidos"],
                "expected_goals": {"home": round(lam, 3), "away": round(gam, 3)},
                "most_likely_score": {"home": i, "away": j, "probability": round(pm, 4)},
                "shin_z": round(z, 4) if z is not None else None, "outcomes": _ordenado(salida)}

    @v1.get("/leagues/{league_id}/ratings", response_model=E.Ratings, tags=["valor"],
            summary="Fuerza de cada equipo según el último modelo ajustado")
    async def fuerzas(league_id: str):
        if repo().liga(league_id) is None:
            raise ErrorAPI(404, f"No existe la liga {league_id}")
        fila = repo().modelo(league_id)
        if fila is None:
            raise ErrorAPI(404, "Todavía no hay un modelo ajustado para esta liga")
        m = _modelo(fila)
        equipos = [{"team": e, "attack": round(m.ataque[e], 4), "defense": round(m.defensa[e], 4),
                    "strength": round(m.ataque[e] - m.defensa[e], 4),
                    "goals_for_vs_average": round(math.exp(m.mu + m.ataque[e]), 3),
                    "goals_against_vs_average": round(math.exp(m.mu + m.defensa[e]), 3)} for e in m.equipos]
        equipos.sort(key=lambda t: -t["strength"])
        return {"league_id": league_id, "model_fit_id": fila["id"], "trained_until": fila["hasta_utc"],
                "trained_matches": fila["partidos"], "home_advantage": round(math.exp(m.ventaja_local), 4),
                "rho": round(m.rho, 4), "teams": equipos}

    from API.servidor import rutas_plataforma

    rutas_plataforma.registrar(app, v1, autenticar, ErrorAPI, _partido_o_404)
    app.include_router(v1)
    return app

