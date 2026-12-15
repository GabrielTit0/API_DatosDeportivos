"""Ciclo de vida del partido (documento, secc. 9.5; EdA 10, Figura 1).

La máquina de estados es una tabla de transiciones: estado -> estados a los que puede pasar.
Validar un cambio es buscar en esa tabla hash, O(1). "ANTERIOR" significa volver al estado de juego
en el que estaba el partido antes de un VAR o una suspensión.
"""

from __future__ import annotations

from dataclasses import dataclass, field

ANTERIOR = "ANTERIOR"

TRANSICIONES: dict[str, frozenset[str]] = {
    "NS": frozenset({"LIVE_1H", "POSTPONED", "SUSPENDED"}),
    "LIVE_1H": frozenset({"HT", "VAR", "SUSPENDED"}),
    "HT": frozenset({"LIVE_2H", "SUSPENDED"}),
    "LIVE_2H": frozenset({"FT", "ET", "VAR", "SUSPENDED"}),
    "ET": frozenset({"PEN", "FT", "VAR", "SUSPENDED"}),
    "PEN": frozenset({"FT"}),
    "VAR": frozenset({"GOAL_CANCELLED", ANTERIOR}),
    "GOAL_CANCELLED": frozenset({ANTERIOR}),
    "FT": frozenset({"SETTLED"}),
    "SETTLED": frozenset(),  # una corrección no cambia el estado: crea registros nuevos
    "SUSPENDED": frozenset({ANTERIOR, "NS", "POSTPONED"}),
    "POSTPONED": frozenset({"NS"}),
}
EN_JUEGO = frozenset({"LIVE_1H", "LIVE_2H", "ET", "PEN"})
DESCRIPCION = {
    "NS": "Sin empezar", "LIVE_1H": "Primer tiempo", "HT": "Entretiempo", "LIVE_2H": "Segundo tiempo",
    "ET": "Tiempo extra", "PEN": "Penales", "VAR": "Revisión VAR", "GOAL_CANCELLED": "Gol anulado",
    "FT": "Terminado", "SETTLED": "Liquidado", "SUSPENDED": "Suspendido", "POSTPONED": "Postergado",
}


def estado_mercados(estado: str, cuotas_en_vivo: bool = False) -> str:
    """Efecto de cada estado en los mercados (tabla de la secc. 9.5)."""
    if estado == "NS":
        return "abierto"
    if estado in EN_JUEGO or estado in ("HT", "GOAL_CANCELLED"):
        return "abierto" if cuotas_en_vivo else "suspendido"  # sin cuotas en vivo no se puede apostar
    if estado in ("FT", "SETTLED"):
        return "cerrado"
    return "suspendido"  # VAR, SUSPENDED, POSTPONED


class TransicionInvalida(ValueError):
    def __init__(self, desde: str, hacia: str):
        permitidos = sorted(TRANSICIONES.get(desde, ()))
        super().__init__(f"No se puede pasar de {desde} a {hacia}; desde {desde} se puede ir a {permitidos}")
        self.desde, self.hacia, self.permitidos = desde, hacia, permitidos


@dataclass
class Gol:
    equipo: str  # "local" o "visita"
    minuto: int
    simulado: bool = False


@dataclass
class CicloPartido:
    estado: str = "NS"
    anterior: str | None = None  # estado de juego al que se vuelve después de VAR o suspensión
    goles: list[Gol] = field(default_factory=list)
    cuotas_en_vivo: bool = False

    @property
    def marcador(self) -> tuple[int, int]:
        return (sum(g.equipo == "local" for g in self.goles), sum(g.equipo == "visita" for g in self.goles))

    @property
    def mercados(self) -> str:
        return estado_mercados(self.estado, self.cuotas_en_vivo)

    def puede(self, hacia: str) -> bool:
        permitidos = TRANSICIONES.get(self.estado, frozenset())
        return hacia in permitidos or (ANTERIOR in permitidos and hacia == self.anterior)

    def pasar(self, hacia: str) -> tuple[str, str]:
        """Cambia de estado si la tabla lo permite. Devuelve (estado anterior, estado nuevo). O(1)."""
        if hacia == ANTERIOR:
            hacia = self.anterior or "NS"
        if not self.puede(hacia):
            raise TransicionInvalida(self.estado, hacia)
        desde = self.estado
        if hacia in ("VAR", "SUSPENDED") and desde not in ("VAR", "GOAL_CANCELLED", "SUSPENDED"):
            self.anterior = desde  # recordar a dónde volver
        self.estado = hacia
        return desde, hacia

    def gol(self, equipo: str, minuto: int, simulado: bool = False) -> Gol:
        if self.estado not in EN_JUEGO:
            raise TransicionInvalida(self.estado, "gol")
        g = Gol(equipo, minuto, simulado)
        self.goles.append(g)
        return g

    def anular_gol(self) -> Gol:
        """En VAR: pasa a GOAL_CANCELLED, quita el último gol y deja el marcador como antes."""
        if not self.goles:
            raise ValueError("No hay gol que anular")
        self.pasar("GOAL_CANCELLED")
        return self.goles.pop()


class CadenaCondicionales:
    """Versión ingenua para el experimento: recorre una lista de reglas (desde, hacia) hasta encontrar la buscada."""

    def __init__(self, reglas: list[tuple[str, str]]):
        self.reglas = reglas

    def puede(self, desde: str, hacia: str) -> bool:
        for d, h in self.reglas:
            if d == desde and h == hacia:
                return True
        return False
