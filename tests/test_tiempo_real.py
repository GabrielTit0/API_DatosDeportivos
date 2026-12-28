"""Pruebas sin red de la fase 5: máquina de estados, flujo, plataforma, reproducción y WebSocket."""

import asyncio
import copy

import pytest
from fastapi.testclient import TestClient

from API.db import conectar
from API.db.repositorio import Repositorio
from API.fuentes import OddsHarvesterFuente
from API.plataforma.cuentas import LIMITE_DIARIO, ErrorPlataforma, Plataforma
from API.servidor.app import crear_app
from API.servidor.seguridad import CubetaFichas, LimiteIntentos
from API.tiempo_real.centro import CentroPartidos
from API.tiempo_real.estados import ANTERIOR, CicloPartido, TransicionInvalida, estado_mercados
from API.tiempo_real.flujo import FlujoEventos
from API.tiempo_real.reproduccion import Reproductor
from tests.test_api import CRUDO


# ---------------------------------------------------------------- máquina de estados
def test_recorrido_completo_con_var_y_gol_anulado():
    c = CicloPartido()
    c.pasar("LIVE_1H")
    c.gol("local", 12)
    c.gol("visita", 30)
    c.pasar("VAR")
    assert c.mercados == "suspendido" and c.anterior == "LIVE_1H"
    quitado = c.anular_gol()
    assert quitado.equipo == "visita" and c.marcador == (1, 0) and c.estado == "GOAL_CANCELLED"
    c.pasar(ANTERIOR)
    assert c.estado == "LIVE_1H"
    for estado in ("HT", "LIVE_2H", "FT", "SETTLED"):
        c.pasar(estado)
    assert c.mercados == "cerrado"


def test_transiciones_no_permitidas():
    c = CicloPartido()
    with pytest.raises(TransicionInvalida):
        c.pasar("FT")  # NS no puede terminar sin jugarse
    with pytest.raises(TransicionInvalida):
        c.gol("local", 3)  # no hay goles sin empezar
    c.pasar("LIVE_1H")
    c.pasar("SUSPENDED")
    assert not c.puede("LIVE_2H") and c.puede("LIVE_1H")  # vuelve solo a donde estaba
    c.pasar(ANTERIOR)
    assert c.estado == "LIVE_1H"


def test_efecto_en_los_mercados():
    assert estado_mercados("NS") == "abierto"
    assert estado_mercados("LIVE_1H") == "suspendido" and estado_mercados("LIVE_1H", cuotas_en_vivo=True) == "abierto"
    assert estado_mercados("POSTPONED") == "suspendido" and estado_mercados("FT") == "cerrado"


# ---------------------------------------------------------------- flujo
def test_flujo_lee_solo_lo_que_falta():
    reloj = iter([5, 5, 5, 6, 7, 8])
    f = FlujoEventos(reloj_ms=lambda: next(reloj))
    ids = [f.agregar(1, "odds", {"n": i}).id for i in range(6)]
    assert ids[:4] == ["5-0", "5-1", "5-2", "6-0"]
    pendientes, incompleto = f.leer_desde(1, "5-2")
    assert [e.datos["n"] for e in pendientes] == [3, 4, 5] and not incompleto
    assert f.leer_desde(1, ids[-1])[0] == []


def test_flujo_con_tope_avisa_que_faltan_eventos():
    f = FlujoEventos(tope=3)
    primero = f.agregar(1, "odds", {}).id
    for _ in range(5):
        f.agregar(1, "odds", {})
    pendientes, incompleto = f.leer_desde(1, primero)
    assert len(pendientes) == 3 and incompleto  # solo la foto sirve


