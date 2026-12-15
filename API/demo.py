"""Demo completa: todo lo que OddsHarvester puede dar para la Liga 1, usado desde Python.

Ejecutar desde la carpeta Version5:
    .venv\\Scripts\\python -m API.demo                 # recolecta en vivo (unos 6 minutos)
    .venv\\Scripts\\python -m API.demo --partidos 15   # más partidos de la temporada
    .venv\\Scripts\\python -m API.demo --sin-red       # repite la última demo desde datos/demo.json

Deja el informe en datos/demo.json y la página para presentar en datos/demo.html.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import time
from datetime import UTC, datetime
from pathlib import Path

import oddsharvester

from API import analisis
from API.demo_html import generar_html
from API.fuentes import OddsHarvesterFuente, crear_fuente
from API.normalizacion import TablaAlias, normalizar

LIGA = "peru-liga-1"
MERCADOS = ["1x2", "over_under_2_5", "btts"]
EQUIPO = "Alianza Lima"
DATOS = Path("datos")


def paso(texto: str) -> None:
    print(f"\n\033[1m== {texto} ==\033[0m", flush=True)


def _iso(fecha: datetime | None) -> str | None:
    return fecha.isoformat() if fecha else None


async def recolectar(n_partidos: int) -> dict:
    fuente: OddsHarvesterFuente = crear_fuente("oddsharvester")  # fábrica: nombre -> clase
    informe: dict = {
        "generado_utc": datetime.now(UTC).isoformat(),
        "fuente": "OddsPortal vía OddsHarvester " + oddsharvester.__version__ + " (prototipo)",
        "liga": LIGA,
        "tiempos": {},
    }

    def cronometrar(nombre: str, inicio: float) -> None:
        informe["tiempos"][nombre] = round(time.monotonic() - inicio, 1)

    # 1. Próximos partidos
    paso("1/6 Próximos partidos")
    t = time.monotonic()
    proximos = await fuente.proximos_partidos(LIGA, mercados=["1x2"])
    cronometrar("proximos", t)
    informe["proximos"] = len(proximos)
    print(f"{len(proximos)} partidos por jugar" + (" (la Liga 1 está en receso)" if not proximos else ""))

    # 2. Resultados de la temporada con varios mercados
    paso(f"2/6 Últimos {n_partidos} resultados de la temporada (mercados: {', '.join(MERCADOS)})")
    t = time.monotonic()
    partidos = await fuente.resultados(LIGA, "current", mercados=MERCADOS, limite=n_partidos)
    cronometrar("resultados", t)
    informe["partidos"] = []
    for p in partidos:
        casas_1x2 = analisis.cuotas_por_casa(p, "1X2")
        mejores_1x2 = {r: c for (s, r), (c, _) in analisis.mejores_cuotas(p, "1X2").items()}
        informe["partidos"].append(
            {
                "inicio_utc": _iso(p.inicio_utc),
                "local": p.local,
                "visitante": p.visitante,
                "goles_local": p.goles_local,
                "goles_visitante": p.goles_visitante,
                "url": p.url,
                "n_cuotas": len(p.cuotas),
                "n_casas": len(casas_1x2),
                "mejores": [
                    {"submercado": s, "resultado": r, "cuota": c, "casa": casa}
                    for (s, r), (c, casa) in sorted(analisis.mejores_cuotas(p).items())
                ],
                "prob_1x2": analisis.probabilidades(mejores_1x2) if len(mejores_1x2) == 3 else None,
            }
        )
        print(f"{p.local} {p.goles_local}-{p.goles_visitante} {p.visitante}: {len(p.cuotas)} cuotas")
    informe["margenes"] = [{"casa": c, "margen": m} for c, m in analisis.margen_promedio_por_casa(partidos).items()]
    aciertos, evaluados = analisis.acierto_del_favorito(partidos)
    informe["favorito"] = {"aciertos": aciertos, "evaluados": evaluados}

    # 3. Historial de cuotas del partido más reciente
    paso("3/6 Historial de cuotas del partido más reciente")
    t = time.monotonic()
    reciente = await fuente.partido(partidos[0].url, LIGA, mercados=["1x2"], historial=True) if partidos else None
    cronometrar("historial", t)
    if reciente:
        series = {r: analisis.series_historial(reciente, "1X2", r) for r in ("1", "X", "2")}
        informe["historial"] = {
            "partido": f"{reciente.local} vs {reciente.visitante}",
            "inicio_utc": _iso(reciente.inicio_utc),
            "n_puntos": len(reciente.historial),
            "series": {
                r: {casa: [[_iso(h), c] for h, c in puntos] for casa, puntos in por_casa.items()}
                for r, por_casa in series.items()
            },
        }
        print(f"{reciente.local} vs {reciente.visitante}: {len(reciente.historial)} cambios de cuota registrados")
        for casa, puntos in series["1"].items():
            print(f"   {casa:<14} gana local: apertura {puntos[0][1]:.2f} -> cierre {puntos[-1][1]:.2f}")

    # 4. Búsqueda de equipo, ficha y partidos
    paso(f"4/6 Equipo: {EQUIPO}")
    t = time.monotonic()
    encontrados = await fuente.buscar_equipos(EQUIPO)
    equipo = encontrados[0] if encontrados else None
    ficha = await fuente.ficha_equipo(equipo["team_id"]) if equipo else None
    sus_partidos = await fuente.partidos_de_equipo(equipo["team_id"]) if equipo else []
    cronometrar("equipo", t)
    informe["equipo"] = {
        "busqueda": [{"nombre": e["name"], "pais": e["country"], "team_id": e["team_id"]} for e in encontrados[:5]],
        "ficha": ficha,
        "partidos": sus_partidos[:10],
    }
    if ficha:
        print(f"{ficha['full_name']} — DT {ficha['coach']}, {ficha['venue']} ({ficha['town']})")
        print(f"   forma {ficha['form']}, goles a favor {ficha['avg_goals_scored']}, en contra {ficha['avg_goals_conceded']}")
    print(f"   {len(sus_partidos)} partidos recientes encontrados")

    # 5. Comunidad: lo que votaron los usuarios frente a lo que decía el mercado
    paso("5/6 Pronósticos de la comunidad")
    t = time.monotonic()
    if partidos:
        votos = await fuente.comunidad(partidos[0].url)
        mercado_1x2 = next((m for m in votos.get("markets", []) if m["market"] == "1X2"), None)
        informe["comunidad"] = {
            "partido": f"{partidos[0].local} vs {partidos[0].visitante}",
            "resultado": f"{partidos[0].goles_local}-{partidos[0].goles_visitante}",
            "votos": {o["outcome"]: o["votes_pct"] for o in mercado_1x2["outcomes"]} if mercado_1x2 else {},
            "mercado": informe["partidos"][0]["prob_1x2"],
        }
        print(f"{informe['comunidad']['partido']}: votos {informe['comunidad']['votos']}")
    cronometrar("comunidad", t)

    # 6. Normalización de nombres
    paso("6/6 Normalización de nombres de equipos")
    informe["alias"] = demo_alias(partidos, ficha)
    for e in informe["alias"]["ejemplos"]:
        print(f"   {e['entrada']!r:<22} -> {e['exacto'] or 'sin alias exacto'}  {e['candidatos'] or ''}")
    return informe


def demo_alias(partidos, ficha) -> dict:
    tabla = TablaAlias()
    for p in partidos:
        tabla.agregar(p.local)
        tabla.agregar(p.visitante)
    if ficha:
        tabla.agregar(ficha["name"], ficha["full_name"], ficha["list_name"])
    entradas = ["Club Alianza Lima", "ALIANZA LIMA FC", "Alianza Lma", "Universitareo", "Sportin Cristal", "Melgar"]
    ejemplos = []
    for entrada in entradas:
        tabla.arbol.comparaciones = 0
        exacto, candidatos = tabla.resolver(entrada)
        ejemplos.append(
            {
                "entrada": entrada,
                "normalizado": normalizar(entrada),
                "exacto": exacto,
                "candidatos": [f"{c} (a {d})" for d, c in candidatos],
                "comparaciones_bk": tabla.arbol.comparaciones if not exacto else 0,
            }
        )
    return {"n_alias": len(tabla.alias), "ejemplos": ejemplos}


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--partidos", type=int, default=8, help="partidos de la temporada a detallar (8)")
    parser.add_argument("--sin-red", action="store_true", help="usar datos/demo.json en vez de recolectar")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)

    DATOS.mkdir(exist_ok=True)
    archivo_json = DATOS / "demo.json"
    if args.sin_red:
        informe = json.loads(archivo_json.read_text(encoding="utf-8"))
    else:
        informe = await recolectar(args.partidos)
        archivo_json.write_text(json.dumps(informe, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    pagina = DATOS / "demo.html"
    pagina.write_text(generar_html(informe), encoding="utf-8")
    print(f"\nInforme: {archivo_json}   Página para presentar: {pagina.resolve()}")


if __name__ == "__main__":
    asyncio.run(main())
