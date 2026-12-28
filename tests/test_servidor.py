"""Pruebas sin red de la base de datos y de la API REST v1."""

import copy

import pytest
from fastapi.testclient import TestClient

from API.db import conectar
from API.db.repositorio import Repositorio
from API.fuentes import OddsHarvesterFuente
from API.servidor.app import crear_app
from API.servidor.seguridad import CubetaFichas
from tests.test_api import CRUDO


def _crudo(evento: str, fecha: str, local: str, visita: str, goles=("1", "0")) -> dict:
    c = copy.deepcopy(CRUDO)
    c.update(match_link=f"https://www.oddsportal.com/football/h2h/x/#{evento}", match_date=fecha,
             home_team=local, away_team=visita, home_score=goles[0], away_score=goles[1])
    return c


PARTIDOS = [
    _crudo("ev1", "2026-12-13 22:00:00 UTC", "Alianza Lima", "Universitario", ("1", "1")),
    _crudo("ev2", "2026-12-08 23:00:00 UTC", "Universitario", "Alianza Lima", ("0", "1")),
    _crudo("ev3", "2026-11-22 20:00:00 UTC", "Sporting Cristal", "Cienciano", ("4", "1")),
]


class Reloj:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


@pytest.fixture
def entorno(tmp_path):
    reloj = Reloj()
    ruta = tmp_path / "api.db"
    repo = Repositorio(conectar(ruta))
    fuente = OddsHarvesterFuente(carpeta_crudos=None)
    run = repo.iniciar_ejecucion("oddsharvester", "0.20.0")
    for crudo in PARTIDOS:
        repo.guardar_partido(fuente.desde_crudo(crudo, "peru-liga-1"), run, "Perú")
    repo.terminar_ejecucion(run, "ok", 0)
    clave = repo.crear_clave("pruebas")
    app = crear_app(str(ruta), CubetaFichas(capacidad=1000, por_minuto=1000, reloj=reloj))
    cliente = TestClient(app, headers={"X-API-Key": clave})
    return cliente, repo, reloj


# ---------------------------------------------------------------- base de datos
def test_guardar_dos_veces_no_duplica_cuotas(entorno):
    _, repo, _ = entorno
    antes = repo.conteos()["odds_history"]
    run = repo.iniciar_ejecucion("oddsharvester", "0.20.0")
    _, nuevas = repo.guardar_partido(OddsHarvesterFuente(carpeta_crudos=None).desde_crudo(PARTIDOS[0], "peru-liga-1"), run)
    assert nuevas == 0 and repo.conteos()["odds_history"] == antes


def test_el_historial_solo_guarda_cambios(entorno):
    _, repo, _ = entorno
    # A tiene 2.05 -> 2.10 en el historial y 2.10 como cuota final: 2 filas para su "1", no 3.
    filas = repo.con.execute(
        """SELECT COUNT(*) FROM odds_history o JOIN bookmakers b ON b.id = o.bookmaker_id
           JOIN markets m ON m.id = o.market_id JOIN matches p ON p.id = m.match_id
           WHERE p.fuente_evento = 'ev1' AND b.nombre = 'A' AND o.resultado = '1'"""
    ).fetchone()[0]
    assert filas == 2


def test_alias_reusa_el_mismo_equipo(entorno):
    _, repo, _ = entorno
    assert repo.conteos()["teams"] == 4  # Alianza Lima y Universitario aparecen dos veces


# ---------------------------------------------------------------- API
def test_sin_clave_o_con_clave_falsa(entorno):
    cliente, _, _ = entorno
    r = cliente.get("/v1/leagues", headers={"X-API-Key": ""})
    assert r.status_code == 401 and r.json()["codigo"] == "sin_clave"
    r = cliente.get("/v1/leagues", headers={"X-API-Key": "sk_falsa"})
    assert r.status_code == 403 and r.json()["codigo"] == "clave_invalida"


def test_ligas_y_partidos_paginados(entorno):
    cliente, _, _ = entorno
    assert cliente.get("/v1/leagues").json()[0] == {
        "id": "peru-liga-1", "name": "Liga 1", "country": "Perú", "level": 1, "current_season": "current", "matches": 3}
    p1 = cliente.get("/v1/leagues/peru-liga-1/matches?limit=2").json()
    assert [m["kickoff_utc"][:10] for m in p1["items"]] == ["2026-12-13", "2026-12-08"]
    p2 = cliente.get(f"/v1/leagues/peru-liga-1/matches?limit=2&cursor={p1['next_cursor']}").json()
    assert [m["home"]["name"] for m in p2["items"]] == ["Sporting Cristal"] and p2["next_cursor"] is None
    filtrado = cliente.get("/v1/leagues/peru-liga-1/matches?date_from=2026-12-01&date_to=2026-12-10").json()
    assert [m["score"] for m in filtrado["items"]] == [{"home": 0, "away": 1}]
    assert cliente.get("/v1/leagues/peru-liga-1/matches?cursor=roto").json()["codigo"] == "solicitud_invalida"
    assert cliente.get("/v1/leagues/liga-x/matches").status_code == 404


def test_detalle_con_origen_y_mercados(entorno):
    cliente, _, _ = entorno
    d = cliente.get("/v1/matches/1").json()
    assert d["status"] == "FT" and d["provenance"]["source"] == "oddsportal" and d["provenance"]["prototype_only"]
    assert d["markets"] == [{"key": "1x2", "name": "1X2", "period": "FullTime", "status": "cerrado"}]