# ---------------------------------------------------------------- base con un partido jugado con cuotas
def _base(tmp_path):
    con = conectar(tmp_path / "api.db")
    repo = Repositorio(con)
    run = repo.iniciar_ejecucion("oddsharvester", "0.20.0")
    jugado = OddsHarvesterFuente(carpeta_crudos=None).desde_crudo(CRUDO, "peru-liga-1")  # 1-1, casas A, B y C
    match_id, _ = repo.guardar_partido(jugado, run, "Perú")
    proximo = copy.deepcopy(CRUDO)
    proximo.update(match_link="https://www.oddsportal.com/football/h2h/x/#prox", home_score=None, away_score=None,
                   match_date="2026-12-20 22:00:00 UTC")
    proximo_id, _ = repo.guardar_partido(OddsHarvesterFuente(carpeta_crudos=None).desde_crudo(proximo, "peru-liga-1"), run)
    repo.terminar_ejecucion(run, "ok", 0)
    return con, repo, match_id, proximo_id


@pytest.fixture
def mundo(tmp_path):
    con, repo, jugado, proximo = _base(tmp_path)
    flujo = FlujoEventos()
    plataforma = Plataforma(con)
    centro = CentroPartidos(con, flujo, plataforma)
    plataforma.estado_mercado = centro.estado_mercado
    return con, repo, plataforma, centro, flujo, jugado, proximo


# ---------------------------------------------------------------- plataforma
def test_registro_pide_mayoria_de_edad_y_da_1000(mundo):
    _, _, plataforma, *_ = mundo
    with pytest.raises(ErrorPlataforma) as e:
        plataforma.registrar("a@example.com", "secreta123", mayor_de_edad=False)
    assert e.value.codigo == "mayoria_de_edad"
    uid = plataforma.registrar("a@example.com", "secreta123", True)
    assert plataforma.saldo(uid) == 1000
    with pytest.raises(ErrorPlataforma):
        plataforma.registrar("A@example.com", "otra12345", True)  # el correo se normaliza
    token, _ = plataforma.iniciar_sesion("a@example.com", "secreta123")
    assert plataforma.usuario_de_token(token)["id"] == uid
    with pytest.raises(ErrorPlataforma):
        plataforma.iniciar_sesion("a@example.com", "incorrecta")


def test_apuesta_valida_limites_y_cuota(mundo):
    _, _, plataforma, centro, _, jugado, proximo = mundo
    uid = plataforma.registrar("a@example.com", "secreta123", True)
    # Mejor cuota del "1": A 2.10 y B 2.20 (C está bloqueada)
    assert plataforma.mejor_cuota(con_mercado(plataforma, proximo), "1") == (2.2, "B")
    codigos = []
    for monto, cuota in [(0.5, 2.0), (500, 2.0), (50, 2.5)]:
        with pytest.raises(ErrorPlataforma) as e:
            plataforma.apostar(uid, proximo, "1x2", "1", monto, cuota)
        codigos.append(e.value.codigo)
    assert codigos == ["monto_fuera_de_limite", "monto_fuera_de_limite", "cuota_cambio"]
    a = plataforma.apostar(uid, proximo, "1x2", "1", 100, 2.0)  # la vigente (2.20) no bajó: se fija 2.20
    assert a.cuota == 2.2 and plataforma.saldo(uid) == 900
    with pytest.raises(ErrorPlataforma) as e:
        plataforma.apostar(uid, jugado, "1x2", "1", 10, 2.0)
    assert e.value.codigo == "mercado_no_abierto"  # el partido jugado está terminado
    centro.pasar(proximo, "LIVE_1H")
    with pytest.raises(ErrorPlataforma) as e:
        plataforma.apostar(uid, proximo, "1x2", "X", 10, 3.0)
    assert e.value.codigo == "mercado_no_abierto"  # en juego y sin cuotas en vivo: suspendido


def con_mercado(plataforma, match_id):
    return plataforma.con.execute("SELECT id FROM markets WHERE match_id = ? AND clave = '1x2'", (match_id,)).fetchone()[0]


