r"""Informe de experimentos (documento, secc. 10): cada estructura contra su versión ingenua.

    .venv\Scripts\python -m API.experimentos              # tamaños 10², 10³, 10⁴ y 10⁵ (unos minutos)
    .venv\Scripts\python -m API.experimentos --rapido     # solo 10² y 10³, para probar

Cada experimento crece n, mide el tiempo medio por operación (el mejor de 3 repeticiones) y lo guarda
junto a la curva teórica. Los datos se generan a partir de los nombres y las cuotas reales de todas
las ligas que hay en la base, para que las distribuciones se parezcan a las reales.
Escribe datos/experimentos.json y datos/experimentos.html.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sqlite3
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from API.normalizacion import ArbolBK, levenshtein, normalizar
from API.programador import ColaConsultas, ListaConsultas
from API.servidor.seguridad import CubetaFichas
from API.tiempo_real.estados import CadenaCondicionales
from API.tiempo_real.flujo import FlujoEventos
from API.valor.alertas import VentanaIngenua, VentanaMonotona
from API.valor.cuotas import MejoresCuotas, arbitraje, mejores_ingenuo

T0 = datetime(2026, 12, 1, tzinfo=UTC)


# ---------------------------------------------------------------- datos de base
class Semilla:
    """Nombres de equipos y cuotas reales para generar datos de prueba con forma realista."""

    def __init__(self, ruta_db: Path | None):
        self.nombres = ["Alianza Lima", "Universitario", "Sporting Cristal", "Melgar", "Cienciano", "Cusco FC",
                        "Sport Huancayo", "ADT", "Alianza Atlético", "Comerciantes Unidos", "Los Chankas"]
        self.cuotas = [1.4, 1.9, 2.3, 3.1, 3.4, 4.5, 6.0]
        self.ligas = 0  # 0 = sin base: se usan los datos de ejemplo de arriba
        if ruta_db and ruta_db.exists():
            con = sqlite3.connect(ruta_db)
            self.nombres = [r[0] for r in con.execute("SELECT nombre_oficial FROM teams ORDER BY id")] or self.nombres
            # Las reproducciones son copias de partidos que ya están: contarlas repetiría sus cuotas.
            filas = con.execute(
                """SELECT m.league_id, o.cuota_decimal FROM odds_history o JOIN markets k ON k.id = o.market_id
                   JOIN matches m ON m.id = k.match_id WHERE m.league_id <> 'demo-replay' ORDER BY o.id""").fetchall()
            con.close()
            self.cuotas = [cuota for _, cuota in filas] or self.cuotas
            self.ligas = len({liga for liga, _ in filas})
        self.palabras = sorted({p for n in self.nombres for p in normalizar(n).split()})

    def alias(self, n: int, rnd: random.Random) -> list[str]:
        """n alias distintos: dos o tres palabras reales, a veces con un error de tipeo y un número."""
        vistos: set[str] = set()
        while len(vistos) < n:
            texto = " ".join(rnd.choice(self.palabras) for _ in range(rnd.choice((2, 3))))
            if rnd.random() < 0.5:
                i = rnd.randrange(len(texto))
                texto = texto[:i] + rnd.choice("abcdefghijklmnopqrstuvwxyz") + texto[i + 1 :]
            vistos.add(f"{texto} {rnd.randrange(1000)}" if len(vistos) > len(self.palabras) ** 2 else texto)
        return list(vistos)

    def cuota(self, rnd: random.Random) -> float:
        return round(max(1.01, rnd.choice(self.cuotas) * rnd.uniform(0.95, 1.05)), 2)


def medir(funcion: Callable[[], int], repeticiones: int = 3) -> float:
    """Microsegundos por operación: `funcion` hace el trabajo y devuelve cuántas operaciones hizo."""
    mejor = math.inf
    for _ in range(repeticiones):
        t = time.perf_counter()
        ops = funcion()
        mejor = min(mejor, (time.perf_counter() - t) / ops)
    return mejor * 1e6


def medir_preparado(preparar: Callable[[], object], trabajo: Callable[[object], int], repeticiones: int = 3) -> float:
    """Como `medir`, pero lo que hace `preparar` (llenar la estructura) no entra en el tiempo."""
    mejor = math.inf
    for _ in range(repeticiones):
        estado = preparar()
        t = time.perf_counter()
        ops = trabajo(estado)
        mejor = min(mejor, (time.perf_counter() - t) / ops)
    return mejor * 1e6


def operaciones(n: int, presupuesto: int = 2_000_000, minimo: int = 30, maximo: int = 3000) -> int:
    """Cuántas operaciones medir: menos cuando la versión ingenua cuesta O(n) cada una."""
    return max(minimo, min(maximo, presupuesto // n))


# ---------------------------------------------------------------- experimentos
def alias_exacto(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    alias = semilla.alias(n, rnd)
    tabla = {a: i for i, a in enumerate(alias)}
    consultas = [rnd.choice(alias) for _ in range(operaciones(n))]

    def hash_() -> int:
        for q in consultas:
            tabla[q]
        return len(consultas)

    def lineal() -> int:
        for q in consultas:
            alias.index(q)
        return len(consultas)

    return {"estructura": medir(hash_), "ingenua": medir(lineal)}


def alias_aproximado(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    alias = semilla.alias(n, rnd)
    arbol = ArbolBK()
    for a in alias:
        arbol.insertar(a)
    consultas = []
    for _ in range(max(5, operaciones(n, 200_000, maximo=100))):
        q = rnd.choice(alias)
        i = rnd.randrange(len(q))
        consultas.append(q[:i] + "x" + q[i + 1 :])  # un error de tipeo

    def bk() -> int:
        for q in consultas:
            arbol.buscar(q, 2)
        return len(consultas)

    def todos() -> int:
        for q in consultas:
            [a for a in alias if levenshtein(q, a) <= 2]
        return len(consultas)

    arbol.comparaciones = 0
    t_bk = medir(bk, 1)
    comparaciones = arbol.comparaciones / len(consultas)
    return {"estructura": t_bk, "ingenua": medir(todos, 1),
            "comparaciones_estructura": round(comparaciones, 1), "comparaciones_ingenua": n}


def historial(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    """n filas de historial repartidas en 100 mercados.

    Consulta: las 20 cuotas de un mercado desde una hora dada (como al paginar el historial). Así el
    resultado k es fijo y lo que cambia es solo h: O(log h + k) con índice, O(h) sin él.
    """
    resultado = {}
    for nombre, indice in (("estructura", True), ("ingenua", False)):
        con = sqlite3.connect(":memory:")
        con.execute("CREATE TABLE odds_history (id INTEGER PRIMARY KEY, market_id INT, observada_utc TEXT, cuota REAL)")
        if indice:
            con.execute("CREATE INDEX ix ON odds_history (market_id, observada_utc)")
        filas = [(rnd.randrange(100), (T0 + timedelta(seconds=rnd.randrange(30 * 86400))).isoformat(), semilla.cuota(rnd))
                 for _ in range(n)]
        con.executemany("INSERT INTO odds_history (market_id, observada_utc, cuota) VALUES (?,?,?)", filas)
        sql = ("SELECT * FROM odds_history WHERE market_id = ? AND observada_utc >= ?"
               " ORDER BY observada_utc LIMIT 20")
        consultas = []
        for _ in range(operaciones(n, 5_000_000, maximo=300)):
            desde = T0 + timedelta(days=rnd.randrange(29))
            consultas.append((rnd.randrange(100), desde.isoformat()))

        def consultar() -> int:
            for c in consultas:
                con.execute(sql, c).fetchall()
            return len(consultas)

        resultado[nombre] = medir(consultar)
        resultado[f"plan_{nombre}"] = " | ".join(r[-1] for r in con.execute("EXPLAIN QUERY PLAN " + sql, consultas[0]))
    return resultado


def mejor_cuota(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    """n casas, 3 resultados. Cada cambio: una casa mueve una cuota; se necesita la mejor de cada resultado."""
    casas = [f"casa{i}" for i in range(n)]
    cambios = [(rnd.choice(casas), rnd.choice("1X2"), semilla.cuota(rnd)) for _ in range(operaciones(n, 3_000_000))]

    def preparar() -> MejoresCuotas:
        m = MejoresCuotas()
        for c in casas:
            for r in "1X2":
                m.actualizar(c, r, semilla.cuota(random.Random(hash((c, r)))))
        return m

    base = preparar()

    def copia() -> MejoresCuotas:
        m = MejoresCuotas()
        m.vigentes = {r: dict(v) for r, v in base.vigentes.items()}
        m.mejor = dict(base.mejor)
        return m

    def incremental(m: MejoresCuotas) -> int:
        for c, r, v in cambios:
            m.actualizar(c, r, v)
        return len(cambios)

    def ingenuo(m: MejoresCuotas) -> int:
        vigentes = m.vigentes
        for c, r, v in cambios:
            vigentes[r][c] = v
            mejores_ingenuo(vigentes)
        return len(cambios)

    m = MejoresCuotas()
    m.vigentes = {r: dict(v) for r, v in base.vigentes.items()}
    m.mejor = dict(base.mejor)
    for c, r, v in cambios:
        m.actualizar(c, r, v)
    return {"estructura": medir_preparado(copia, incremental), "ingenua": medir_preparado(copia, ingenuo),
            "recalculos_pct": round(100 * m.recalculos / len(cambios), 2)}


def arbitraje_mercados(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    """n mercados con 10 casas. Cada cambio toca un mercado; ¿hay arbitraje en alguno?"""
    mercados = []
    for _ in range(n):
        m = MejoresCuotas()
        for c in range(10):
            for r in "1X2":
                m.actualizar(f"c{c}", r, semilla.cuota(rnd))
        mercados.append(m)
    cambios = [(rnd.randrange(n), f"c{rnd.randrange(10)}", rnd.choice("1X2"), semilla.cuota(rnd))
               for _ in range(operaciones(n, 1_000_000))]

    def por_cambio() -> int:
        for i, c, r, v in cambios:
            mercados[i].actualizar(c, r, v)
            arbitraje(mercados[i].cuotas())
        return len(cambios)

    def todos() -> int:
        for i, c, r, v in cambios:
            mercados[i].actualizar(c, r, v)
            for m in mercados:
                arbitraje(m.cuotas())
        return len(cambios)

    return {"estructura": medir(por_cambio), "ingenua": medir(todos)}


def alertas(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    """Ventana con n cambios dentro (uno por segundo, ventana de n segundos)."""
    valores = [semilla.cuota(rnd) for _ in range(n + operaciones(n, 3_000_000))]
    duracion = timedelta(seconds=n)

    def correr(clase) -> Callable[[], int]:
        def f() -> int:
            v = clase(duracion)
            if clase is VentanaIngenua:  # llenar la ventana sin medir (con agregar sería cuadrático)
                v.valores.extend((T0 + timedelta(seconds=i), valores[i]) for i in range(n))
            else:
                for i in range(n):
                    v.agregar(T0 + timedelta(seconds=i), valores[i])
            t = time.perf_counter()
            for i in range(n, len(valores)):
                v.agregar(T0 + timedelta(seconds=i), valores[i])
            f.tiempo = time.perf_counter() - t
            return len(valores) - n
        return f

    resultado = {}
    for nombre, clase in (("estructura", VentanaMonotona), ("ingenua", VentanaIngenua)):
        f = correr(clase)
        mejor = math.inf
        for _ in range(3):
            ops = f()
            mejor = min(mejor, f.tiempo / ops)
        resultado[nombre] = mejor * 1e6
    return resultado


def programacion(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    """n tareas. Cada operación: sacar la más urgente y volver a programarla más adelante."""
    horas = [T0 + timedelta(seconds=rnd.randrange(86400)) for _ in range(n)]
    pasos = operaciones(n, 2_000_000)
    ahora = T0 + timedelta(days=2)
    nuevas = [ahora + timedelta(seconds=rnd.randrange(1, 86400)) for _ in range(pasos)]

    def preparar(clase) -> Callable[[], object]:
        def f():
            cola = clase()
            for i, h in enumerate(horas):
                cola.programar(f"t{i}", h)
            return cola
        return f

    def trabajo(cola) -> int:
        for h in nuevas:
            cola.programar(cola.siguiente(ahora), h)
        return pasos

    return {"estructura": medir_preparado(preparar(ColaConsultas), trabajo),
            "ingenua": medir_preparado(preparar(ListaConsultas), trabajo)}


def limites(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    """Límite de n peticiones por minuto para una clave, con el tráfico al ritmo del límite.

    Las dos versiones empiezan con un minuto de historia: n peticiones ya hechas.
    """
    pasos = operaciones(n, 2_000_000)
    paso = 60 / n

    def cubeta() -> int:
        reloj = [0.0]
        c = CubetaFichas(n, n, lambda: reloj[0])
        for k in range(pasos):
            reloj[0] = k * paso
            c.tomar(1)
        return pasos

    def lista() -> int:
        marcas = [k * paso for k in range(-n, 0)]
        for k in range(pasos):
            ahora = k * paso
            marcas = [t for t in marcas if t > ahora - 60]  # recorre todo el último minuto
            if len(marcas) < n:
                marcas.append(ahora)
        return pasos

    return {"estructura": medir(cubeta), "ingenua": medir(lista)}


def ciclo_de_vida(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    """n transiciones permitidas. ¿Se puede pasar de A a B? Tabla hash contra una cadena de condicionales.

    La máquina real tiene 12 estados; aquí se agranda para ver cómo crece cada versión.
    """
    estados = [f"E{i}" for i in range(max(2, int(math.sqrt(n))))]
    reglas = list({(rnd.choice(estados), rnd.choice(estados)) for _ in range(n)})
    tabla: dict[str, set[str]] = {}
    for d, h in reglas:
        tabla.setdefault(d, set()).add(h)
    cadena = CadenaCondicionales(reglas)
    consultas = [(rnd.choice(estados), rnd.choice(estados)) for _ in range(operaciones(n, 2_000_000))]

    def con_tabla() -> int:
        for d, h in consultas:
            h in tabla.get(d, ())
        return len(consultas)

    def con_cadena() -> int:
        for d, h in consultas:
            cadena.puede(d, h)
        return len(consultas)

    return {"estructura": medir(con_tabla), "ingenua": medir(con_cadena)}


def reconexion(n: int, semilla: Semilla, rnd: random.Random) -> dict:
    """Flujo con n eventos; un cliente se reconecta y le faltan los últimos 20."""
    reloj = iter(range(10**9))
    flujo = FlujoEventos(tope=n + 1, reloj_ms=lambda: next(reloj))
    for i in range(n):
        flujo.agregar(1, "odds", {"odds": semilla.cuota(rnd)})
    ultimo = flujo.flujos[1][-21].id
    veces = operaciones(n, 2_000_000)

    def pendientes() -> int:
        for _ in range(veces):
            flujo.leer_desde(1, ultimo)
        return veces

    def todo() -> int:
        for _ in range(veces):
            flujo.leer_todo(1)
        return veces

    return {"estructura": medir(pendientes), "ingenua": medir(todo)}


EXPERIMENTOS = [
    {"id": "alias_exacto", "titulo": "Alias exacto", "modulo": "Normalización", "n": "alias",
     "estructura": "Tabla hash (dict)", "ingenua": "Búsqueda lineal en lista",
     "teoria": ("1", "n"), "funcion": alias_exacto},
    {"id": "alias_aproximado", "titulo": "Alias aproximado (distancia ≤ 2)", "modulo": "Normalización", "n": "alias",
     "estructura": "Árbol BK", "ingenua": "Levenshtein contra todos los alias",
     "teoria": ("n^a", "n"), "funcion": alias_aproximado, "max_n": 10_000},
    {"id": "historial", "titulo": "Historial: 20 cuotas de un mercado desde una hora", "modulo": "Almacenamiento",
     "n": "filas de historial", "estructura": "Índice B (market_id, observada_utc)", "ingenua": "Tabla sin índice",
     "teoria": ("log n", "n"), "funcion": historial},
    {"id": "mejor_cuota", "titulo": "Mejor cuota tras cada cambio", "modulo": "Motor de valor", "n": "casas",
     "estructura": "Máximos por resultado, O(1) y O(b) si baja la mejor", "ingenua": "Recalcular todos los máximos, O(r·b)",
     "teoria": ("1", "n"), "funcion": mejor_cuota},
    {"id": "arbitraje", "titulo": "Arbitraje tras cada cambio", "modulo": "Motor de valor", "n": "mercados",
     "estructura": "Una pasada sobre los máximos del mercado que cambió, O(r)", "ingenua": "Revisar todos los mercados",
     "teoria": ("1", "n"), "funcion": arbitraje_mercados},
    {"id": "alertas", "titulo": "Máximo y mínimo de la ventana de alertas", "modulo": "Motor de valor",
     "n": "cambios dentro de la ventana", "estructura": "Dos colas dobles monótonas, O(1) amortizado",
     "ingenua": "Recorrer la ventana completa, O(w)", "teoria": ("1", "n"), "funcion": alertas},
    {"id": "programacion", "titulo": "Siguiente consulta a programar", "modulo": "Ingesta", "n": "tareas",
     "estructura": "Montículo binario, O(log m)", "ingenua": "Recorrer todas las tareas, O(m)",
     "teoria": ("log n", "n"), "funcion": programacion},
    {"id": "ciclo_de_vida", "titulo": "Validar una transición de estado", "modulo": "Procesamiento",
     "n": "transiciones permitidas", "estructura": "Tabla de transiciones (hash), O(1)",
     "ingenua": "Cadena de condicionales, O(n)", "teoria": ("1", "n"), "funcion": ciclo_de_vida},
    {"id": "reconexion", "titulo": "Reconexión: mandar lo que le falta al cliente", "modulo": "Tiempo real",
     "n": "eventos en el flujo", "estructura": "Leer desde el último id (como XRANGE), O(k) con k = 20",
     "ingenua": "Reenviar todo el historial, O(n)", "teoria": ("1", "n"), "funcion": reconexion},
    {"id": "limites", "titulo": "Límite de peticiones por clave", "modulo": "API", "n": "peticiones por minuto",
     "estructura": "Cubeta de fichas, O(1)", "ingenua": "Contar las peticiones del último minuto en una lista",
     "teoria": ("1", "n"), "funcion": limites},
]


def correr(tamanos: list[int], ruta_db: Path | None, salida: Path) -> dict:
    semilla = Semilla(ruta_db)
    informe = {"fecha_utc": datetime.now(UTC).isoformat(timespec="seconds"), "tamanos": tamanos,
               "datos": {"ligas": semilla.ligas, "equipos": len(semilla.nombres), "cuotas": len(semilla.cuotas)},
               "experimentos": []}
    for e in EXPERIMENTOS:
        filas = []
        for n in [t for t in tamanos if t <= e.get("max_n", math.inf)]:
            t = time.perf_counter()
            medida = e["funcion"](n, semilla, random.Random(n))
            filas.append({"n": n, **{k: round(v, 4) if isinstance(v, float) else v for k, v in medida.items()}})
            print(f"{e['id']:<17} n={n:<7} estructura={medida['estructura']:>10.3f} µs  "
                  f"ingenua={medida['ingenua']:>12.3f} µs  ({time.perf_counter() - t:.1f} s)", flush=True)
        informe["experimentos"].append({k: v for k, v in e.items() if k != "funcion"} | {"filas": filas})
    salida.mkdir(parents=True, exist_ok=True)
    (salida / "experimentos.json").write_text(json.dumps(informe, ensure_ascii=False, indent=2), encoding="utf-8")
    from API.experimentos_html import escribir_html

    escribir_html(informe, salida / "experimentos.html")
    return informe


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rapido", action="store_true", help="solo 10² y 10³")
    parser.add_argument("--db", type=Path, default=Path("datos/api.db"))
    args = parser.parse_args()
    correr([100, 1000] if args.rapido else [100, 1000, 10_000, 100_000], args.db, Path("datos"))
    print("Listo: datos/experimentos.html")


if __name__ == "__main__":
    main()
