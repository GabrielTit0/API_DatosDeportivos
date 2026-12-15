"""Normalización de nombres de equipos (documento del proyecto, sección 9; EdA 5.2 y 11.1).

Cada fuente escribe distinto a los equipos ("Club Alianza Lima", "Alianza Lima",
"ALIANZA LIMA FC"). Se resuelve en dos pasos:

1. Alias exacto: el nombre normalizado se busca en una tabla hash -> O(1) promedio.
2. Alias aproximado: si no está, un árbol BK con distancia de Levenshtein propone
   candidatos a pocas ediciones (para revisión manual, CU-09).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

_SUFIJOS = {"fc", "cf", "club", "c", "sc", "ca", "cd", "de", "deportivo", "sport"}


def normalizar(nombre: str) -> str:
    """Minúsculas, sin tildes ni signos, sin palabras como «Club» o «FC»."""
    sin_tildes = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
    palabras = re.sub(r"[^a-z0-9 ]", " ", sin_tildes.lower().replace(".", "")).split()
    utiles = [p for p in palabras if p not in _SUFIJOS]
    return " ".join(utiles or palabras)


def levenshtein(a: str, b: str) -> int:
    """Ediciones mínimas para pasar de a a b. Programación dinámica O(len(a)·len(b))."""
    if len(a) < len(b):
        a, b = b, a
    anterior = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        actual = [i]
        for j, cb in enumerate(b, 1):
            actual.append(min(anterior[j] + 1, actual[j - 1] + 1, anterior[j - 1] + (ca != cb)))
        anterior = actual
    return anterior[-1]


@dataclass
class _NodoBK:
    palabra: str
    hijos: dict[int, _NodoBK] = field(default_factory=dict)


class ArbolBK:
    """Árbol BK: cada hijo cuelga de su distancia al padre.

    La desigualdad triangular permite descartar ramas enteras: para buscar a distancia
    ≤ t de q solo se visitan los hijos con distancia en [d - t, d + t].
    """

    def __init__(self) -> None:
        self.raiz: _NodoBK | None = None
        self.comparaciones = 0  # para el experimento contra la búsqueda lineal

    def insertar(self, palabra: str) -> None:
        if self.raiz is None:
            self.raiz = _NodoBK(palabra)
            return
        nodo = self.raiz
        while True:
            d = levenshtein(palabra, nodo.palabra)
            if d == 0:
                return
            if d not in nodo.hijos:
                nodo.hijos[d] = _NodoBK(palabra)
                return
            nodo = nodo.hijos[d]

    def buscar(self, consulta: str, tolerancia: int) -> list[tuple[int, str]]:
        """Palabras a distancia ≤ tolerancia, de la más cercana a la más lejana."""
        if self.raiz is None:
            return []
        encontrados, pendientes = [], [self.raiz]
        while pendientes:
            nodo = pendientes.pop()
            self.comparaciones += 1
            d = levenshtein(consulta, nodo.palabra)
            if d <= tolerancia:
                encontrados.append((d, nodo.palabra))
            pendientes.extend(h for k, h in nodo.hijos.items() if d - tolerancia <= k <= d + tolerancia)
        return sorted(encontrados)


class TablaAlias:
    """Alias normalizado -> nombre canónico del equipo."""

    def __init__(self) -> None:
        self.alias: dict[str, str] = {}
        self.arbol = ArbolBK()

    def agregar(self, canonico: str, *alias: str) -> None:
        for nombre in (canonico, *alias):
            clave = normalizar(nombre)
            self.alias.setdefault(clave, canonico)
            self.arbol.insertar(clave)

    def resolver(self, nombre: str, tolerancia: int = 2) -> tuple[str | None, list[tuple[int, str]]]:
        """(canónico si el alias es exacto, candidatos aproximados si no lo es)."""
        clave = normalizar(nombre)
        if clave in self.alias:
            return self.alias[clave], []
        candidatos = [(d, self.alias[c]) for d, c in self.arbol.buscar(clave, tolerancia)]
        return None, candidatos
