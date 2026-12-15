"""Pruebas sin red de la capa de fuentes, el análisis y la normalización.

Ejecutar desde Version5:  .venv\\Scripts\\python -m pytest -q tests
"""

from datetime import UTC, datetime

import pytest

from API import analisis
from API.fuentes import OddsHarvesterFuente
from API.fuentes.oddsharvester_fuente import a_decimal, a_utc
from API.normalizacion import ArbolBK, TablaAlias, levenshtein, normalizar

CRUDO = {
    "scraped_date": "2026-12-14 03:00:00 UTC",
    "match_date": "2026-12-13 22:00:00 UTC",
    "season": "current",
    "match_link": "https://www.oddsportal.com/football/h2h/x/#abc",
    "home_team": "Alianza Lima",
    "away_team": "Universitario",
    "home_score": "1",
    "away_score": "1",
    "1x2_market": [
        {"1": "2.10", "X": "3.30", "2": "3.80", "bookmaker_name": "A", "period": "FullTime", "submarket_name": "1X2",
         "odds_history_data": [
             {"odds_history": [{"timestamp": "2026-12-13T12:00:00", "odds": 2.05},
                               {"timestamp": "2026-12-13T16:00:00", "odds": 2.10}], "opening_odds": None},
             {"odds_history": [], "opening_odds": None},
             {"odds_history": [], "opening_odds": None}]},
        {"1": "2.20", "X": "3.10", "2": "-", "bookmaker_name": "B", "period": "FullTime", "submarket_name": "1X2"},
        {"1": "9.00", "X": "9.00", "2": "9.00", "bookmaker_name": "C", "period": "FullTime",
         "blocked_outcomes": ["1", "X", "2"], "submarket_name": "1X2"},
    ],
}


@pytest.mark.parametrize(("valor", "esperado"), [("2.40", 2.4), ("7/5", 2.4), ("+140", 2.4), ("-250", 1.4), ("-", None)])
def test_a_decimal_convierte_los_tres_formatos(valor, esperado):
    assert a_decimal(valor) == esperado


def test_a_utc_lee_utc_y_hora_local_de_lima():
    assert a_utc("2026-12-13 22:00:00 UTC") == datetime(2026, 12, 13, 22, tzinfo=UTC)
    assert a_utc("2026-12-13T17:00:00", "America/Lima") == datetime(2026, 12, 13, 22, tzinfo=UTC)


def test_adaptador_normaliza_partido_cuotas_e_historial():
    p = OddsHarvesterFuente(carpeta_crudos=None)._a_partido(CRUDO, "peru-liga-1")
    assert (p.local, p.goles_local, p.goles_visitante, p.jugado) == ("Alianza Lima", 1, 1, True)
    assert p.inicio_utc == datetime(2026, 12, 13, 22, tzinfo=UTC)
    assert len(p.cuotas) == 8  # la cuota "-" de B se descarta
    assert sum(c.bloqueada for c in p.cuotas) == 3
    assert [m.hora_utc.hour for m in p.historial] == [17, 21]  # 12:00 y 16:00 en Lima
    assert p.origen.fuente == "oddsharvester" and p.origen.prototipo


def test_mejores_cuotas_margen_y_probabilidades():
    p = OddsHarvesterFuente(carpeta_crudos=None)._a_partido(CRUDO, "peru-liga-1")
    mejor = analisis.mejores_cuotas(p, "1X2")
    assert mejor[("1X2", "1")] == (2.2, "B")  # las 9.00 de C están bloqueadas and mejor[("1X2", "2")] == (3.8, "A")
    cuotas_a = analisis.cuotas_por_casa(p, "1X2")["A"]
    assert analisis.margen(cuotas_a) == pytest.approx(1 / 2.1 + 1 / 3.3 + 1 / 3.8 - 1)
    assert sum(analisis.probabilidades(cuotas_a).values()) == pytest.approx(1)
    assert list(analisis.margen_promedio_por_casa([p])) == ["A"]  # B no ofrece los tres resultados
    assert analisis.acierto_del_favorito([p]) == (0, 1)  # favorito local, terminó empate


def test_normalizar_quita_tildes_signos_y_sufijos():
    assert normalizar("Club Alianza Lima") == "alianza lima"
    assert normalizar("ALIANZA LIMA F.C.") == "alianza lima"
    assert normalizar("Deportivo Garcilaso") == "garcilaso"


def test_levenshtein():
    assert levenshtein("universitario", "universitareo") == 1
    assert levenshtein("", "abc") == 3


def test_arbol_bk_encuentra_lo_mismo_que_la_busqueda_lineal():
    palabras = ["alianza lima", "universitario", "sporting cristal", "cienciano", "melgar", "huancayo", "cusco"]
    arbol = ArbolBK()
    for p in palabras:
        arbol.insertar(p)
    for consulta in ["alianza lma", "universitareo", "melgar", "xyz"]:
        lineal = sorted((levenshtein(consulta, p), p) for p in palabras if levenshtein(consulta, p) <= 2)
        assert arbol.buscar(consulta, 2) == lineal


def test_tabla_alias_exacto_y_aproximado():
    tabla = TablaAlias()
    tabla.agregar("Alianza Lima", "Club Alianza Lima")
    tabla.agregar("Universitario")
    assert tabla.resolver("ALIANZA LIMA FC") == ("Alianza Lima", [])
    assert tabla.resolver("Universitareo") == (None, [(1, "Universitario")])
