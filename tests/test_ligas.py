"""Pruebas sin red de las ligas nuevas: catálogo, adaptador de football-data, equipos homónimos y modelo por liga."""

import asyncio
import io
import random
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from API.db import conectar
from API.db.repositorio import Repositorio
from API.fuentes import FUENTES, FootballDataFuente
from API.fuentes import football_data_fuente as fd
from API.ligas import LIGAS
from API.recolector import recolectar_csv
from API.servidor.app import crear_app
from API.servidor.seguridad import CubetaFichas
from API.valor.procesador import Procesador

AHORA = datetime(2026, 12, 28, 12, tzinfo=UTC)
COLUMNAS = ("Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,B365H,B365D,B365A,PSH,PSD,PSA,MaxH,MaxD,MaxA,BFEH,BFED,BFEA,"
            "B365CH,B365CD,B365CA,B365>2.5,B365<2.5,B365C>2.5,B365C<2.5")
PREMIER = [
    "E0,19/12/2026,15:00,Man United,Arsenal,2,1,H,2.50,3.40,2.80,2.55,3.45,2.85,9,9,9,8,8,8,2.60,3.40,2.70,1.80,2.00,1.75,2.10",
    "E0,22/12/2026,20:00,Arsenal,Man United,0,0,D,1.60,4.00,5.50,,,,9,9,9,,,,1.60,4.10,5.25,1.70,2.15,,",
]
PROXIMOS = ["E0,30/12/2026,20:00,Man United,Nott'm Forest,,,,1.70,3.80,4.75,1.72,3.85,4.90,,,,,,,,,,1.85,1.95,,",
            "SP1,30/12/2026,20:00,Betis,Sevilla,,,,2.0,3.4,3.8,,,,,,,,,,,,,,,,"]
ARGENTINA = ["Country,League,Season,Date,Time,Home,Away,HG,AG,Res,PSCH,PSCD,PSCA,MaxCH,MaxCD,MaxCA",
             "Argentina,Liga Profesional,2025,01/12/2025,23:00,Arsenal,Lanus,1,0,H,2.4,3.1,3.2,3,4,5",
             "Argentina,Liga Profesional,2026,05/12/2026,23:00,Lanus,Arsenal,3,1,H,1.9,3.2,4.5,3,4,5"]


class _Hoy(datetime):
    @classmethod
    def now(cls, tz=None):
        return AHORA.astimezone(tz) if tz else AHORA.replace(tzinfo=None)


@pytest.fixture
def csvs(tmp_path, monkeypatch):
    import os

    monkeypatch.setattr(fd, "datetime", _Hoy)
    textos = {"E0_2026.csv": [COLUMNAS, *PREMIER], "fixtures.csv": [COLUMNAS, *PROXIMOS], "ARG.csv": ARGENTINA}
    for nombre, lineas in textos.items():
        # utf-8-sig: el archivo real empieza con la marca BOM
        (tmp_path / nombre).write_text("\n".join(lineas) + "\n", encoding="utf-8-sig")
        os.utime(tmp_path / nombre, (AHORA.timestamp(), AHORA.timestamp()))
    return tmp_path


def _repo(tmp_path) -> Repositorio:
    return Repositorio(conectar(tmp_path / "api.db"))


# ---------------------------------------------------------------- catálogo
def test_catalogo_usa_fuentes_que_existen_y_llega_a_la_base(tmp_path):
    assert all(liga.fuente in FUENTES for liga in LIGAS.values())
    ids = [f["id"] for f in _repo(tmp_path).ligas()]
    assert ids == [*LIGAS, "demo-replay"] and ids[0] == "peru-liga-1"


# ---------------------------------------------------------------- adaptador
def test_resultados_con_cuota_previa_y_de_cierre(csvs):
    p, q = asyncio.run(FootballDataFuente(csvs, descargar=False).resultados("england-premier-league"))
    assert (p.local, p.visitante, p.goles_local, p.goles_visitante, p.temporada) == ("Man United", "Arsenal", 2, 1, "2026-2027")
    assert p.inicio_utc == datetime(2026, 12, 19, 15, tzinfo=UTC)
    assert {c.casa for c in p.cuotas} == {"Bet365", "Pinnacle"}  # ni Max ni la bolsa de Betfair
    vigente = {(c.casa, c.resultado): c.decimal for c in p.cuotas if c.mercado == "1x2"}
    assert vigente["Bet365", "1"] == 2.6 and vigente["Pinnacle", "1"] == 2.55  # cierre si hay; si no, la previa
    movs = [(m.hora_utc, m.decimal) for m in p.historial if (m.submercado, m.casa, m.resultado) == ("1X2", "Bet365", "1")]
    assert movs == [(datetime(2026, 12, 18, 16, tzinfo=UTC), 2.5), (datetime(2026, 12, 19, 14, 59, tzinfo=UTC), 2.6)]
    assert q.origen.fuente == "football-data" and q.url.startswith("https://www.football-data.co.uk/mmz4281/2627/E0.csv#fd-")


