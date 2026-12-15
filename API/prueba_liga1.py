"""Primera prueba: Liga 1 de Perú desde Python, sin terminal de OddsHarvester.

Ejecutar desde la carpeta Version5:
    .venv\\Scripts\\python -m API.prueba_liga1
"""

import asyncio
import json
import logging
from dataclasses import asdict
from pathlib import Path

from API.fuentes import crear_fuente

LIGA = "peru-liga-1"
MERCADOS = ["1x2", "over_under_2_5", "btts"]
LIMITE = 5  # partidos a detallar en la prueba (la temporada completa tarda varios minutos)


def mejores_cuotas(partido):
    """Mejor cuota por (mercado, resultado) con una tabla hash: O(n) sobre las cuotas."""
    mejor: dict[tuple[str, str], tuple[float, str]] = {}
    for c in partido.cuotas:
        clave = (c.submercado, c.resultado)
        if clave not in mejor or c.decimal > mejor[clave][0]:
            mejor[clave] = (c.decimal, c.casa)
    return mejor


async def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    fuente = crear_fuente("oddsharvester")

    print(f"== Próximos partidos de {LIGA} ==")
    proximos = await fuente.proximos_partidos(LIGA, mercados=["1x2"])
    print(f"{len(proximos)} partidos por jugar" + (" (la liga está en receso)" if not proximos else ""))

    print(f"\n== Últimos {LIMITE} resultados de la temporada actual ==")
    partidos = await fuente.resultados(LIGA, "current", mercados=MERCADOS, limite=LIMITE)
    for p in partidos:
        inicio = p.inicio_utc.strftime("%Y-%m-%d %H:%M UTC") if p.inicio_utc else "fecha ?"
        print(f"\n{inicio}  {p.local} {p.goles_local}-{p.goles_visitante} {p.visitante}  ({len(p.cuotas)} cuotas)")
        for (sub, res), (cuota, casa) in sorted(mejores_cuotas(p).items()):
            print(f"   mejor {sub:<18} {res:<10} {cuota:>6.2f}  {casa}")

    salida = Path("datos/liga1_resultados.json")
    salida.parent.mkdir(exist_ok=True)
    salida.write_text(
        json.dumps([asdict(p) for p in partidos], ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    print(f"\nGuardado en {salida} (normalizado) y en datos/crudos/ (respuesta original).")


if __name__ == "__main__":
    asyncio.run(main())
