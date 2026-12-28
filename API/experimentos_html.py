"""Página HTML del informe de experimentos: un gráfico log-log y una tabla por experimento."""

from __future__ import annotations

import html
import math
from pathlib import Path

ANCHO, ALTO = 560, 300
M_IZQ, M_DER, M_SUP, M_INF = 64, 120, 16, 44

ESTILO = """
.viz-root { color-scheme: light; --surface-1:#ffffff; --surface-2:#f6f6f4; --text-primary:#191919;
  --text-secondary:#666666; --grid:#e6e6e6; --series-1:#257de0; --series-2:#f47230; }
@media (prefers-color-scheme: dark) { :root:where(:not([data-theme="light"])) .viz-root { color-scheme: dark;
  --surface-1:#191919; --surface-2:#222222; --text-primary:#efefef; --text-secondary:#9c9c9c; --grid:#333333;
  --series-1:#338ced; --series-2:#e76624; } }
body { margin:0; background:var(--surface-1); }
.viz-root { background:var(--surface-1); color:var(--text-primary); font:15px/1.5 system-ui, sans-serif;
  max-width:1180px; margin:0 auto; padding:28px 24px 48px; }
h1 { font-size:26px; margin:0 0 6px; } h2 { font-size:18px; margin:0 0 2px; }
.sub { color:var(--text-secondary); margin:0 0 24px; max-width:860px; }
.grid { display:grid; grid-template-columns:repeat(auto-fill, minmax(540px, 1fr)); gap:20px; }
.card { background:var(--surface-2); border-radius:12px; padding:16px 18px; }
.meta { color:var(--text-secondary); font-size:13px; margin:0 0 8px; }
.leyenda { display:flex; gap:16px; font-size:13px; color:var(--text-secondary); margin:4px 0 6px; flex-wrap:wrap; }
.leyenda span::before { content:""; display:inline-block; width:14px; height:3px; border-radius:2px;
  margin-right:6px; vertical-align:middle; background:var(--c); }
.leyenda .teo::before { background:repeating-linear-gradient(90deg, var(--text-secondary) 0 4px, transparent 4px 7px); }
svg text { font:12px system-ui, sans-serif; fill:var(--text-secondary); }
svg .etq { fill:var(--text-primary); font-weight:600; }
table { border-collapse:collapse; width:100%; font-size:13px; margin-top:8px; font-variant-numeric:tabular-nums; }
th, td { text-align:right; padding:3px 6px; border-bottom:1px solid var(--grid); }
th:first-child, td:first-child { text-align:left; } th { color:var(--text-secondary); font-weight:500; }
.conclusion { font-size:14px; margin:8px 0 0; }
details { margin-top:6px; font-size:13px; color:var(--text-secondary); }
circle:hover { r:6; }
"""


def _fmt(us: float) -> str:
    if us >= 100_000:
        return f"{us / 1000:,.0f} ms"
    if us >= 1000:
        return f"{us / 1000:,.1f} ms"
    if us >= 10:
        return f"{us:,.0f} µs"
    return f"{us:.2f} µs"


def _teoria(forma: str, n: int) -> float:
    return {"1": 1.0, "log n": math.log2(n), "n": float(n)}.get(forma, math.nan)


def _pendiente(filas: list[dict], clave: str) -> float:
    """Exponente medido: pendiente de log(t) contra log(n) entre el primer y el último tamaño."""
    a, b = filas[0], filas[-1]
    return math.log(b[clave] / a[clave]) / math.log(b["n"] / a["n"]) if len(filas) > 1 else math.nan


def _grafico(e: dict) -> str:
    filas = e["filas"]
    ns = [f["n"] for f in filas]
    valores = [f[k] for f in filas for k in ("estructura", "ingenua")]
    x0, x1 = math.log10(min(ns)), math.log10(max(ns))
    y0, y1 = math.floor(math.log10(min(valores))), math.ceil(math.log10(max(valores)))
    if y1 == y0:
        y1 += 1
    an, al = ANCHO - M_IZQ - M_DER, ALTO - M_SUP - M_INF

    def px(n):
        return M_IZQ + (math.log10(n) - x0) / max(x1 - x0, 1e-9) * an

    def py(v):
        return M_SUP + (1 - (math.log10(v) - y0) / (y1 - y0)) * al

    partes = [f'<svg viewBox="0 0 {ANCHO} {ALTO}" width="100%" role="img" aria-label="{html.escape(e["titulo"])}">']
    for p in range(y0, y1 + 1):
        y = py(10**p)
        partes.append(f'<line x1="{M_IZQ}" x2="{M_IZQ + an}" y1="{y:.1f}" y2="{y:.1f}" stroke="var(--grid)"/>')
        partes.append(f'<text x="{M_IZQ - 8}" y="{y + 4:.1f}" text-anchor="end">{_fmt(10**p)}</text>')
    for n in ns:
        partes.append(f'<text x="{px(n):.1f}" y="{ALTO - M_INF + 18}" text-anchor="middle">10{_sup(n)}</text>')
    partes.append(f'<text x="{M_IZQ + an / 2}" y="{ALTO - 6}" text-anchor="middle">n = {html.escape(e["n"])} (escala log)</text>')
    finales = []
    for clave, color, forma in (("estructura", "--series-1", e["teoria"][0]), ("ingenua", "--series-2", e["teoria"][1])):
        base = filas[0]
        if not math.isnan(_teoria(forma, base["n"])):
            pts = " ".join(f"{px(f['n']):.1f},{py(base[clave] * _teoria(forma, f['n']) / _teoria(forma, base['n'])):.1f}"
                           for f in filas if y0 <= math.log10(base[clave] * _teoria(forma, f['n']) / _teoria(forma, base['n'])) <= y1)
            partes.append(f'<polyline points="{pts}" fill="none" stroke="var(--text-secondary)" stroke-width="1.2" '
                          f'stroke-dasharray="4 3" opacity=".7"/>')
        pts = " ".join(f"{px(f['n']):.1f},{py(f[clave]):.1f}" for f in filas)
        partes.append(f'<polyline points="{pts}" fill="none" stroke="var({color})" stroke-width="2" stroke-linejoin="round"/>')
        for f in filas:
            partes.append(f'<circle cx="{px(f["n"]):.1f}" cy="{py(f[clave]):.1f}" r="4.5" fill="var({color})" '
                          f'stroke="var(--surface-2)" stroke-width="2"><title>{html.escape(e[clave])}\n'
                          f'n = {f["n"]:,}: {_fmt(f[clave])} por operación</title></circle>')
        finales.append([py(filas[-1][clave]), "Estructura" if clave == "estructura" else "Ingenua"])
    finales.sort()
    if abs(finales[1][0] - finales[0][0]) < 16:  # que las etiquetas no se encimen
        medio = (finales[0][0] + finales[1][0]) / 2
        finales[0][0], finales[1][0] = medio - 8, medio + 8
    for y, texto in finales:
        partes.append(f'<text class="etq" x="{M_IZQ + an + 10}" y="{y + 4:.1f}">{texto}</text>')
    partes.append("</svg>")
    return "".join(partes)


