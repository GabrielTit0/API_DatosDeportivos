r"""Prueba de extremo a extremo: reproducción -> WebSocket -> cliente, midiendo la latencia (RNF-01).

Con el servidor ya levantado (python -m API.servidor), en otra terminal:
    .venv\Scripts\python -m API.tiempo_real.latencia --partido 1

Crea (o reutiliza) un usuario de medición, inicia una reproducción, se suscribe por WebSocket y, por cada
mensaje, mide cuánto pasó desde que el sistema recibió el cambio (received_at) hasta que llegó al
cliente. También corta la conexión a la mitad y se reconecta con last_id, para comprobar que no se
pierde ningún mensaje. Escribe datos/latencia.json. El requisito es p95 <= 2 s.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
from datetime import UTC, datetime
from pathlib import Path

import httpx
import websockets

USUARIO = {"email": "medicion-latencia@example.com", "password": "medicion-12345", "adult": True}


def _ms(desde: str) -> float:
    return (datetime.now(UTC) - datetime.fromisoformat(desde)).total_seconds() * 1000


async def medir(base: str, partido: int, velocidad: float, previa: float) -> dict:
    async with httpx.AsyncClient(base_url=base, timeout=30) as http:
        await http.post("/v1/auth/register", json=USUARIO)  # 409 si ya existe: da igual
        r = await http.post("/v1/auth/login", json={k: USUARIO[k] for k in ("email", "password")})
        r.raise_for_status()
        token = r.json()["token"]
        rep = (await http.post("/v1/replays", headers={"Authorization": f"Bearer {token}"},
                               json={"match_id": partido, "speed": velocidad, "prematch_seconds": previa, "var": True})).json()
    match_id, duracion = rep["match_id"], rep["duration_s"]
    url = base.replace("http", "ws", 1) + f"/v1/ws?token={token}"
    latencias, envio, ids, ultimo = [], [], [], None
    reconectado = {"faltaban": None, "pendientes": 0}
    foto_id = {"id": None}

    async def escuchar(ws, hasta_s: float | None) -> bool:
        nonlocal ultimo
        inicio = asyncio.get_running_loop().time()
        while True:
            restante = None if hasta_s is None else hasta_s - (asyncio.get_running_loop().time() - inicio)
            if restante is not None and restante <= 0:
                return False
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(), timeout=restante or 120))
            except TimeoutError:
                return False
            if m["type"] == "resume":
                reconectado["faltaban"] = reconectado["pendientes"] = m["missed"]
            if m["type"] == "snapshot" and foto_id["id"] is None:
                foto_id["id"] = m["id"]  # lo anterior a la foto ya viene dentro de ella
            if m.get("match_id") == match_id and m["type"] in ("odds", "status", "event", "market", "signal"):
                if reconectado["pendientes"]:  # recuperado tras la reconexión: no cuenta como latencia en vivo
                    reconectado["pendientes"] -= 1
                else:
                    latencias.append(_ms(m["received_at"]))
                    envio.append((datetime.fromisoformat(m["sent_at"]) - datetime.fromisoformat(m["received_at"])).total_seconds() * 1000)
                ids.append(m["id"])
                ultimo = m["id"]
                if m["type"] == "status" and m["data"]["status"] == "SETTLED":
                    return True

    async with websockets.connect(url) as ws:
        await ws.recv()  # hello
        await ws.send(json.dumps({"subscribe": [match_id]}))
        await escuchar(ws, previa * 0.4)  # se corta a propósito en plena previa de cuotas
    await asyncio.sleep(previa * 0.3)  # mientras tanto se siguen produciendo eventos
    async with websockets.connect(url) as ws:
        await ws.recv()
        await ws.send(json.dumps({"subscribe": [match_id], "last_id": ultimo}))
        terminado = await escuchar(ws, None)
    # Control: pedir el flujo completo y comparar con lo recibido en las dos conexiones.
    todos = []
    async with websockets.connect(url) as ws:
        await ws.recv()
        await ws.send(json.dumps({"subscribe": [match_id], "last_id": "0-0"}))
        while True:
            try:
                m = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
            except TimeoutError:
                break
            if m.get("match_id") == match_id and m.get("id") and m["type"] != "snapshot":
                if foto_id["id"] is None or tuple(map(int, m["id"].split("-"))) > tuple(map(int, foto_id["id"].split("-"))):
                    todos.append(m["id"])

    orden = sorted(latencias)
    p = lambda q: round(orden[min(len(orden) - 1, int(q * len(orden)))], 1)  # noqa: E731
    return {
        "fecha_utc": datetime.now(UTC).isoformat(timespec="seconds"), "partido_original": partido,
        "reproduccion": match_id, "velocidad": velocidad, "mensajes_en_vivo": len(latencias), "mensajes_recibidos": len(ids), "terminado": terminado,
        "latencia_ms": {"p50": p(0.5), "p95": p(0.95), "max": round(orden[-1], 1), "media": round(statistics.mean(orden), 1)},
        "envio_servidor_ms": {"p50": round(statistics.median(envio), 1), "p95": round(sorted(envio)[int(0.95 * len(envio))], 1)},
        "reconexion": {"mensajes_recuperados": reconectado["faltaban"], "ids_repetidos": len(ids) - len(set(ids)),
                       "eventos_en_el_flujo": len(todos), "perdidos": len(set(todos) - set(ids)),
                       "ids_en_orden": ids == sorted(ids, key=lambda i: tuple(map(int, i.split("-"))))},
        "cumple_rnf_01": p(0.95) <= 2000,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Mide la latencia de extremo a extremo (RNF-01)")
    parser.add_argument("--base", default="http://127.0.0.1:8000")
    parser.add_argument("--partido", type=int, default=1, help="id de un partido jugado con cuotas")
    parser.add_argument("--velocidad", type=float, default=120)
    parser.add_argument("--previa", type=float, default=30)
    args = parser.parse_args()
    informe = asyncio.run(medir(args.base, args.partido, args.velocidad, args.previa))
    Path("datos").mkdir(exist_ok=True)
    Path("datos/latencia.json").write_text(json.dumps(informe, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(informe, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