def test_limite_diario(mundo):
    _, _, plataforma, _, _, _, proximo = mundo
    uid = plataforma.registrar("a@example.com", "secreta123", True)
    for _ in range(int(LIMITE_DIARIO // 200)):
        plataforma.apostar(uid, proximo, "1x2", "1", 200, 2.0)
    with pytest.raises(ErrorPlataforma) as e:
        plataforma.apostar(uid, proximo, "1x2", "1", 200, 2.0)
    assert e.value.codigo == "limite_diario"


def test_liquidacion_y_correccion_sin_borrar_filas(mundo):
    con, _, plataforma, centro, _, _, proximo = mundo
    ana = plataforma.registrar("ana@example.com", "secreta123", True)
    beto = plataforma.registrar("beto@example.com", "secreta123", True)
    plataforma.apostar(ana, proximo, "1x2", "1", 100, 2.0)  # a 2.20
    plataforma.apostar(beto, proximo, "1x2", "X", 50, 3.0)  # a 3.30
    centro.pasar(proximo, "LIVE_1H")
    centro.gol(proximo, "local", 20)
    for estado in ("HT", "LIVE_2H", "FT", "SETTLED"):
        centro.pasar(proximo, estado)
    assert plataforma.saldo(ana) == 900 + 220 and plataforma.saldo(beto) == 950
    # El resultado era 1-1: corrección
    cambios = centro.corregir(proximo, 1, 1, "admin:prueba")
    assert {c["after"] for c in cambios} == {"perdida", "ganada"}
    assert plataforma.saldo(ana) == 900 and plataforma.saldo(beto) == 950 + 165
    filas = con.execute("SELECT COUNT(*), COUNT(corrige_a) FROM settlement_log").fetchone()
    assert tuple(filas) == (4, 2)  # 2 liquidaciones + 2 correcciones que apuntan a ellas
    movimientos = con.execute("SELECT motivo, monto FROM wallet_moves WHERE user_id = ? ORDER BY id", (ana,)).fetchall()
    assert [tuple(m) for m in movimientos] == [("saldo_inicial", 1000), ("apuesta", -100), ("pago", 220), ("correccion", -220)]


# ---------------------------------------------------------------- reproducción
def test_reproduccion_completa_con_var(mundo):
    con, repo, plataforma, centro, flujo, jugado, _ = mundo
    async def no_esperar(_):
        return None
    rep = Reproductor(centro, repo, dormir=no_esperar)
    copia, pasos = rep.preparar(jugado, velocidad=600, previa_s=10, con_var=True)
    uid = plataforma.registrar("a@example.com", "secreta123", True)

    async def correr():
        # Ejecuta la previa (cuotas), apuesta antes del inicio y luego el partido.
        previa = [p for p in pasos if p.t < 10]
        resto = [p for p in pasos if p.t >= 10]
        await rep.correr(copia, previa)
        plataforma.apostar(uid, copia, "1x2", "X", 100, 3.0)
        await rep.correr(copia, resto)

    asyncio.run(correr())
    p = con.execute("SELECT * FROM matches WHERE id = ?", (copia,)).fetchone()
    assert (p["league_id"], p["estado"], p["goles_local"], p["goles_visita"]) == ("demo-replay", "SETTLED", 1, 1)
    tipos = [e.tipo for e in flujo.flujos[copia]]
    assert {"odds", "status", "event", "market"} <= set(tipos)
    eventos = [r["tipo"] for r in con.execute("SELECT tipo FROM match_events WHERE match_id = ?", (copia,))]
    assert eventos.count("gol") == 3 and eventos.count("gol_anulado") == 1  # 1-1 real + el gol que anula el VAR
    assert all(r[0] for r in con.execute("SELECT simulado FROM match_events WHERE match_id = ?", (copia,)))
    assert plataforma.apuestas(uid)[0]["status"] == "ganada"  # empate 1-1
    assert con.execute("SELECT estado FROM matches WHERE id = ?", (jugado,)).fetchone()[0] == "FT"  # el original no cambia


# ---------------------------------------------------------------- API y WebSocket
@pytest.fixture
def cliente(tmp_path):
    con, repo, jugado, proximo = _base(tmp_path)
    clave = repo.crear_clave("pruebas")
    app = crear_app(str(tmp_path / "api.db"), CubetaFichas(capacidad=1000, por_minuto=1000))
    with TestClient(app) as c:
        c.post("/v1/auth/register", json={"email": "ana@example.com", "password": "secreta123", "adult": True})
        token = c.post("/v1/auth/login", json={"email": "ana@example.com", "password": "secreta123"}).json()["token"]
        yield c, app, clave, token, jugado, proximo


def test_rutas_de_la_plataforma(cliente):
    c, app, clave, token, _, proximo = cliente
    sesion = {"Authorization": f"Bearer {token}"}
    assert c.get("/v1/wallet").status_code == 401
    assert c.get("/v1/wallet", headers=sesion).json()["balance"] == 1000
    r = c.post("/v1/bets", headers=sesion, json={"match_id": proximo, "market": "1x2", "outcome": "1", "stake": 50, "odds": 3.0})
    assert r.status_code == 409 and r.json()["codigo"] == "cuota_cambio" and r.json()["detalle"]["cuota_nueva"] == 2.2
    r = c.post("/v1/bets", headers=sesion, json={"match_id": proximo, "market": "1x2", "outcome": "1", "stake": 50, "odds": 2.2})
    assert r.status_code == 201 and r.json()["balance"] == 950
    assert c.get("/v1/leagues", headers=sesion).status_code == 200  # la sesión también sirve para los datos
    # Administración: primero no es admin
    assert c.post(f"/v1/admin/matches/{proximo}/status", headers=sesion, json={"status": "LIVE_1H"}).status_code == 403
    app.state.plataforma.hacer_admin("ana@example.com")
    r = c.post(f"/v1/admin/matches/{proximo}/status", headers=sesion, json={"status": "FT"})
    assert r.status_code == 409 and r.json()["codigo"] == "transicion_invalida"
    for estado in ("LIVE_1H", "HT", "LIVE_2H", "FT"):
        assert c.post(f"/v1/admin/matches/{proximo}/status", headers=sesion, json={"status": estado}).status_code == 200
    assert c.post(f"/v1/admin/matches/{proximo}/settle", headers=sesion, json={"home": 2, "away": 0}).status_code == 409
    r = c.post(f"/v1/admin/matches/{proximo}/settle", headers=sesion, json={"home": 0, "away": 0})
    assert r.json()["status"] == "SETTLED" and r.json()["settled_bets"] == 1
    assert c.get("/v1/bets", headers=sesion).json()[0]["status"] == "perdida"
    eventos = c.get(f"/v1/matches/{proximo}/events", headers={"X-API-Key": clave}).json()["events"]
    assert [e["detail"]["hacia"] for e in eventos] == ["LIVE_1H", "HT", "LIVE_2H", "FT", "SETTLED"]


def test_websocket_foto_eventos_y_reconexion(cliente):
    c, app, clave, token, _, proximo = cliente
    centro = app.state.centro
    with c.websocket_connect(f"/v1/ws?api_key={clave}") as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json({"subscribe": [proximo]})
        foto = ws.receive_json()
        assert foto["type"] == "snapshot" and foto["data"]["status"] == "NS"
        assert foto["data"]["markets"]["1x2"]["best"]["1"] == {"odds": 2.2, "bookmaker": "B"}
        centro.pasar(proximo, "LIVE_1H")
        mercado, estado = ws.receive_json(), ws.receive_json()
        assert mercado["type"] == "market" and estado["type"] == "status" and estado["data"]["status"] == "LIVE_1H"
        assert "received_at" in estado and "sent_at" in estado
        ultimo = estado["id"]
    centro.gol(proximo, "visita", 33)  # mientras el cliente está desconectado
    with c.websocket_connect(f"/v1/ws?token={token}") as ws:
        ws.receive_json()
        ws.send_json({"subscribe": [proximo], "last_id": ultimo})
        resumen, gol = ws.receive_json(), ws.receive_json()
        assert resumen == {**resumen, "type": "resume", "missed": 1}
        assert gol["type"] == "event" and gol["data"]["score"] == {"home": 0, "away": 1}


def test_websocket_pide_credenciales_y_limita_suscripciones(cliente):
    c, app, clave, *_ = cliente
    with pytest.raises(Exception):
        with c.websocket_connect("/v1/ws") as ws:
            ws.receive_json()
    app.state.puerta.max_suscripciones = 1
    with c.websocket_connect(f"/v1/ws?api_key={clave}") as ws:
        ws.receive_json()
        ws.send_json({"subscribe": [1, 2]})
        assert ws.receive_json()["type"] == "snapshot"
        assert ws.receive_json()["code"] == "limite_suscripciones"


def test_la_sesion_no_ve_el_resultado_final_pero_la_clave_si(cliente):
    c, app, clave, token, jugado, _ = cliente
    sesion, con_clave = {"Authorization": f"Bearer {token}"}, {"X-API-Key": clave}
    for cabeceras, esperado in ((sesion, None), (con_clave, {"home": 1, "away": 1})):
        detalle = c.get(f"/v1/matches/{jugado}", headers=cabeceras).json()
        assert detalle["status"] == "FT" and detalle["score"] == esperado
        lista = c.get("/v1/leagues/peru-liga-1/matches", headers=cabeceras).json()["items"]
        assert next(p for p in lista if p["id"] == jugado)["score"] == esperado
    for credencial, tipo in ((f"token={token}", "error"), (f"api_key={clave}", "snapshot")):
        with c.websocket_connect(f"/v1/ws?{credencial}") as ws:
            ws.receive_json()
            ws.send_json({"subscribe": [jugado]})
            assert ws.receive_json()["type"] == tipo


def test_las_senales_no_delatan_el_resultado_a_una_sesion(cliente):
    c, app, clave, token, jugado, _ = cliente
    con = app.state.repo.con
    with con:
        mercado = con.execute("SELECT id FROM markets WHERE match_id = ?", (jugado,)).fetchone()[0]
        con.execute("""INSERT INTO value_signals (tipo, match_id, market_id, resultado, detectada_utc, valor, detalle, calculado_utc)
                       VALUES ('ev', ?, ?, '1', '2026-12-13T00:00:00+00:00', 0.1, ?, '2026-12-13T00:00:00+00:00')""",
                    (jugado, mercado, '{"cuota": 2.2, "resultado_real": "X", "acerto": false}'))
    detalle = lambda cab: c.get("/v1/signals", headers=cab).json()["items"][0]["detail"]  # noqa: E731
    assert detalle({"Authorization": f"Bearer {token}"}) == {"cuota": 2.2}
    assert detalle({"X-API-Key": clave})["resultado_real"] == "X"


def test_limite_de_contrasenas_fallidas(cliente):
    c, app, *_ = cliente
    ahora = [0.0]
    app.state.intentos = LimiteIntentos(intentos=3, por_minuto=1, reloj=lambda: ahora[0])

    def entrar(contrasena, correo="ana@example.com"):
        return c.post("/v1/auth/login", json={"email": correo, "password": contrasena})

    assert [entrar("mala").status_code for _ in range(3)] == [401, 401, 401]
    r = entrar("secreta123")  # ni la correcta entra mientras dura la espera
    assert r.status_code == 429 and r.headers["Retry-After"] == "60"
    assert entrar("secreta123", " ANA@example.com ").status_code == 429  # el mismo correo escrito distinto
    assert entrar("mala", "otra@example.com").status_code == 401  # los demás correos no se bloquean
    ahora[0] = 60
    assert entrar("secreta123").status_code == 200
    assert [entrar("mala").status_code for _ in range(4)] == [401, 401, 401, 429]  # al entrar, la cuenta vuelve a cero


def test_el_registro_de_intentos_no_crece_sin_limite():
    ahora = [0.0]
    limite = LimiteIntentos(intentos=3, por_minuto=1, reloj=lambda: ahora[0], maximo_correos=10)
    for i in range(10):
        limite.fallo(f"{i}@example.com")
    ahora[0] = 600
    limite.fallo("nuevo@example.com")
    assert limite._fallos.tamano() == 1
