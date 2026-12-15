"""Recolector: trae partidos y cuotas de una fuente y los guarda en la base de datos.

Ejecutar desde la carpeta Version5:
    .venv\\Scripts\\python -m API.recolector                      # últimos 10 partidos de la Liga 1
    .venv\\Scripts\\python -m API.recolector --partidos 30 --historial 3
    .venv\\Scripts\\python -m API.recolector --desde-crudos        # sin internet: reprocesa datos/crudos/*.json
    .venv\\Scripts\\python -m API.recolector --temporada          # todos los resultados de la temporada (sin cuotas)

Cada ejecución queda en collector_runs y cada respuesta original en raw_payloads (RF-04, RNF-03).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
from pathlib import Path

import oddsharvester

from API.db import conectar
from API.db.repositorio import Repositorio
from API.fuentes import OddsHarvesterFuente, crear_fuente

LIGA = "peru-liga-1"
PAIS = "Perú"
MERCADOS = ["1x2", "over_under_2_5", "btts"]
EQUIPO_INICIAL = "tSWpiWmI"  # Alianza Lima en OddsPortal: desde él se recorren todos los rivales


async def recolectar(repo: Repositorio, partidos: int, historial: int, liga: str = LIGA) -> dict:
    """Trae los últimos `partidos` resultados y, para los `historial` más recientes, el historial de cuotas."""
    fuente: OddsHarvesterFuente = crear_fuente("oddsharvester")
    run_id = repo.iniciar_ejecucion(fuente.nombre, oddsharvester.__version__)
    filas = 0
    try:
        lista = await fuente.proximos_partidos(liga, mercados=MERCADOS)
        lista += await fuente.resultados(liga, "current", mercados=MERCADOS, limite=partidos)
        for p in lista[:historial] if historial else []:
            # El detalle con historial reemplaza al partido sin historial.
            con_historial = await fuente.partido(p.url, liga, mercados=["1x2"], historial=True)
            if con_historial:
                lista.append(con_historial)
        for p in lista:
            _, nuevas = repo.guardar_partido(p, run_id, PAIS)
            filas += nuevas
        for crudo in fuente.crudos:
            repo.guardar_crudo(run_id, crudo)
        repo.terminar_ejecucion(run_id, "ok", filas)
    except Exception as e:
        repo.terminar_ejecucion(run_id, "error", filas, f"{type(e).__name__}: {e}")
        raise
    return {"ejecucion": run_id, "partidos": len(lista), "cuotas_nuevas": filas}


async def temporada(repo: Repositorio, liga: str = LIGA) -> dict:
    """Resultados de toda la temporada (para ajustar el modelo de goles), sin cuotas."""
    fuente: OddsHarvesterFuente = crear_fuente("oddsharvester")
    run_id = repo.iniciar_ejecucion(fuente.nombre, oddsharvester.__version__)
    try:
        partidos = await fuente.resultados_temporada(liga, EQUIPO_INICIAL)
        for p in partidos:
            repo.guardar_partido(p, run_id, PAIS)
        for crudo in fuente.crudos:
            repo.guardar_crudo(run_id, crudo)
        repo.terminar_ejecucion(run_id, "ok", len(partidos))
    except Exception as e:
        repo.terminar_ejecucion(run_id, "error", 0, f"{type(e).__name__}: {e}")
        raise
    return {"ejecucion": run_id, "resultados": len(partidos)}


def desde_crudos(repo: Repositorio, carpeta: Path, liga: str = LIGA) -> dict:
    """Reprocesa las respuestas originales guardadas en archivos, sin internet."""
    fuente = OddsHarvesterFuente(carpeta_crudos=None)
    archivos = sorted(carpeta.glob("*.json"))
    run_id = repo.iniciar_ejecucion(fuente.nombre, oddsharvester.__version__)
    partidos = filas = 0
    for archivo in archivos:
        crudo = json.loads(archivo.read_text(encoding="utf-8"))
        if crudo.get("comando") == "search_team":  # filas de búsqueda: mezclan ligas; se reprocesan con --temporada
            continue
        for fila in crudo.get("filas", []):
            if "home_team" not in fila:  # filas de "solo enlaces"
                continue
            _, nuevas = repo.guardar_partido(fuente.desde_crudo(fila, liga), run_id, PAIS)
            partidos += 1
            filas += nuevas
        repo.guardar_crudo(run_id, {"fuente": fuente.nombre, "obtenido_utc": crudo.get("obtenido_utc"), **crudo})
    repo.terminar_ejecucion(run_id, "ok", filas)
    return {"ejecucion": run_id, "archivos": len(archivos), "partidos": partidos, "cuotas_nuevas": filas}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--partidos", type=int, default=10, help="resultados de la temporada a traer (10)")
    parser.add_argument("--historial", type=int, default=1, help="partidos más recientes con historial de cuotas (1)")
    parser.add_argument("--desde-crudos", action="store_true", help="reprocesar datos/crudos sin internet")
    parser.add_argument("--temporada", action="store_true", help="todos los resultados de la temporada, sin cuotas")
    parser.add_argument("--db", help="ruta de la base (por defecto datos/api.db)")
    args = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)

    repo = Repositorio(conectar(args.db))
    if args.desde_crudos:
        resumen = desde_crudos(repo, Path("datos/crudos"))
    elif args.temporada:
        resumen = asyncio.run(temporada(repo))
    else:
        resumen = asyncio.run(recolectar(repo, args.partidos, args.historial))
    print("Listo:", resumen)
    print("En la base:", repo.conteos())


if __name__ == "__main__":
    main()
