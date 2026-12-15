"""Plataforma de apuestas simuladas (documento, secc. 9.6; CU-07, CU-08 y CU-11; RF-17 a RF-19).

Es una simulación académica con créditos ficticios, sin dinero real (decisión D1, Ley N.º 31557).
- Al registrarse cada usuario recibe 1000 créditos, como un movimiento de saldo.
- El saldo nunca se guarda: es la suma de wallet_moves, así cada crédito y débito queda explicado.
- La apuesta guarda la cuota fijada al aceptarla; los cambios posteriores no la afectan.
- Al pasar el partido a SETTLED se liquida cada apuesta y se escribe en settlement_log.
- Una corrección del resultado agrega filas nuevas (settlement_log con corrige_a y un movimiento que
  compensa); nunca edita las anteriores.
"""

from __future__ import annotations

import hashlib
import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from API.db.repositorio import ahora, hash_clave, iso
from API.valor.resultados import ganador

SALDO_INICIAL = 1000.0
MONTO_MINIMO = 1.0
MONTO_MAXIMO = 200.0
LIMITE_DIARIO = 500.0  # suma de montos apostados en un día de Lima
DURACION_SESION = timedelta(days=7)
LIMA = ZoneInfo("America/Lima")


class ErrorPlataforma(Exception):
    def __init__(self, estado: int, codigo: str, mensaje: str, detalle: Any = None):
        super().__init__(mensaje)
        self.estado, self.codigo, self.mensaje, self.detalle = estado, codigo, mensaje, detalle


def hash_contrasena(contrasena: str, sal: bytes | None = None) -> str:
    """scrypt (función de la biblioteca estándar, lenta a propósito) con una sal aleatoria por usuario."""
    sal = sal or secrets.token_bytes(16)
    h = hashlib.scrypt(contrasena.encode(), salt=sal, n=2**14, r=8, p=1)
    return f"{sal.hex()}${h.hex()}"


def verificar_contrasena(contrasena: str, guardado: str) -> bool:
    sal, _ = guardado.split("$")
    return secrets.compare_digest(hash_contrasena(contrasena, bytes.fromhex(sal)), guardado)


@dataclass
class Apuesta:
    id: int
    match_id: int
    mercado: str
    resultado: str
    monto: float
    cuota: float
    casa: str | None


