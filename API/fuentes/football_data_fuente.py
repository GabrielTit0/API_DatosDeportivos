"""Adaptador de football-data.co.uk: resultados y cuotas de varias ligas en archivos CSV.

Es un sitio que publica sus archivos para que se descarguen gratis, solo para uso privado y no comercial
(https://www.football-data.co.uk/data.php). Se baja un archivo por liga, sin abrir partido por partido.

Qué trae y qué no:
- 1X2 y más/menos de 2.5 goles de varias casas. No trae «ambos marcan».
- Las ligas principales traen dos lecturas por cuota: la previa y la de cierre. Las ligas «extra»
  (Brasil, Argentina, México) solo la de cierre.
- Alguna fila trae cuotas mal escritas: se detectan porque el margen de la casa sale imposible y se descartan.
- El archivo no dice a qué hora se tomó cada cuota. El sitio explica que las previas se toman el viernes por
  la tarde (partidos del fin de semana) y el martes por la tarde (entre semana), así que se guardan con esa
  hora APROXIMADA (16:00 de Londres) y las de cierre un minuto antes del partido.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import time
import urllib.error
import urllib.request
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from API.ligas import LIGAS, Liga
from API.normalizacion import normalizar

from .base import Cuota, Fuente, Movimiento, Origen, Partido

SITIO = "https://www.football-data.co.uk"
ZONA = ZoneInfo("Europe/London")  # el sitio es británico; sus horas de inicio se toman como hora de Londres
VERSION = "csv-1"

# Prefijo de columna -> casa. Se dejan fuera Max y Avg (son resúmenes, no casas) y BFE (Betfair Exchange:
# es una bolsa que cobra comisión aparte, y compararla con las casas daría arbitrajes falsos).
CASAS = {
    "B365": "Bet365", "BF": "Betfair", "BFD": "Betfred", "BMGM": "BetMGM", "BV": "BetVictor", "BW": "Bwin",
    "CL": "Coral", "IW": "Interwetten", "LB": "Ladbrokes", "PP": "Paddy Power", "PS": "Pinnacle", "P": "Pinnacle",
    "SK": "Sky Bet", "SKB": "Sky Bet", "VC": "BetVictor", "WH": "William Hill", "1XB": "1xBet",
}
SUMA_POSIBLE = (1.0, 1.2)  # suma de 1/cuota de una casa: siempre gana algo, pero no más del 20 %
MERCADOS = {  # clave del mercado -> (nombre, {sufijo de la columna: resultado})
    "1x2": ("1X2", {"H": "1", "D": "X", "A": "2"}),
    "over_under_2_5": ("Over/Under +2.5", {">2.5": "odds_over", "<2.5": "odds_under"}),
}


def temporada_actual(hoy: date) -> int:
    """Año en que empezó la temporada europea en curso (cambia el 1 de julio)."""
    return hoy.year if hoy.month >= 7 else hoy.year - 1


def hora_previa(inicio: datetime) -> datetime:
    """Hora aproximada de la lectura previa: el viernes o el martes anterior, 16:00 de Londres."""
    local = inicio.astimezone(ZONA)
    dias = (local.weekday() - 4) % 7 if local.weekday() in (4, 5, 6, 0) else local.weekday() - 1
    toma = datetime.combine(local.date() - timedelta(days=dias), datetime.min.time(), ZONA).replace(hour=16)
    return min(toma.astimezone(UTC), inicio - timedelta(hours=2))


def lectura_dudosa(lectura: dict[str, float], resultados: int) -> bool:
    """¿El margen de la casa es imposible? Entonces la lectura está mal escrita.

    Una casa se guarda un margen pequeño, así que 1/cuota sumado sobre todos los resultados queda un poco por
    encima de 1. Solo se miran las cuotas de la propia casa: el promedio del archivo no sirve de referencia,
    porque a veces el que viene mal es él. Si falta algún resultado no se puede juzgar y la lectura se queda.
    """
    minimo, maximo = SUMA_POSIBLE
    return len(lectura) == resultados and not minimo <= sum(1 / v for v in lectura.values()) <= maximo


def _numero(texto: str | None) -> float | None:
    try:
        n = float(texto or "")
    except ValueError:
        return None
    return n if 1 < n < float("inf") else None


def _goles(texto: str | None) -> int | None:
    try:
        return int(float(texto or ""))
    except ValueError:
        return None


class FootballDataFuente(Fuente):
    nombre = "football-data"
    prototipo = True  # el sitio solo permite uso no comercial

    def __init__(self, carpeta: str | Path = "datos/csv", descargar: bool = True):
        """
        carpeta: dónde quedan los CSV (respuesta original, RF-04).
        descargar: False para leer los CSV que ya están en la carpeta (o bajados con el navegador).
        """
        self.carpeta = Path(carpeta)
        self.descargar = descargar
        self.crudos: list[dict[str, Any]] = []
        self.dudosas: list[dict[str, Any]] = []  # lecturas descartadas por estar mal escritas
        self._leidos: dict[str, tuple[list[dict[str, str]], datetime]] = {}

    # ----------------------------------------------------------- interfaz Fuente
    async def resultados(
        self, liga: str, temporada: str = "current", mercados: list[str] | None = None, limite: int | None = None
    ) -> list[Partido]:
        """Partidos jugados. `temporada`: "current" (en curso o última jugada) o "anterior"."""
        if temporada not in ("current", "anterior"):
            raise ValueError(f"temporada no válida: {temporada}")
        datos = self._liga(liga)
        if datos.por_temporada:
            anio = temporada_actual(datetime.now(UTC).date()) - (temporada == "anterior")
            ruta, nombre = f"mmz4281/{anio % 100:02d}{(anio + 1) % 100:02d}/{datos.codigo}.csv", f"{anio}-{anio + 1}"
            filas, obtenido = await self._csv(ruta, f"{datos.codigo}_{anio}.csv")
        else:
            ruta = f"new/{datos.codigo}.csv"
            filas, obtenido = await self._csv(ruta, f"{datos.codigo}.csv")
            # Están en orden de fecha: la temporada en curso es la última del archivo.
            nombres = list(dict.fromkeys(f["Season"] for f in filas if f.get("Season")))
            posicion = 2 if temporada == "anterior" else 1
            if len(nombres) < posicion:
                return []
            nombre = nombres[-posicion]
            filas = [f for f in filas if f.get("Season") == nombre]
        partidos = [self._a_partido(f, datos, nombre, ruta, obtenido, mercados) for f in filas]
        jugados = [p for p in partidos if p and p.jugado]
        return jugados[-limite:] if limite else jugados

    async def proximos_partidos(self, liga: str, mercados: list[str] | None = None) -> list[Partido]:
        """Próxima fecha con cuotas. El sitio la publica en un solo archivo, solo para las ligas principales."""
        datos = self._liga(liga)
        if not datos.por_temporada:
            return []
        filas, obtenido = await self._csv("fixtures.csv", "fixtures.csv")
        partidos = []
        for f in filas:
            if f.get("Div") != datos.codigo:
                continue
            p = self._a_partido(f, datos, None, "fixtures.csv", obtenido, mercados)
            if p and not p.jugado and p.inicio_utc > obtenido:
                partidos.append(p)
        return partidos

    # ----------------------------------------------------------- internos
    def _liga(self, liga: str) -> Liga:
        datos = LIGAS.get(liga)
        if datos is None or datos.fuente != self.nombre:
            raise ValueError(f"football-data no tiene la liga {liga}")
        return datos

    async def _csv(self, ruta: str, archivo: str) -> tuple[list[dict[str, str]], datetime]:
        """Filas del CSV y hora en que se obtuvo. Cada archivo se baja una sola vez por ejecución."""
        if archivo in self._leidos:
            return self._leidos[archivo]
        destino, url = self.carpeta / archivo, f"{SITIO}/{ruta}"
        if self.descargar:
            contenido = await asyncio.to_thread(self._bajar, url)
            if not contenido.lstrip(b"\xef\xbb\xbf").startswith((b"Div,", b"Country,")):
                raise RuntimeError(f"{url} no devolvió un CSV de partidos")
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(contenido)
        elif not destino.exists():
            raise FileNotFoundError(f"Falta {destino}. Bájalo de {url} y guárdalo con ese nombre.")
        contenido = destino.read_bytes()
        obtenido = datetime.fromtimestamp(destino.stat().st_mtime, UTC)
        try:
            texto = contenido.decode("utf-8-sig")
        except UnicodeDecodeError:
            texto = contenido.decode("cp1252")
        filas = [f for f in csv.DictReader(io.StringIO(texto)) if f.get("Date")]
        # El archivo entero queda en disco; en la base va su huella, para saber de qué versión salió cada dato.
        self.crudos.append({
            "fuente": self.nombre, "version": VERSION, "obtenido_utc": obtenido.isoformat(), "url": url,
            "archivo": str(destino), "sha256": hashlib.sha256(contenido).hexdigest(), "filas": len(filas),
        })
        self._leidos[archivo] = (filas, obtenido)
        return self._leidos[archivo]

    @staticmethod
    def _bajar(url: str) -> bytes:
        pedido = urllib.request.Request(url, headers={"User-Agent": "Kancha/1.0 (proyecto academico)"})
        for espera in (3, 10, None):  # el sitio a veces no responde: dos reintentos, con pausa
            try:
                with urllib.request.urlopen(pedido, timeout=60) as r:
                    return r.read()
            except urllib.error.HTTPError:  # respondió que no (404, 403...): repetir no cambia nada
                raise
            except OSError:
                if espera is None:
                    raise
                time.sleep(espera)
        raise AssertionError("no se llega aquí")

    def _a_partido(self, f: dict[str, str], liga: Liga, temporada: str | None, ruta: str, obtenido: datetime,
                   mercados: list[str] | None) -> Partido | None:
        local, visita = (f.get("HomeTeam") or f.get("Home") or "").strip(), (f.get("AwayTeam") or f.get("Away") or "").strip()
        inicio = self._inicio(f)
        if not local or not visita or inicio is None:
            return None
        if temporada is None:
            anio = temporada_actual(inicio.date())
            temporada = f"{anio}-{anio + 1}"
        # Id propio y estable, porque el archivo no trae uno. En las ligas principales cada cruce se juega una vez
        # por temporada, así que no lleva la fecha y un partido postergado no se duplica.
        partes = [liga.codigo, temporada, local, visita] + ([] if liga.por_temporada else [f["Date"]])
        evento = "fd-" + "-".join(normalizar(x).replace(" ", "_") for x in partes)
        gl = _goles(f.get("FTHG") or f.get("HG"))
        gv = _goles(f.get("FTAG") or f.get("AG"))
        dudosas: list[dict[str, Any]] = []
        cuotas, historial = self._cuotas(f, inicio, gl is not None, mercados, dudosas)
        self.dudosas += [{"evento": evento, **d} for d in dudosas]
        # El enlace lleva el id en el fragmento, igual que en OddsPortal: el repositorio lo lee de ahí.
        url = f"{SITIO}/{ruta}#{evento}"
        return Partido(
            liga=liga.id, temporada=temporada, local=local, visitante=visita, inicio_utc=inicio, goles_local=gl,
            goles_visitante=gv, url=url, origen=Origen(self.nombre, VERSION, obtenido, url, self.prototipo),
            cuotas=cuotas, historial=historial,
        )

    @staticmethod
    def _inicio(f: dict[str, str]) -> datetime | None:
        texto = (f.get("Date") or "").strip()
        for formato in ("%d/%m/%Y", "%d/%m/%y"):
            try:
                fecha = datetime.strptime(texto, formato)
                break
            except ValueError:
                continue
        else:
            return None
        try:
            hora = datetime.strptime((f.get("Time") or "").strip(), "%H:%M").time()
        except ValueError:
            hora = datetime.min.time().replace(hour=15)  # sin hora: las 15:00, la habitual en Inglaterra
        return datetime.combine(fecha.date(), hora, ZONA).astimezone(UTC)

    @staticmethod
    def _cuotas(f: dict[str, str], inicio: datetime, jugado: bool, mercados: list[str] | None,
                dudosas: list[dict[str, Any]] | None = None):
        """Cuota vigente (la de cierre si ya se jugó) y las dos lecturas como historial."""
        cuotas: list[Cuota] = []
        historial: list[Movimiento] = []
        horas = {"": hora_previa(inicio), "C": inicio - timedelta(minutes=1)}  # "C" en la columna = cierre
        for clave, (nombre, sufijos) in MERCADOS.items():
            if mercados and clave not in mercados:
                continue
            vistas: set[tuple[str, str]] = set()  # PS y P son la misma casa: no repetirla
            for prefijo, casa in CASAS.items():
                lecturas = {}
                for c, hora in horas.items():
                    lectura = {r: v for s, r in sufijos.items() if (v := _numero(f.get(f"{prefijo}{c}{s}"))) is not None}
                    if lectura_dudosa(lectura, len(sufijos)):
                        if dudosas is not None:
                            dudosas.append({"mercado": clave, "casa": casa, "hora_utc": hora, "cuotas": lectura})
                        lectura = {}
                    lecturas[c] = lectura
                for resultado in sufijos.values():
                    vigente = lecturas["C"].get(resultado) or lecturas[""].get(resultado)
                    if vigente is None or (casa, resultado) in vistas:
                        continue
                    vistas.add((casa, resultado))
                    cuotas.append(Cuota(clave, nombre, "FullTime", casa, resultado, vigente))
                    if jugado:
                        historial += [Movimiento(nombre, casa, resultado, hora, lecturas[c][resultado])
                                      for c, hora in horas.items() if resultado in lecturas[c]]
        return cuotas, historial