def test_sky_bet_con_el_prefijo_del_archivo_real():
    # notes.txt dice SK, pero los archivos de 2026-27 traen SKB
    fila = {"SKBH": "2.10", "SKBD": "3.40", "SKBA": "3.60", "SKBCH": "2.20", "SKBCD": "3.40", "SKBCA": "3.50"}
    cuotas, _ = FootballDataFuente._cuotas(fila, AHORA, True, ["1x2"])
    assert {(c.casa, c.resultado, c.decimal) for c in cuotas} == {("Sky Bet", "1", 2.2), ("Sky Bet", "X", 3.4), ("Sky Bet", "2", 3.5)}


def test_descarta_la_lectura_mal_escrita_de_una_casa():
    # Caso real: Rennes - PSG, 23/08/2026. El PSG estaba cerca de 1.50 y dos casas figuran con más de 5.
    fila = {"SKBH": "4.50", "SKBD": "4.50", "SKBA": "5.25", "PPH": "1.50", "PPD": "1.50", "PPA": "5.00",
            "SKBCH": "6.50", "SKBCD": "4.75", "SKBCA": "1.44",
            "B365H": "6.50", "B365D": "4.75", "B365A": "1.44"}
    dudosas = []
    cuotas, historial = FootballDataFuente._cuotas(fila, AHORA, True, ["1x2"], dudosas)
    assert {(d["casa"], d["mercado"], d["cuotas"]["2"]) for d in dudosas} == {("Sky Bet", "1x2", 5.25), ("Paddy Power", "1x2", 5.0)}
    assert {c.decimal for c in cuotas if c.casa == "Sky Bet"} == {6.5, 4.75, 1.44}  # queda la de cierre
    assert {(m.casa, m.decimal) for m in historial if m.resultado == "2"} == {("Sky Bet", 1.44), ("Bet365", 1.44)}
    assert not {c for c in cuotas if c.casa == "Paddy Power"}  # solo tenía esa lectura
    assert not fd.lectura_dudosa({"1": 1.5, "X": 1.5}, 3)  # si falta un resultado no se puede juzgar


def test_no_descarta_una_casa_porque_el_promedio_del_archivo_este_mal():
    # Caso real: Necaxa - Guadalajara. El promedio dice 5.62 para el visitante; Bet365 tiene razón con 1.51.
    fila = {"AvgCH": "5.14", "AvgCD": "4.36", "AvgCA": "5.62", "B365CH": "5.25", "B365CD": "4.50", "B365CA": "1.51"}
    dudosas = []
    cuotas, _ = FootballDataFuente._cuotas(fila, AHORA, True, ["1x2"], dudosas)
    assert not dudosas and {c.decimal for c in cuotas} == {5.25, 4.5, 1.51}


@pytest.mark.parametrize(("inicio", "previa"), [
    ((2026, 12, 21, 20), (2026, 12, 18, 16)),  # lunes -> viernes
    ((2026, 12, 24, 20), (2026, 12, 22, 16)),  # jueves -> martes
    ((2026, 8, 22, 14), (2026, 8, 21, 15)),  # en verano las 16:00 de Londres son las 15:00 UTC
    ((2026, 12, 22, 15), (2026, 12, 22, 13)),  # nunca después de empezar
])
def test_hora_previa(inicio, previa):
    assert fd.hora_previa(datetime(*inicio, tzinfo=UTC)) == datetime(*previa, tzinfo=UTC)


def test_liga_extra_toma_la_ultima_temporada_del_archivo(csvs):
    fuente = FootballDataFuente(csvs, descargar=False)
    [actual] = asyncio.run(fuente.resultados("argentina-liga-profesional"))
    [anterior] = asyncio.run(fuente.resultados("argentina-liga-profesional", "anterior"))
    assert (actual.temporada, actual.goles_local, anterior.temporada) == ("2026", 3, "2025")
    assert asyncio.run(fuente.proximos_partidos("argentina-liga-profesional")) == []


