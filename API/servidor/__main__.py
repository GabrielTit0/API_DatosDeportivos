r"""Levanta la API: .venv\Scripts\python -m API.servidor [--puerto 8000] [--recargar]"""

import argparse

import uvicorn

parser = argparse.ArgumentParser(description="Servidor de la API REST v1")
parser.add_argument("--puerto", type=int, default=8000)
parser.add_argument("--recargar", action="store_true", help="reiniciar al cambiar el código (desarrollo)")
args = parser.parse_args()
print(f"Documentación: http://127.0.0.1:{args.puerto}/docs")
uvicorn.run("API.servidor.app:crear_app", factory=True, host="127.0.0.1", port=args.puerto, reload=args.recargar)
