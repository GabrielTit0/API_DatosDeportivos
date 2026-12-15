"""Pruebas sin red del motor de valor (fase 4): estructuras, modelo, procesador y rutas."""

import random
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest
from fastapi.testclient import TestClient

from API.db import conectar
from API.db.repositorio import Repositorio
from API.fuentes import OddsHarvesterFuente
from API.programador import ColaConsultas, ListaConsultas, frecuencia
from API.servidor.app import crear_app
from API.servidor.seguridad import CubetaFichas
from API.valor.alertas import DetectorMovimientos, VentanaIngenua, VentanaMonotona
from API.valor.cuotas import MejoresCuotas, arbitraje, kelly, mejores_ingenuo, proporcional, shin, valor_esperado
from API.valor.modelo import ModeloDixonColes, Resultado
from API.valor.procesador import Procesador

T0 = datetime(2026, 12, 1, tzinfo=UTC)


# ---------------------------------------------------------------- cuotas
def test_mejor_cuota_incremental_igual_a_la_ingenua():
    rnd = random.Random(7)
    m = MejoresCuotas()
    for _ in range(3000):
        casa, res = f"c{rnd.randrange(8)}", rnd.choice("1X2")
        m.actualizar(casa, res, None if rnd.random() < 0.1 else round(rnd.uniform(1.5, 5), 2))
        assert m.cuotas() == {r: c for r, (c, _) in mejores_ingenuo(m.vigentes).items()}
        assert all(m.vigentes[r][casa] == c for r, (c, casa) in m.mejor.items())  # en empates, cualquier casa vale
    assert 0 < m.recalculos < 3000


def test_arbitraje_asegura_el_mismo_retorno():
    a = arbitraje({"1": 2.6, "X": 4.0, "2": 3.6})
    assert a.existe and a.suma_inversas == pytest.approx(1 / 2.6 + 1 / 4 + 1 / 3.6)
    retornos = [a.reparto[r] * c for r, c in {"1": 2.6, "X": 4.0, "2": 3.6}.items()]
    assert retornos == pytest.approx([1 + a.ganancia] * 3)
    assert not arbitraje({"1": 2.0, "X": 3.3, "2": 3.6}).existe


def test_shin_quita_mas_margen_al_batacazo():
    cuotas = {"1": 1.25, "X": 6.0, "2": 11.0}
    p_shin, z = shin(cuotas)
    p_prop = proporcional(cuotas)
    assert sum(p_shin.values()) == pytest.approx(1) and 0 < z < 0.2
    assert p_shin["2"] < p_prop["2"] and p_shin["1"] > p_prop["1"]


def test_valor_esperado_y_kelly():
    assert valor_esperado(0.5, 2.2) == pytest.approx(0.1)
    assert kelly(0.5, 2.2) == pytest.approx(0.1 / 1.2)
    assert kelly(0.4, 2.2) == 0


# ---------------------------------------------------------------- alertas
def test_ventana_monotona_igual_a_la_ingenua():
    rnd = random.Random(3)
    mono, ing = VentanaMonotona(timedelta(minutes=10)), VentanaIngenua(timedelta(minutes=10))
    hora = T0
    for _ in range(2000):
        hora += timedelta(seconds=rnd.randrange(1, 120))
        v = round(rnd.uniform(1.5, 4), 2)
        assert mono.agregar(hora, v) == ing.agregar(hora, v)
    assert mono.operaciones <= 4 * 2000  # cada valor entra y sale una vez de cada cola


def test_detector_abre_y_cierra_una_alerta():
    d = DetectorMovimientos(minutos=10, umbral=0.08)
    hora = T0
    for v in [2.0, 2.02, 2.25, 2.3, 2.3, 2.3, 2.3, 2.3]:
        hora += timedelta(minutes=3)
        d.cambio("A", "1", hora, v)
    [alerta] = d.todas()
    assert alerta.direccion == "sube" and alerta.desde == 2.0 and alerta.hasta == 2.3
    assert not d.abiertas


# ---------------------------------------------------------------- programación
def test_monticulo_saca_en_el_mismo_orden_que_la_lista():
    rnd = random.Random(5)
    cola, lista = ColaConsultas(), ListaConsultas()
    for i in range(200):
        h = T0 + timedelta(seconds=rnd.randrange(10_000))
        cola.programar(f"t{i}", h)
        lista.programar(f"t{i}", h)
    for i in range(0, 200, 7):  # reprogramar algunas (borrado perezoso)
        h = T0 + timedelta(seconds=20_000 + i)
        cola.programar(f"t{i}", h)
        lista.programar(f"t{i}", h)
    fin = T0 + timedelta(days=1)
    orden_cola = [cola.siguiente(fin) for _ in range(200)]
    orden_lista = [lista.siguiente(fin) for _ in range(200)]
    assert orden_cola == orden_lista and cola.siguiente(fin) is None


def test_frecuencia_segun_cuanto_falta():
    assert frecuencia(T0 + timedelta(days=6), T0) == timedelta(days=1)
    assert frecuencia(T0 + timedelta(hours=1), T0) == timedelta(minutes=10)
    assert frecuencia(T0 - timedelta(minutes=30), T0) == timedelta(minutes=2)


# ---------------------------------------------------------------- modelo
EQUIPOS = {"Alianza Lima": 0.6, "Universitario": 0.4, "Sporting Cristal": 0.2, "Melgar": 0.0,
           "Cienciano": -0.3, "Grau": -0.6}