def _sup(n: int) -> str:
    return str(round(math.log10(n))).translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹"))


def _tarjeta(e: dict) -> str:
    filas = e["filas"]
    ultimo = filas[-1]
    veces = ultimo["ingenua"] / ultimo["estructura"]
    pe, pi = _pendiente(filas, "estructura"), _pendiente(filas, "ingenua")
    extra_th, extra = "", lambda f: ""
    if "comparaciones_estructura" in ultimo:
        extra_th = "<th>Comparaciones BK</th>"
        extra = lambda f: f"<td>{f['comparaciones_estructura']:,.0f} de {f['n']:,}</td>"  # noqa: E731
    if "recalculos_pct" in ultimo:
        extra_th = "<th>Cambios O(b)</th>"
        extra = lambda f: f"<td>{f['recalculos_pct']} %</td>"  # noqa: E731
    tabla = "".join(
        f"<tr><td>{f['n']:,}</td><td>{_fmt(f['estructura'])}</td><td>{_fmt(f['ingenua'])}</td>"
        f"<td>{f['ingenua'] / f['estructura']:,.1f}×</td>{extra(f)}</tr>" for f in filas
    )
    planes = ""
    if "plan_estructura" in ultimo:
        planes = (f"<details><summary>Plan de SQLite (EXPLAIN QUERY PLAN)</summary>"
                  f"<p>Con índice: <code>{html.escape(ultimo['plan_estructura'])}</code><br>"
                  f"Sin índice: <code>{html.escape(ultimo['plan_ingenua'])}</code></p></details>")
    return f"""<section class="card">
<h2>{html.escape(e['titulo'])}</h2>
<p class="meta">{html.escape(e['modulo'])} · teoría: O({e['teoria'][0]}) contra O({e['teoria'][1]})</p>
<div class="leyenda"><span style="--c:var(--series-1)">{html.escape(e['estructura'])}</span>
<span style="--c:var(--series-2)">{html.escape(e['ingenua'])}</span><span class="teo">curva teórica</span></div>
{_grafico(e)}
<p class="conclusion">Con n = {ultimo['n']:,}, la estructura es <b>{veces:,.0f} veces</b> más rápida.
Exponente medido: {pe:.2f} contra {pi:.2f} (0 = constante, 1 = lineal).</p>
<table><thead><tr><th>n</th><th>Estructura</th><th>Ingenua</th><th>Ventaja</th>{extra_th}</tr></thead>
<tbody>{tabla}</tbody></table>{planes}
</section>"""


def escribir_html(informe: dict, ruta: Path) -> None:
    datos = informe["datos"]
    origen = (f"los {datos['equipos']} equipos y las {datos['cuotas']} cuotas reales de {datos['ligas']} ligas"
              if datos["ligas"] else "nombres y cuotas de ejemplo")
    tarjetas = "\n".join(_tarjeta(e) for e in informe["experimentos"] if e["filas"])
    ruta.write_text(f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Informe de experimentos: estructuras de datos</title><style>{ESTILO}</style></head>
<body><main class="viz-root">
<h1>Informe de experimentos: estructuras de datos</h1>
<p class="sub">Cada estructura del proyecto contra su versión ingenua (documento del proyecto, secc. 10).
Tiempo medio por operación, el mejor de 3 repeticiones (el alias aproximado se mide una sola vez), en escala logarítmica en ambos ejes: una recta
horizontal es costo constante y una recta de pendiente 1 es costo lineal. Las líneas punteadas son la
curva teórica escalada al primer punto. Datos generados a partir de {origen}. Medido el {html.escape(informe['fecha_utc'])} (UTC).</p>
<div class="grid">
{tarjetas}
</div>
<p class="sub" style="margin-top:20px">La reconexión se mide sobre el flujo en memoria que imita a Redis Streams
(esta PC no tiene Redis); el costo O(k) es el mismo que el de XRANGE.</p>
</main></body></html>""", encoding="utf-8")