class Plataforma:
    def __init__(
        self,
        con: sqlite3.Connection,
        estado_mercado: Callable[[int], str] | None = None,
        avisar: Callable[[int, dict[str, Any]], None] | None = None,
    ):
        self.con = con
        # Quién sabe si el mercado está abierto: la máquina de estados (inyectada por el servidor).
        self.estado_mercado = estado_mercado or (
            lambda market_id: con.execute("SELECT estado FROM markets WHERE id = ?", (market_id,)).fetchone()[0])
        self.avisar = avisar or (lambda user_id, mensaje: None)  # mensaje "bet" por WebSocket solo al dueño

    # ------------------------------------------------------------ usuarios y sesiones
    def registrar(self, correo: str, contrasena: str, mayor_de_edad: bool) -> int:
        correo = correo.strip().lower()
        if not mayor_de_edad:
            raise ErrorPlataforma(422, "mayoria_de_edad", "Para usar la plataforma hay que declarar ser mayor de edad")
        if len(contrasena) < 8:
            raise ErrorPlataforma(422, "contrasena_corta", "La contraseña debe tener al menos 8 caracteres")
        if "@" not in correo or "." not in correo.split("@")[-1]:
            raise ErrorPlataforma(422, "correo_invalido", "El correo no es válido")
        try:
            with self.con:
                user_id = self.con.execute(
                    "INSERT INTO users (correo, hash_contrasena, mayor_de_edad, creado_utc) VALUES (?, ?, 1, ?)",
                    (correo, hash_contrasena(contrasena), ahora()),
                ).lastrowid
                self._mover(user_id, SALDO_INICIAL, "saldo_inicial", None)
        except sqlite3.IntegrityError:
            raise ErrorPlataforma(409, "correo_registrado", "Ese correo ya está registrado") from None
        return user_id

    def iniciar_sesion(self, correo: str, contrasena: str) -> tuple[str, sqlite3.Row]:
        fila = self.con.execute("SELECT * FROM users WHERE correo = ?", (correo.strip().lower(),)).fetchone()
        if fila is None or not verificar_contrasena(contrasena, fila["hash_contrasena"]):
            raise ErrorPlataforma(401, "credenciales", "Correo o contraseña incorrectos")
        token = "ses_" + secrets.token_urlsafe(32)
        momento = datetime.now(UTC)
        with self.con:
            self.con.execute("INSERT INTO sessions (hash_token, user_id, creada_utc, expira_utc) VALUES (?, ?, ?, ?)",
                             (hash_clave(token), fila["id"], iso(momento), iso(momento + DURACION_SESION)))
        return token, fila

    def usuario_de_token(self, token: str) -> sqlite3.Row | None:
        return self.con.execute(
            """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.hash_token = ? AND s.expira_utc > ?""", (hash_clave(token), ahora())).fetchone()

    def cerrar_sesion(self, token: str) -> None:
        with self.con:
            self.con.execute("DELETE FROM sessions WHERE hash_token = ?", (hash_clave(token),))

    def hacer_admin(self, correo: str) -> bool:
        with self.con:
            return self.con.execute("UPDATE users SET rol = 'admin' WHERE correo = ?", (correo.lower(),)).rowcount == 1

    # ------------------------------------------------------------ saldo
    def _mover(self, user_id: int, monto: float, motivo: str, referencia: int | None) -> None:
        self.con.execute("INSERT INTO wallet_moves (user_id, monto, motivo, referencia, creado_utc) VALUES (?, ?, ?, ?, ?)",
                         (user_id, round(monto, 2), motivo, referencia, ahora()))

    def saldo(self, user_id: int) -> float:
        return round(self.con.execute("SELECT COALESCE(SUM(monto), 0) FROM wallet_moves WHERE user_id = ?",
                                      (user_id,)).fetchone()[0], 2)

    def movimientos(self, user_id: int, limite: int = 50) -> list[sqlite3.Row]:
        return self.con.execute("SELECT * FROM wallet_moves WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                                (user_id, limite)).fetchall()

    def apostado_hoy(self, user_id: int) -> float:
        hoy = datetime.now(LIMA).replace(hour=0, minute=0, second=0, microsecond=0)
        return self.con.execute(
            "SELECT COALESCE(SUM(monto), 0) FROM bets WHERE user_id = ? AND creada_utc >= ?", (user_id, iso(hoy))
        ).fetchone()[0]

    # ------------------------------------------------------------ apuestas (CU-07)
    def mejor_cuota(self, market_id: int, resultado: str) -> tuple[float, str] | None:
        """La plataforma ofrece la mejor cuota vigente entre las casas, sin las bloqueadas."""
        fila = self.con.execute(
            """SELECT cuota_decimal, casa FROM (
                   SELECT o.cuota_decimal, o.bloqueada, b.nombre AS casa, ROW_NUMBER() OVER (
                       PARTITION BY o.bookmaker_id ORDER BY o.observada_utc DESC, o.id DESC) AS n
                   FROM odds_history o JOIN bookmakers b ON b.id = o.bookmaker_id
                   WHERE o.market_id = ? AND o.resultado = ?)
               WHERE n = 1 AND bloqueada = 0 ORDER BY cuota_decimal DESC LIMIT 1""", (market_id, resultado)).fetchone()
        return (fila["cuota_decimal"], fila["casa"]) if fila else None

    def apostar(self, user_id: int, match_id: int, mercado: str, resultado: str, monto: float, cuota_vista: float) -> Apuesta:
        monto = round(monto, 2)
        m = self.con.execute("SELECT * FROM markets WHERE match_id = ? AND clave = ? ORDER BY periodo LIMIT 1",
                             (match_id, mercado)).fetchone()
        if m is None:
            raise ErrorPlataforma(404, "no_encontrado", f"El partido {match_id} no tiene el mercado {mercado}")
        estado = self.estado_mercado(m["id"])
        if estado != "abierto":
            raise ErrorPlataforma(409, "mercado_no_abierto", f"El mercado está {estado}: no acepta apuestas",
                                  {"estado": estado})
        if not MONTO_MINIMO <= monto <= MONTO_MAXIMO:
            raise ErrorPlataforma(422, "monto_fuera_de_limite",
                                  f"El monto debe estar entre {MONTO_MINIMO:g} y {MONTO_MAXIMO:g} créditos")
        hoy = self.apostado_hoy(user_id)
        if hoy + monto > LIMITE_DIARIO:
            raise ErrorPlataforma(422, "limite_diario", f"Límite diario de {LIMITE_DIARIO:g} créditos",
                                  {"apostado_hoy": hoy, "disponible_hoy": round(LIMITE_DIARIO - hoy, 2)})
        saldo = self.saldo(user_id)
        if monto > saldo:
            raise ErrorPlataforma(422, "saldo_insuficiente", "El monto supera el saldo", {"saldo": saldo})
        vigente = self.mejor_cuota(m["id"], resultado)
        if vigente is None:
            raise ErrorPlataforma(404, "no_encontrado", f"No hay cuota para el resultado {resultado}")
        cuota, casa = vigente
        if cuota < cuota_vista:  # bajó: el apostador debe confirmar la nueva (CU-07, paso 4)
            raise ErrorPlataforma(409, "cuota_cambio", "La cuota bajó; confirma con la nueva",
                                  {"cuota_nueva": cuota, "cuota_vista": cuota_vista})
        with self.con:
            bet_id = self.con.execute(
                """INSERT INTO bets (user_id, match_id, market_id, resultado, monto, cuota_fijada, casa_referencia, creada_utc)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (user_id, match_id, m["id"], resultado, monto, cuota, casa, ahora())
            ).lastrowid
            self._mover(user_id, -monto, "apuesta", bet_id)
        apuesta = Apuesta(bet_id, match_id, mercado, resultado, monto, cuota, casa)
        self.avisar(user_id, {"type": "bet", "data": {"event": "aceptada", **self.apuesta(bet_id)}})
        return apuesta

    def apuesta(self, bet_id: int) -> dict[str, Any]:
        f = self.con.execute(
            """SELECT b.*, k.clave AS mercado, tl.nombre_oficial AS local, tv.nombre_oficial AS visita
               FROM bets b JOIN markets k ON k.id = b.market_id JOIN matches m ON m.id = b.match_id
               JOIN teams tl ON tl.id = m.local_id JOIN teams tv ON tv.id = m.visita_id WHERE b.id = ?""",
            (bet_id,)).fetchone()
        pago = self.con.execute("SELECT pago FROM settlement_log WHERE bet_id = ? ORDER BY id DESC LIMIT 1",
                                (bet_id,)).fetchone()
        return {"id": f["id"], "match_id": f["match_id"], "match": f"{f['local']} vs {f['visita']}",
                "market": f["mercado"], "outcome": f["resultado"], "stake": f["monto"], "odds": f["cuota_fijada"],
                "bookmaker_reference": f["casa_referencia"], "status": f["estado"], "created_at": f["creada_utc"],
                "settled_at": f["liquidada_utc"], "payout": pago["pago"] if pago else None,
                "potential_payout": round(f["monto"] * f["cuota_fijada"], 2)}

    def apuestas(self, user_id: int, limite: int = 50) -> list[dict[str, Any]]:
        ids = self.con.execute("SELECT id FROM bets WHERE user_id = ? ORDER BY id DESC LIMIT ?", (user_id, limite))
        return [self.apuesta(r["id"]) for r in ids.fetchall()]

    # ------------------------------------------------------------ liquidación (RF-19)
    def _resultado_apuesta(self, apuesta: sqlite3.Row, estado_partido: str, gl: int | None, gv: int | None) -> tuple[str, float]:
        if estado_partido == "POSTPONED" or gl is None or gv is None:
            return "anulada", apuesta["monto"]  # se devuelve el monto
        gana = ganador(apuesta["clave"], gl, gv)
        if gana is None:
            return "anulada", apuesta["monto"]
        return ("ganada", round(apuesta["monto"] * apuesta["cuota_fijada"], 2)) if gana == apuesta["resultado"] else ("perdida", 0.0)

    def liquidar(self, match_id: int, fuente_validacion: str) -> list[dict[str, Any]]:
        """Liquida las apuestas pendientes del partido con su marcador. Devuelve una fila por apuesta."""
        p = self.con.execute("SELECT estado, goles_local, goles_visita FROM matches WHERE id = ?", (match_id,)).fetchone()
        pendientes = self.con.execute(
            """SELECT b.*, k.clave FROM bets b JOIN markets k ON k.id = b.market_id
               WHERE b.match_id = ? AND b.estado = 'pendiente'""", (match_id,)).fetchall()
        hechas = []
        momento = ahora()
        with self.con:
            for b in pendientes:
                resultado, pago = self._resultado_apuesta(b, p["estado"], p["goles_local"], p["goles_visita"])
                self.con.execute(
                    """INSERT INTO settlement_log (bet_id, resultado, pago, estado_partido, marcador, fuente_validacion, hora_utc)
                       VALUES (?, ?, ?, ?, ?, ?, ?)""",
                    (b["id"], resultado, pago, p["estado"], f"{p['goles_local']}-{p['goles_visita']}", fuente_validacion, momento))
                self.con.execute("UPDATE bets SET estado = ?, liquidada_utc = ? WHERE id = ?", (resultado, momento, b["id"]))
                if pago:
                    self._mover(b["user_id"], pago, "pago" if resultado == "ganada" else "devolucion", b["id"])
                hechas.append({"bet_id": b["id"], "user_id": b["user_id"], "result": resultado, "payout": pago})
        for h in hechas:
            self.avisar(h["user_id"], {"type": "bet", "data": {"event": "liquidada", **self.apuesta(h["bet_id"])}})
        return hechas

    def corregir(self, match_id: int, goles_local: int, goles_visita: int, fuente_validacion: str) -> list[dict[str, Any]]:
        """El resultado cambió después de liquidar: filas nuevas que corrigen, sin tocar las anteriores."""
        with self.con:
            self.con.execute("UPDATE matches SET goles_local = ?, goles_visita = ? WHERE id = ?",
                             (goles_local, goles_visita, match_id))
        p = self.con.execute("SELECT estado FROM matches WHERE id = ?", (match_id,)).fetchone()
        apuestas = self.con.execute(
            """SELECT b.*, k.clave, (SELECT id FROM settlement_log s WHERE s.bet_id = b.id ORDER BY id DESC LIMIT 1) AS ultima
               FROM bets b JOIN markets k ON k.id = b.market_id WHERE b.match_id = ? AND b.estado != 'pendiente'""",
            (match_id,)).fetchall()
        cambios = []
        momento = ahora()
        with self.con:
            for b in apuestas:
                previa = self.con.execute("SELECT * FROM settlement_log WHERE id = ?", (b["ultima"],)).fetchone()
                resultado, pago = self._resultado_apuesta(b, p["estado"], goles_local, goles_visita)
                if resultado == previa["resultado"]:
                    continue
                self.con.execute(
                    """INSERT INTO settlement_log (bet_id, resultado, pago, estado_partido, marcador, fuente_validacion,
                                                   hora_utc, corrige_a) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (b["id"], resultado, pago, p["estado"], f"{goles_local}-{goles_visita}", fuente_validacion,
                     momento, previa["id"]))
                self.con.execute("UPDATE bets SET estado = ?, liquidada_utc = ? WHERE id = ?", (resultado, momento, b["id"]))
                diferencia = round(pago - previa["pago"], 2)
                if diferencia:
                    self._mover(b["user_id"], diferencia, "correccion", b["id"])
                cambios.append({"bet_id": b["id"], "user_id": b["user_id"], "before": previa["resultado"],
                                "after": resultado, "adjustment": diferencia})
        for c in cambios:
            self.avisar(c["user_id"], {"type": "bet", "data": {"event": "corregida", **self.apuesta(c["bet_id"])}})
        return cambios

    def liquidaciones(self, match_id: int | None = None, limite: int = 100) -> list[sqlite3.Row]:
        condicion, valores = ("WHERE b.match_id = ?", [match_id]) if match_id else ("", [])
        return self.con.execute(
            f"""SELECT s.*, b.user_id, b.match_id FROM settlement_log s JOIN bets b ON b.id = s.bet_id
                {condicion} ORDER BY s.id DESC LIMIT ?""", (*valores, limite)).fetchall()