def _resultados(n: int = 120, semilla: int = 1) -> list[Resultado]:
    rnd, gen = random.Random(semilla), np.random.default_rng(semilla)
    salida = []
    for k in range(n):
        a, b = rnd.sample(list(EQUIPOS), 2)
        gl = gen.poisson(np.exp(0.15 + 0.25 + EQUIPOS[a] / 2 - EQUIPOS[b] / 2))
        gv = gen.poisson(np.exp(0.15 + EQUIPOS[b] / 2 - EQUIPOS[a] / 2))
        salida.append(Resultado(a, b, int(gl), int(gv), datetime(2026, 2, 1, tzinfo=UTC) + timedelta(days=2 * k)))
    return salida


def test_modelo_ordena_a_los_equipos_y_suma_uno():
    m = ModeloDixonColes.ajustar(_resultados())
    fuerza = {e: m.ataque[e] - m.defensa[e] for e in m.equipos}
    assert fuerza["Alianza Lima"] > fuerza["Melgar"] > fuerza["Grau"]
    assert m.ventaja_local > 0
    for mercado in m.probabilidades("Alianza Lima", "Grau").values():
        assert sum(mercado.values()) == pytest.approx(1)
    p = m.probabilidades("Alianza Lima", "Grau")["1x2"]
    assert p["1"] > p["2"]


def test_modelo_pide_datos_suficientes():
    with pytest.raises(ValueError):
        ModeloDixonColes.ajustar(_resultados(3))


# ---------------------------------------------------------------- procesador y API
FUTURO = {
    "scraped_date": "2026-12-20 03:00:00 UTC", "match_date": "2026-12-20 22:00:00 UTC", "season": "current",
    "match_link": "https://www.oddsportal.com/football/h2h/x/#final", "home_team": "Alianza Lima",
    "away_team": "Universitario", "home_score": None, "away_score": None,
    "1x2_market": [
        {"1": "2.60", "X": "3.40", "2": "3.00", "bookmaker_name": "A", "period": "FullTime", "submarket_name": "1X2",
         "odds_history_data": [
             {"odds_history": [{"timestamp": "2026-12-19T12:00:00", "odds": 2.30},
                               {"timestamp": "2026-12-19T12:05:00", "odds": 2.60}], "opening_odds": None},
             {"odds_history": [], "opening_odds": None}, {"odds_history": [], "opening_odds": None}]},
        {"1": "2.00", "X": "4.00", "2": "3.60", "bookmaker_name": "B", "period": "FullTime", "submarket_name": "1X2"},
    ],
}


@pytest.fixture
def cliente(tmp_path):
    ruta = tmp_path / "api.db"
    con = conectar(ruta)
    repo = Repositorio(con)
    fuente = OddsHarvesterFuente(carpeta_crudos=None)
    run = repo.iniciar_ejecucion("oddsharvester", "0.20.0")
    for i, r in enumerate(_resultados()):
        crudo = {"match_date": r.fecha.strftime("%Y-%m-%d %H:%M:%S UTC"), "season": "current",
                 "match_link": f"https://www.oddsportal.com/football/h2h/x/#r{i}", "home_team": r.local,
                 "away_team": r.visitante, "home_score": str(r.goles_local), "away_score": str(r.goles_visitante)}
        repo.guardar_partido(fuente.desde_crudo(crudo, "peru-liga-1"), run, "Perú")
    repo.guardar_partido(fuente.desde_crudo(FUTURO, "peru-liga-1"), run, "Perú")
    repo.terminar_ejecucion(run, "ok", 0)
    resumen = Procesador(con).procesar()
    app = crear_app(str(ruta), CubetaFichas(capacidad=1000, por_minuto=1000))
    final = con.execute("SELECT id FROM matches WHERE fuente_evento = 'final'").fetchone()[0]
    return TestClient(app, headers={"X-API-Key": repo.crear_clave("pruebas")}), resumen, final


def test_procesador_encuentra_las_tres_senales(cliente):
    _, resumen, _ = cliente
    assert resumen["arbitrage"] == 1 and resumen["alert"] == 1 and resumen["ev"] >= 1


def test_ruta_de_senales(cliente):
    c, _, final = cliente
    [arb] = c.get("/v1/signals", params={"type": "arbitrage"}).json()["items"]
    assert arb["match_id"] == final and arb["value"] == pytest.approx(1 / (1 / 2.6 + 1 / 4 + 1 / 3.6) - 1, abs=1e-5)
    assert arb["detail"]["cuotas"]["X"] == {"cuota": 4.0, "casa": "B"}
    [alerta] = c.get("/v1/signals", params={"type": "alert"}).json()["items"]
    assert (alerta["bookmaker"], alerta["outcome"], alerta["detail"]["direccion"]) == ("A", "1", "sube")
    pagina = c.get("/v1/signals", params={"limit": 1}).json()
    assert len(pagina["items"]) == 1 and pagina["next_cursor"]
    assert c.get("/v1/signals", params={"type": "otra"}).status_code == 422


def test_ruta_de_pronostico_y_fuerzas(cliente):
    c, _, final = cliente
    p = c.get(f"/v1/matches/{final}/prediction").json()
    assert p["trained_matches"] == 120 and list(p["outcomes"]) == ["1", "X", "2"]
    assert sum(o["model"] for o in p["outcomes"].values()) == pytest.approx(1, abs=1e-3)
    assert p["outcomes"]["X"]["best_odds"] == 4.0 and p["outcomes"]["X"]["bookmaker"] == "B"
    assert p["shin_z"] == 0  # con arbitraje no hay margen que quitar
    f = c.get("/v1/leagues/peru-liga-1/ratings").json()
    assert f["teams"][0]["team"] == "Alianza Lima" and f["teams"][-1]["team"] == "Grau"
    assert c.get(f"/v1/matches/{final}/prediction", params={"market": "btts"}).json()["outcomes"]["btts_yes"]["best_odds"] is None
