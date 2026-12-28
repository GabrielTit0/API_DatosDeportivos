"""Rutas de la fase 5: eventos, reproducciones, WebSocket, plataforma de apuestas simuladas y administración."""

# Sin "from __future__ import annotations", igual que app.py (FastAPI lee los tipos al definir las rutas).
import json
import sqlite3
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, Query, Security, WebSocket
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from API.plataforma.cuentas import LIMITE_DIARIO, MONTO_MAXIMO, MONTO_MINIMO, SALDO_INICIAL, ErrorPlataforma
from API.tiempo_real.centro import Origen
from API.tiempo_real.estados import TRANSICIONES
from API.tiempo_real.reproduccion import LIGA_REPRODUCCION

PAGINA = Path(__file__).resolve().parent.parent / "web" / "app.html"
ICONO = PAGINA.with_name("favicon.svg")
DATOS = PAGINA.parents[2] / "datos"  # aquí deja sus resultados python -m API.experimentos
AVISO = "Simulación académica con créditos ficticios, sin dinero real. Solo para mayores de 18 años."


# ---------------------------------------------------------------- cuerpos de las peticiones
class Registro(BaseModel):
    email: str = Field(examples=["ana@example.com"])
    password: str = Field(min_length=8)
    adult: bool = Field(description="Declaro ser mayor de edad (obligatorio)")


class Ingreso(BaseModel):
    email: str
    password: str


class NuevaApuesta(BaseModel):
    match_id: int
    market: Literal["1x2", "over_under_2_5", "btts"] = "1x2"
    outcome: str = Field(examples=["1"])
    stake: float = Field(gt=0, description=f"Entre {MONTO_MINIMO:g} y {MONTO_MAXIMO:g} créditos")
    odds: float = Field(gt=1, description="La cuota que vio el apostador; si bajó, se rechaza con la nueva")


class NuevaReproduccion(BaseModel):
    match_id: int = Field(description="Partido ya jugado y con cuotas")
    speed: float = Field(60, ge=1, le=600, description="Veces más rápido que la realidad (60 = un minuto por segundo)")
    prematch_seconds: float = Field(90, ge=5, le=1800, description="Segundos para reproducir la previa de cuotas")
    var: bool = Field(True, description="Agregar un gol anulado por el VAR (simulado)")


class CambioEstado(BaseModel):
    status: str = Field(examples=["LIVE_1H"])
    minute: int | None = None


class NuevoGol(BaseModel):
    team: Literal["local", "visita"]
    minute: int = Field(ge=0, le=130)


class Marcador(BaseModel):
    home: int = Field(ge=0)
    away: int = Field(ge=0)