def test_cuotas_mejor_margen_y_arbitraje(entorno):
    cliente, _, _ = entorno
    d = cliente.get("/v1/matches/1/odds?market=1x2").json()
    assert list(d["best"]) == ["1", "X", "2"]
    assert d["best"]["1"] == {"odds": 2.2, "bookmaker": "B"}  # las 9.00 de C están bloqueadas
    casas = {c["name"]: c for c in d["bookmakers"]}
    assert casas["A"]["margin"] == pytest.approx(1 / 2.1 + 1 / 3.3 + 1 / 3.8 - 1, abs=1e-4)
    assert casas["B"]["margin"] is None and casas["C"]["blocked"] == ["1", "X", "2"]
    assert d["arbitrage"]["exists"] is False
    assert sum(d["implied_probability"].values()) == pytest.approx(1, abs=1e-3)
    r = cliente.get("/v1/matches/1/odds?market=corners")
    assert r.status_code == 404 and r.json()["detalle"] == {"disponibles": ["1x2"]}


def test_historial_por_casa_y_hora(entorno):
    cliente, _, _ = entorno
    puntos = cliente.get("/v1/matches/1/odds/history?bookmaker=A").json()["points"]
    del_local = [(p["odds"], p["observed_at"]) for p in puntos if p["outcome"] == "1"]
    assert del_local == [(2.05, "2026-12-13T17:00:00+00:00"), (2.1, "2026-12-13T21:00:00+00:00")]
    tarde = cliente.get("/v1/matches/1/odds/history?bookmaker=A&date_from=2026-12-13T20:00:00Z").json()["points"]
    assert all(p["observed_at"] >= "2026-12-13T20:00:00+00:00" for p in tarde)


def test_buscar_equipos_exacto_prefijo_y_aproximado(entorno):
    cliente, _, _ = entorno
    assert cliente.get("/v1/teams?q=Club Alianza Lima").json()[0]["match"] == "exacta"
    assert cliente.get("/v1/teams?q=sporting").json()[0]["name"] == "Sporting Cristal"
    aprox = cliente.get("/v1/teams?q=Universitareo").json()
    assert aprox == [{"id": 2, "name": "Universitario", "country": "Perú", "match": "aproximada", "distance": 1}]
    assert cliente.get("/v1/teams?q=a").status_code == 422


def test_fuentes_y_uso(entorno):
    cliente, _, _ = entorno
    fuente = cliente.get("/v1/sources").json()[0]
    assert fuente["usage"] == "prototipo" and fuente["last_run"]["estado"] == "ok"
    uso = cliente.get("/v1/me/usage").json()
    assert uso["key_name"] == "pruebas" and uso["total_requests"] == 2 and uso["limit_per_minute"] == 120


def test_pagina_e_icono_sin_clave(entorno):
    cliente, _, _ = entorno
    icono = cliente.get("/favicon.ico", headers={"X-API-Key": ""})
    assert icono.status_code == 200 and icono.headers["content-type"].startswith("image/svg+xml")
    assert 'rel="icon"' in cliente.get("/app").text


def test_limite_de_peticiones_con_cubeta(entorno):
    cliente, _, reloj = entorno
    cliente.app.state.cubeta = CubetaFichas(capacidad=5, por_minuto=60, reloj=reloj)
    for restantes in [4, 3, 2, 1, 0]:
        r = cliente.get("/v1/leagues")
        assert r.status_code == 200 and r.headers["RateLimit-Remaining"] == str(restantes)
    r = cliente.get("/v1/leagues")
    assert r.status_code == 429 and r.json()["codigo"] == "limite_excedido" and r.headers["Retry-After"] == "1"
    reloj.t += 1  # 60 por minuto = 1 ficha por segundo
    assert cliente.get("/v1/leagues").status_code == 200


def test_cubeta_no_pasa_de_su_capacidad():
    reloj = Reloj()
    cubeta = CubetaFichas(capacidad=3, por_minuto=60, reloj=reloj)
    reloj.t = 1000
    assert cubeta.tomar(1).restantes == 2  # no acumula más de 3 aunque pase el tiempo
    assert cubeta.tomar(2).restantes == 2  # cada clave tiene su propia cubeta


# ---------------------------------------------------------------- página
def test_como_funciona_explica_todos_los_experimentos(entorno, tmp_path, monkeypatch):
    from API.experimentos import EXPERIMENTOS
    from API.servidor import rutas_plataforma as rutas

    cliente = TestClient(entorno[0].app)  # sin clave: la sección se ve antes de iniciar sesión
    pagina = cliente.get("/app").text
    assert [e["id"] for e in EXPERIMENTOS if f'{{ id: "{e["id"]}"' not in pagina] == []
    medidas = cliente.get("/app/experimentos.json").json()
    assert {e["id"] for e in medidas["experimentos"]} == {e["id"] for e in EXPERIMENTOS}
    assert "Informe de experimentos" in cliente.get("/app/experimentos").text
    monkeypatch.setattr(rutas, "DATOS", tmp_path)  # todavía sin medir
    assert cliente.get("/app/experimentos.json").status_code == 404