def test_descarga_reintenta_si_el_sitio_no_responde(monkeypatch):
    intentos, pausas = [], []

    def abrir(pedido, timeout):
        intentos.append(pedido.full_url)
        if len(intentos) < 3:
            raise TimeoutError("sin respuesta")
        return io.BytesIO(b"Div,Date")

    monkeypatch.setattr(fd.urllib.request, "urlopen", abrir)
    monkeypatch.setattr(fd.time, "sleep", pausas.append)
    assert FootballDataFuente._bajar("https://example.com/E0.csv") == b"Div,Date"
    assert (len(intentos), pausas) == (3, [3, 10])


def test_falta_el_csv_explica_de_donde_bajarlo(csvs):
    with pytest.raises(FileNotFoundError, match="mmz4281/2627/SP1.csv"):
        asyncio.run(FootballDataFuente(csvs, descargar=False).resultados("spain-laliga"))
    with pytest.raises(ValueError):
        asyncio.run(FootballDataFuente(csvs, descargar=False).resultados("peru-liga-1"))


# ---------------------------------------------------------------- base de datos
def test_recolectar_no_duplica_y_una_liga_que_falla_no_detiene_a_las_demas(csvs, tmp_path):
    repo = _repo(tmp_path)
    ligas = ["england-premier-league", "spain-laliga", "argentina-liga-profesional"]
    r = asyncio.run(recolectar_csv(repo, ligas, FootballDataFuente(csvs, descargar=False), ["current"]))
    assert (r[0]["jugados"], r[0]["proximos"]) == (2, 1) and "error" in r[1] and r[2]["jugados"] == 1
    antes = repo.conteos()
    r = asyncio.run(recolectar_csv(repo, ligas, FootballDataFuente(csvs, descargar=False), ["current"]))
    despues = repo.conteos()
    assert r[0]["cuotas_nuevas"] == 0
    assert all(antes[t] == despues[t] for t in ("matches", "teams", "markets", "odds_history"))


def test_equipos_homonimos_de_paises_distintos_no_se_mezclan(csvs, tmp_path):
    repo = _repo(tmp_path)
    asyncio.run(recolectar_csv(repo, ["england-premier-league", "argentina-liga-profesional"],
                               FootballDataFuente(csvs, descargar=False), ["current"]))
    hallados = {(e["nombre"], e["pais"]) for e in repo.buscar_equipos("Arsenal")}
    assert hallados == {("Arsenal", "Inglaterra"), ("Arsenal (Argentina)", "Argentina")}
    # el nombre completo, la abreviatura y un error de tipeo llegan al mismo equipo
    ids = {repo.buscar_equipos(q)[0]["id"] for q in ("Manchester United", "Man United", "Manchester Unitde")}
    assert len(ids) == 1
    assert repo.con.execute("SELECT COUNT(*) FROM teams WHERE nombre_oficial = 'Manchester United'").fetchone()[0] == 1


def test_temporada_actual_y_filtro_por_temporada(csvs, tmp_path):
    repo = _repo(tmp_path)
    asyncio.run(recolectar_csv(repo, ["argentina-liga-profesional"], FootballDataFuente(csvs, descargar=False),
                               ["anterior", "current"]))
    cliente = TestClient(crear_app(str(tmp_path / "api.db"), CubetaFichas(capacidad=1000, por_minuto=1000)),
                         headers={"X-API-Key": repo.crear_clave("pruebas")})
    ligas = {x["id"]: x for x in cliente.get("/v1/leagues").json()}
    assert (ligas["argentina-liga-profesional"]["matches"], ligas["argentina-liga-profesional"]["current_season"]) == (2, "2026")
    assert ligas["peru-liga-1"]["current_season"] == "current"  # sin partidos: el valor del catálogo
    ruta = "/v1/leagues/argentina-liga-profesional/matches"
    assert len(cliente.get(ruta).json()["items"]) == 2
    assert [p["season"] for p in cliente.get(ruta + "?season=2026").json()["items"]] == ["2026"]