def registrar(app: FastAPI, v1: APIRouter, autenticar, ErrorAPI, partido_o_404) -> None:  # noqa: N803
    from API.servidor.app import ESQUEMA_SESION

    plataforma, centro, puerta = app.state.plataforma, app.state.centro, app.state.puerta
    con: sqlite3.Connection = app.state.repo.con

    async def usuario_actual(
        sesion: Annotated[HTTPAuthorizationCredentials | None, Security(ESQUEMA_SESION)] = None,
    ) -> sqlite3.Row:
        if sesion is None:
            raise ErrorAPI(401, "Falta el token de sesión (Authorization: Bearer ...)")
        usuario = plataforma.usuario_de_token(sesion.credentials)
        if usuario is None:
            raise ErrorAPI(401, "La sesión no existe o expiró")
        return usuario

    async def administrador(usuario: Annotated[sqlite3.Row, Depends(usuario_actual)]) -> sqlite3.Row:
        if usuario["rol"] != "admin":
            raise ErrorAPI(403, "Solo para administradores")
        return usuario

    # ------------------------------------------------------------ datos (clave de API o sesión)
    @v1.get("/matches/{match_id}/events", tags=["partidos"], summary="Eventos del partido: estados, goles, VAR")
    async def eventos(match_id: int):
        partido_o_404(match_id)
        filas = con.execute("SELECT * FROM match_events WHERE match_id = ? ORDER BY id", (match_id,)).fetchall()
        return {"match_id": match_id, "events": [
            {"id": f["id"], "minute": f["minuto"], "type": f["tipo"], "team": f["equipo"],
             "detail": json.loads(f["detalle"]), "simulated": bool(f["simulado"]),
             "provenance": {"source": f["fuente"], "obtained_at": f["obtenido_utc"], "run_id": f["collector_run_id"],
                            "version": f["version"]}} for f in filas]}

    @v1.post("/replays", tags=["tiempo real"], status_code=201,
             summary="Reproducir un partido jugado como si fuera en vivo (modo demostración)")
    async def reproducir(pedido: NuevaReproduccion):
        try:
            copia = app.state.reproductor.iniciar(pedido.match_id, velocidad=pedido.speed,
                                                  previa_s=pedido.prematch_seconds, con_var=pedido.var)
        except KeyError:
            raise ErrorAPI(404, f"No existe el partido {pedido.match_id}") from None
        except ValueError as e:
            raise ErrorAPI(409, str(e)) from None
        return {"match_id": copia, "source_match_id": pedido.match_id, "league_id": LIGA_REPRODUCCION,
                "websocket": "/v1/ws", "subscribe": {"subscribe": [copia]}, **centro.reproducciones[copia]}

    @v1.get("/replays", tags=["tiempo real"], summary="Reproducciones, la más reciente primero")
    async def reproducciones(limit: Annotated[int, Query(ge=1, le=50)] = 10):
        filas = con.execute(
            """SELECT m.id, m.estado, m.goles_local, m.goles_visita, m.inicio_utc, tl.nombre_oficial AS local,
                      tv.nombre_oficial AS visita FROM matches m JOIN teams tl ON tl.id = m.local_id
               JOIN teams tv ON tv.id = m.visita_id WHERE m.league_id = ? ORDER BY m.id DESC LIMIT ?""",
            (LIGA_REPRODUCCION, limit)).fetchall()
        return [{"match_id": f["id"], "home": f["local"], "away": f["visita"], "status": centro.ciclo(f["id"]).estado,
                 "score": {"home": f["goles_local"], "away": f["goles_visita"]}, "kickoff_utc": f["inicio_utc"],
                 "running": f["id"] in app.state.reproductor.tareas and not app.state.reproductor.tareas[f["id"]].done(),
                 "replay": centro.reproducciones.get(f["id"])} for f in filas]

    @app.websocket("/v1/ws")
    async def websocket(ws: WebSocket, api_key: str | None = None, token: str | None = None):
        clave = api_key or ws.headers.get("x-api-key")
        if clave:
            fila = app.state.repo.clave(clave)
            identidad = ("clave", fila["id"]) if fila else None
        elif token:
            fila = plataforma.usuario_de_token(token)
            identidad = ("usuario", fila["id"]) if fila else None
        else:
            identidad = None
        if identidad is None:
            await ws.close(code=4401, reason="Falta una clave de API o un token de sesión válidos")
            return
        await puerta.atender(ws, identidad)

    # ------------------------------------------------------------ plataforma (token de sesión)
    pl = APIRouter(prefix="/v1", tags=["plataforma (simulación)"])

    @pl.post("/auth/register", status_code=201, summary=f"Registrarse: {SALDO_INICIAL:g} créditos ficticios")
    async def registrarse(datos: Registro):
        user_id = plataforma.registrar(datos.email, datos.password, datos.adult)
        return {"user_id": user_id, "balance": plataforma.saldo(user_id), "notice": AVISO}

    @pl.post("/auth/login", summary="Iniciar sesión: devuelve el token (se muestra una sola vez)")
    async def ingresar(datos: Ingreso):
        correo, limite = datos.email.strip().lower(), app.state.intentos
        if espera := limite.espera_s(correo):
            raise ErrorAPI(429, f"Demasiados intentos fallidos. Vuelve a intentarlo en {espera} segundos",
                           {"reintentar_en_s": espera}, headers={"Retry-After": str(espera)})
        try:
            token, usuario = plataforma.iniciar_sesion(datos.email, datos.password)
        except ErrorPlataforma:
            limite.fallo(correo)
            raise
        limite.acierto(correo)
        return {"token": token, "token_type": "bearer", "user": {"id": usuario["id"], "email": usuario["correo"],
                                                                 "role": usuario["rol"]}, "notice": AVISO}

    @pl.post("/auth/logout", status_code=204, summary="Cerrar sesión")
    async def salir(sesion: Annotated[HTTPAuthorizationCredentials | None, Security(ESQUEMA_SESION)] = None):
        if sesion:
            plataforma.cerrar_sesion(sesion.credentials)

    @pl.get("/wallet", summary="Saldo, movimientos y límites")
    async def billetera(usuario: Annotated[sqlite3.Row, Depends(usuario_actual)]):
        return {"user": {"id": usuario["id"], "email": usuario["correo"], "role": usuario["rol"]},
                "balance": plataforma.saldo(usuario["id"]),
                "limits": {"min_stake": MONTO_MINIMO, "max_stake": MONTO_MAXIMO, "daily": LIMITE_DIARIO,
                           "staked_today": plataforma.apostado_hoy(usuario["id"])},
                "moves": [{"id": m["id"], "amount": m["monto"], "reason": m["motivo"], "bet_id": m["referencia"],
                           "at": m["creado_utc"]} for m in plataforma.movimientos(usuario["id"])],
                "notice": AVISO}

    @pl.post("/bets", status_code=201, summary="Hacer una apuesta simulada (CU-07)")
    async def apostar(pedido: NuevaApuesta, usuario: Annotated[sqlite3.Row, Depends(usuario_actual)]):
        partido_o_404(pedido.match_id)
        a = plataforma.apostar(usuario["id"], pedido.match_id, pedido.market, pedido.outcome, pedido.stake, pedido.odds)
        return {**plataforma.apuesta(a.id), "balance": plataforma.saldo(usuario["id"])}

    @pl.get("/bets", summary="Mis apuestas (CU-08)")
    async def mis_apuestas(usuario: Annotated[sqlite3.Row, Depends(usuario_actual)],
                           limit: Annotated[int, Query(ge=1, le=100)] = 50):
        return plataforma.apuestas(usuario["id"], limit)

    # ------------------------------------------------------------ administración (CU-11)
    adm = APIRouter(prefix="/v1/admin", tags=["administración"], dependencies=[Depends(administrador)])

    @adm.post("/matches/{match_id}/status", summary="Cambiar el estado (validado con la tabla de transiciones)")
    async def cambiar_estado(match_id: int, pedido: CambioEstado, usuario: Annotated[sqlite3.Row, Depends(administrador)]):
        partido_o_404(match_id)
        if pedido.status not in TRANSICIONES and pedido.status != "ANTERIOR":
            raise ErrorAPI(422, f"Estado desconocido: {pedido.status}", {"estados": sorted(TRANSICIONES)})
        return centro.pasar(match_id, pedido.status, Origen("admin", None, usuario["correo"]), pedido.minute,
                            validacion=f"admin:{usuario['correo']}")

    @adm.post("/matches/{match_id}/goals", summary="Registrar un gol")
    async def registrar_gol(match_id: int, pedido: NuevoGol, usuario: Annotated[sqlite3.Row, Depends(administrador)]):
        partido_o_404(match_id)
        return centro.gol(match_id, pedido.team, pedido.minute, Origen("admin", None, usuario["correo"]))

    @adm.post("/matches/{match_id}/settle", summary="Validar el resultado (FT -> SETTLED) y liquidar las apuestas")
    async def liquidar(match_id: int, pedido: Marcador, usuario: Annotated[sqlite3.Row, Depends(administrador)]):
        partido_o_404(match_id)
        c = centro.ciclo(match_id)
        if c.marcador != (pedido.home, pedido.away):
            raise ErrorAPI(409, "El marcador validado no coincide con el registrado; corrígelo antes",
                           {"registrado": {"home": c.marcador[0], "away": c.marcador[1]}})
        return centro.pasar(match_id, "SETTLED", Origen("admin", None, usuario["correo"]),
                            validacion=f"admin:{usuario['correo']}")

    @adm.post("/matches/{match_id}/correct", summary="Corregir un resultado ya liquidado (filas nuevas)")
    async def corregir(match_id: int, pedido: Marcador, usuario: Annotated[sqlite3.Row, Depends(administrador)]):
        partido_o_404(match_id)
        if centro.ciclo(match_id).estado != "SETTLED":
            raise ErrorAPI(409, "Solo se corrige un partido ya liquidado (SETTLED)")
        cambios = centro.corregir(match_id, pedido.home, pedido.away, f"admin:{usuario['correo']}")
        return {"match_id": match_id, "score": pedido.model_dump(), "corrected_bets": cambios}

    @adm.get("/settlements", summary="Registro de liquidaciones (solo crece)")
    async def liquidaciones(match_id: int | None = None, limit: Annotated[int, Query(ge=1, le=500)] = 100):
        return [dict(f) for f in plataforma.liquidaciones(match_id, limit)]

    app.include_router(pl)
    app.include_router(adm)

    @app.get("/app", include_in_schema=False)
    async def pagina():
        return FileResponse(PAGINA, media_type="text/html")

    @app.get("/app/experimentos.json", include_in_schema=False)
    async def experimentos_json():
        return _experimentos("experimentos.json", "application/json")

    @app.get("/app/experimentos", include_in_schema=False)
    async def experimentos_html():
        return _experimentos("experimentos.html", "text/html")

    def _experimentos(nombre: str, tipo: str) -> FileResponse:
        if not (DATOS / nombre).exists():
            raise ErrorAPI(404, "Todavía no hay tiempos medidos: ejecuta python -m API.experimentos")
        return FileResponse(DATOS / nombre, media_type=tipo, headers={"Cache-Control": "no-cache"})  # se vuelve a medir a veces

    @app.get("/favicon.ico", include_in_schema=False)
    async def icono():
        # Los navegadores piden /favicon.ico en cada página: sin esta ruta el registro muestra un 404.
        return FileResponse(ICONO, media_type="image/svg+xml")
