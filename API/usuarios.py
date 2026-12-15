r"""Usuarios de la plataforma de apuestas simuladas.

    .venv\Scripts\python -m API.usuarios listar
    .venv\Scripts\python -m API.usuarios admin ana@example.com     # puede validar y corregir resultados

Los usuarios se registran solos en http://127.0.0.1:8000/app (o con POST /v1/auth/register).
"""

import argparse

from API.db import conectar
from API.plataforma.cuentas import Plataforma


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="accion", required=True)
    sub.add_parser("listar")
    admin = sub.add_parser("admin")
    admin.add_argument("correo")
    args = parser.parse_args()

    plataforma = Plataforma(conectar())
    if args.accion == "listar":
        for f in plataforma.con.execute("SELECT id, correo, rol, creado_utc FROM users ORDER BY id"):
            print({**dict(f), "saldo": plataforma.saldo(f["id"])})
    elif plataforma.hacer_admin(args.correo):
        print(f"{args.correo} ahora es administrador")
    else:
        print(f"No existe el usuario {args.correo}")


if __name__ == "__main__":
    main()