# ---------------------------------------------------------------- modelo y API
def _temporada(codigo: str, equipos: list[str], favorito: str) -> list[str]:
    """Todos contra todos, ida y vuelta (90 partidos); `favorito` gana siempre."""
    rnd, filas = random.Random(4), [COLUMNAS]
    cruces = [(a, b) for a in equipos for b in equipos if a != b]
    rnd.shuffle(cruces)
    for k, (a, b) in enumerate(cruces):
        gl, gv = (3, 0) if a == favorito else (0, 3) if b == favorito else (rnd.randrange(3), rnd.randrange(3))
        dia = datetime(2026, 8, 15) + timedelta(days=k)
        filas.append(f"{codigo},{dia:%d/%m/%Y},15:00,{a},{b},{gl},{gv},,2.5,3.4,2.8,2.55,3.45,2.85,,,,,,,2.6,3.4,2.7,1.8,2.0,1.75,2.1")
    return filas


def test_cada_liga_tiene_su_modelo_y_sus_senales(csvs, tmp_path):
    # Los mismos días en las dos ligas: antes, la caché por día mezclaba los modelos.
    ingleses, espanoles = ["Arsenal", "Chelsea", "Everton", "Leeds", "Fulham", "Burnley", "Brighton",
                "Sunderland", "Brentford", "Liverpool"], ["Barcelona", "Sevilla", "Valencia", "Getafe", "Osasuna", "Girona",
                "Mallorca", "Elche", "Levante", "Oviedo"]
    (csvs / "E0_2026.csv").write_text("\n".join(_temporada("E0", ingleses, "Arsenal")), encoding="utf-8")
    (csvs / "SP1_2026.csv").write_text("\n".join(_temporada("SP1", espanoles, "Getafe")), encoding="utf-8")
    repo = _repo(tmp_path)
    ligas = ["england-premier-league", "spain-laliga"]
    asyncio.run(recolectar_csv(repo, ligas, FootballDataFuente(csvs, descargar=False), ["current"]))
    procesador = Procesador(repo.con)
    for liga in ligas:
        assert procesador.procesar(liga)["ev"] > 0
    total = repo.conteos()["value_signals"]
    procesador.procesar("spain-laliga")  # repetir una liga no duplica sus señales ni toca las de la otra
    assert repo.conteos()["value_signals"] == total

    cliente = TestClient(crear_app(str(tmp_path / "api.db"), CubetaFichas(capacidad=1000, por_minuto=1000)),
                         headers={"X-API-Key": repo.crear_clave("pruebas")})
    for liga, equipos, mejor in zip(ligas, (ingleses, espanoles), ("Arsenal", "Getafe")):
        r = cliente.get(f"/v1/leagues/{liga}/ratings").json()
        nombres = [t["team"] for t in r["teams"]]
        assert set(nombres) == set(equipos) and nombres[0] == mejor
        partido = cliente.get(f"/v1/leagues/{liga}/matches?with_odds=true&status=FT").json()["items"][0]
        assert partido["provenance"]["source"] == "football-data.co.uk"
        assert cliente.get(f"/v1/matches/{partido['id']}/prediction?market=1x2").status_code == 200


def test_sin_senales_de_valor_para_un_equipo_con_pocos_partidos():
    from API.valor.modelo import ModeloDixonColes, Resultado

    equipos = ["Arsenal", "Chelsea", "Everton"]
    partidos = [Resultado(a, b, 1, 0, AHORA) for a in equipos for b in equipos if a != b] * 3
    m = ModeloDixonColes.ajustar([*partidos, Resultado("Hull", "Chelsea", 4, 0, AHORA)])
    assert (m.partidos_equipo["Arsenal"], m.partidos_equipo["Hull"]) == (12, 1)
    assert m.conoce("Chelsea", "Hull") and not m.confiable("Chelsea", "Hull") and m.confiable("Chelsea", "Arsenal")


def test_los_experimentos_usan_los_datos_de_todas_las_ligas(csvs, tmp_path):
    from API.experimentos import Semilla

    repo = _repo(tmp_path)
    asyncio.run(recolectar_csv(repo, ["england-premier-league", "argentina-liga-profesional"],
                               FootballDataFuente(csvs, descargar=False), ["current"]))
    semilla = Semilla(tmp_path / "api.db")
    assert semilla.ligas == 2 and len(semilla.cuotas) == repo.conteos()["odds_history"]
    assert {"Arsenal", "Arsenal (Argentina)"} <= set(semilla.nombres)
    assert Semilla(None).ligas == 0
