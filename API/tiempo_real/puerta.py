"""Puerta WebSocket (documento, secc. 8.4 y 9.4; RF-15).

Protocolo de WS /v1/ws (autenticación con ?api_key=..., ?token=... o la cabecera X-API-Key):
    cliente -> {"subscribe": [1042], "last_id": "1765812345678-0"}   last_id es opcional
    cliente -> {"unsubscribe": [1042]}
    servidor -> {"type": "snapshot", "match_id": 1042, "id": ..., "data": {...}}   foto del estado
    servidor -> {"type": "odds" | "status" | "event" | "market" | "signal", "id": ..., "data": {...}}
    servidor -> {"type": "bet", ...}   solo al dueño de la apuesta
Cada mensaje lleva received_at (cuando el sistema recibió el cambio) y sent_at (cuando sale por el socket),
para medir la latencia (RNF-01).

Sin last_id, el cliente recibe primero la foto y luego los eventos. Con last_id (al reconectarse) recibe
solo los eventos que le faltan, O(k); si el tope del flujo ya los descartó, recibe la foto.

Las conexiones de cada partido viven en una tabla hash match_id -> conjunto de conexiones, así publicar
un evento cuesta O(suscriptores de ese partido). Máximo 10 suscripciones por clave o usuario (C12).
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from fastapi import WebSocket, WebSocketDisconnect

from API.tiempo_real.centro import CentroPartidos
from API.tiempo_real.flujo import Evento, FlujoEventos

MAX_SUSCRIPCIONES = 10


def _ahora_ms() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@dataclass(eq=False)
class Conexion:
    ws: WebSocket
    identidad: tuple[str, int]  # ("clave", id) o ("usuario", id)
    cola: asyncio.Queue = field(default_factory=asyncio.Queue)
    partidos: set[int] = field(default_factory=set)


class Puerta:
    def __init__(self, centro: CentroPartidos, flujo: FlujoEventos, max_suscripciones: int = MAX_SUSCRIPCIONES):
        self.centro = centro
        self.flujo = flujo
        self.max_suscripciones = max_suscripciones
        self.por_partido: dict[int, set[Conexion]] = {}
        self.por_usuario: dict[int, set[Conexion]] = {}
        self.suscripciones: dict[tuple[str, int], int] = {}  # identidad -> suscripciones activas
        self.enviados = 0
        flujo.oyentes.append(self.publicar)

    # ------------------------------------------------------------ productores
    def publicar(self, evento: Evento) -> None:
        mensaje = evento.mensaje()
        for conexion in self.por_partido.get(evento.match_id, ()):
            conexion.cola.put_nowait(mensaje)

    def avisar_usuario(self, user_id: int, mensaje: dict[str, Any]) -> None:
        mensaje = {**mensaje, "received_at": _ahora_ms()}
        for conexion in self.por_usuario.get(user_id, ()):
            conexion.cola.put_nowait(mensaje)

    # ------------------------------------------------------------ conexión
    async def atender(self, ws: WebSocket, identidad: tuple[str, int]) -> None:
        await ws.accept()
        conexion = Conexion(ws, identidad)
        if identidad[0] == "usuario":
            self.por_usuario.setdefault(identidad[1], set()).add(conexion)
        emisor = asyncio.create_task(self._emitir(conexion))
        try:
            await ws.send_json({"type": "hello", "max_subscriptions": self.max_suscripciones,
                                "sent_at": _ahora_ms()})
            while True:
                pedido = await ws.receive_json()
                if not isinstance(pedido, dict):
                    conexion.cola.put_nowait({"type": "error", "message": "Se esperaba un objeto JSON"})
                    continue
                if "subscribe" in pedido:
                    self._suscribir(conexion, pedido.get("subscribe") or [], pedido.get("last_id"))
                if "unsubscribe" in pedido:
                    for match_id in pedido.get("unsubscribe") or []:
                        self._quitar(conexion, int(match_id))
                if "ping" in pedido:
                    conexion.cola.put_nowait({"type": "pong", "ping": pedido["ping"]})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            for match_id in list(conexion.partidos):
                self._quitar(conexion, match_id)
            if identidad[0] == "usuario":
                self.por_usuario.get(identidad[1], set()).discard(conexion)
            emisor.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await emisor

    def _suscribir(self, conexion: Conexion, partidos: list[Any], ultimo_id: str | None) -> None:
        """Sin esperas (await) en medio: ningún evento puede colarse entre la foto y los pendientes."""
        for valor in partidos:
            try:
                match_id = int(valor)
                self.centro.ciclo(match_id)
            except (ValueError, TypeError, KeyError):
                conexion.cola.put_nowait({"type": "error", "message": f"No existe el partido {valor}"})
                continue
            if match_id in conexion.partidos:
                continue
            if conexion.identidad[0] == "usuario" and self.centro.reservado(match_id):
                conexion.cola.put_nowait({"type": "error", "code": "resultado_oculto",
                                          "message": "Reproduce el partido para ver cómo terminó"})
                continue
            if self.suscripciones.get(conexion.identidad, 0) >= self.max_suscripciones:
                conexion.cola.put_nowait({"type": "error", "code": "limite_suscripciones",
                                          "message": f"Máximo {self.max_suscripciones} suscripciones por clave"})
                break
            conexion.partidos.add(match_id)
            self.suscripciones[conexion.identidad] = self.suscripciones.get(conexion.identidad, 0) + 1
            self.por_partido.setdefault(match_id, set()).add(conexion)
            pendientes, incompleto = self.flujo.leer_desde(match_id, ultimo_id) if ultimo_id else ([], True)
            if not ultimo_id or incompleto:
                conexion.cola.put_nowait({"type": "snapshot", "match_id": match_id,
                                          "id": self.flujo.ultimo_id(match_id), "data": self.centro.foto(match_id),
                                          "received_at": _ahora_ms()})
            else:
                conexion.cola.put_nowait({"type": "resume", "match_id": match_id, "missed": len(pendientes),
                                          "received_at": _ahora_ms()})
                for evento in pendientes:
                    conexion.cola.put_nowait(evento.mensaje())

    def _quitar(self, conexion: Conexion, match_id: int) -> None:
        if match_id in conexion.partidos:
            conexion.partidos.discard(match_id)
            self.suscripciones[conexion.identidad] -= 1
            self.por_partido.get(match_id, set()).discard(conexion)

    async def _emitir(self, conexion: Conexion) -> None:
        while True:
            mensaje = await conexion.cola.get()
            await conexion.ws.send_json({**mensaje, "sent_at": _ahora_ms()})
            self.enviados += 1
