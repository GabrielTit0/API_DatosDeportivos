"""Motor de valor de un mercado, cambio por cambio (para el tiempo real y el modo de reproducción).

Junta las piezas de la fase 4: MejoresCuotas (O(1) por cambio), arbitraje sobre los máximos (O(r))
y el detector de movimientos con colas dobles monótonas (O(1) amortizado). Devuelve las señales que
aparecen o terminan con cada cambio, para mandarlas por el flujo del partido.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from API.valor.alertas import DetectorMovimientos
from API.valor.cuotas import MejoresCuotas, arbitraje


class MotorMercado:
    def __init__(self, resultados: set[str], minutos: float = 10, umbral: float = 0.08):
        self.resultados = resultados
        self.mejores = MejoresCuotas()
        self.detector = DetectorMovimientos(minutos, umbral)
        self.arbitraje_abierto: dict[str, Any] | None = None

    def cambio(self, casa: str, resultado: str, hora: datetime, cuota: float | None) -> list[dict[str, Any]]:
        """Aplica un cambio (cuota None = bloqueada) y devuelve las señales nuevas o terminadas."""
        return self.lote([(casa, resultado, cuota)], hora)

    def lote(self, cambios: list[tuple[str, str, float | None]], hora: datetime) -> list[dict[str, Any]]:
        """Cambios que llegaron juntos (misma hora): se aplican todos y recién se mira el arbitraje,
        para no ver un estado intermedio que nunca existió."""
        senales: list[dict[str, Any]] = []
        antes = dict(self.mejores.mejor)
        for casa, resultado, cuota in cambios:
            self.mejores.actualizar(casa, resultado, cuota)
            if cuota is not None:
                alerta = self.detector.cambio(casa, resultado, hora, cuota)
                if alerta:
                    senales.append({"type": "alert", "event": "start", "bookmaker": casa, "outcome": resultado,
                                    "value": round(alerta.variacion, 4),
                                    "detail": {"desde": alerta.desde, "hasta": alerta.hasta,
                                               "direccion": alerta.direccion}})
        cuotas = self.mejores.cuotas()
        if self.mejores.mejor != antes and len(cuotas) == len(self.resultados) >= 2:
            a = arbitraje(cuotas)
            if a.existe and self.arbitraje_abierto is None:
                self.arbitraje_abierto = {"desde": hora, "ganancia": a.ganancia}
                senales.append({"type": "arbitrage", "event": "start", "bookmaker": None, "outcome": None,
                                "value": round(a.ganancia, 6),
                                "detail": {"suma_inversas": round(a.suma_inversas, 6),
                                           "reparto": {r: round(v, 4) for r, v in a.reparto.items()},
                                           "cuotas": {r: {"cuota": c, "casa": k} for r, (c, k) in self.mejores.mejor.items()}}})
            elif not a.existe and self.arbitraje_abierto is not None:
                senales.append({"type": "arbitrage", "event": "end", "bookmaker": None, "outcome": None,
                                "value": round(self.arbitraje_abierto["ganancia"], 6),
                                "detail": {"duracion_s": (hora - self.arbitraje_abierto["desde"]).total_seconds()}})
                self.arbitraje_abierto = None
        return senales

    def mejores_dict(self) -> dict[str, dict[str, Any]]:
        return {r: {"odds": c, "bookmaker": k} for r, (c, k) in self.mejores.mejor.items()}
