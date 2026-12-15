r"""Claves de la API (X-API-Key).

    .venv\Scripts\python -m API.claves crear "Grupo 2"     # muestra la clave una sola vez
    .venv\Scripts\python -m API.claves listar
    .venv\Scripts\python -m API.claves desactivar 3
"""

import argparse

from API.db import conectar
from API.db.repositorio import Repositorio


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="accion", required=True)
    crear = sub.add_parser("crear")
    crear.add_argument("nombre")
    sub.add_parser("listar")
    desactivar = sub.add_parser("desactivar")
    desactivar.add_argument("id", type=int)
    args = parser.parse_args()

    repo = Repositorio(conectar())
    if args.accion == "crear":
        clave = repo.crear_clave(args.nombre)
        print(f"Clave para {args.nombre} (guárdala: no se vuelve a mostrar):\n{clave}")
    elif args.accion == "listar":
        for f in repo.con.execute("SELECT id, nombre, plan, activa, peticiones, ultimo_uso FROM api_keys"):
            print(dict(f))
    else:
        repo.con.execute("UPDATE api_keys SET activa = 0 WHERE id = ?", (args.id,))
        repo.con.commit()
        print(f"Clave {args.id} desactivada")


if __name__ == "__main__":
    main()
