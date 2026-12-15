"""Página HTML de la demo (un solo archivo, sin internet ni librerías externas)."""

from __future__ import annotations

from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo

LIMA = ZoneInfo("America/Lima")
COLORES = ["#2563eb", "#dc2626", "#16a34a", "#d97706", "#7c3aed", "#0891b2", "#db2777", "#4b5563"]
NOMBRE_RESULTADO = {"1": "Local", "X": "Empate", "2": "Visitante", "odds_over": "Más de 2.5",
                    "odds_under": "Menos de 2.5", "btts_yes": "Ambos marcan: sí", "btts_no": "Ambos marcan: no"}


def _hora(iso: str | None, formato: str = "%d/%m %H:%M") -> str:
    if not iso:
        return "—"
    iso = iso.replace(" UTC", "+00:00")  # OddsHarvester escribe "2026-12-13 22:00:00 UTC"
    return datetime.fromisoformat(iso).astimezone(LIMA).strftime(formato)


def _e(valor) -> str:
    return escape("" if valor is None else str(valor))


def _tabla(cabecera: list[str], filas: list[list[str]], clase: str = "") -> str:
    th = "".join(f"<th>{c}</th>" for c in cabecera)
    tr = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in fila) + "</tr>" for fila in filas)
    return f'<table class="{clase}"><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table>'


def _grafico_historial(series: dict[str, list[list]], ancho: int = 760, alto: int = 280) -> str:
    """Líneas escalonadas: cuota de cada casa en el tiempo."""
    puntos = [(datetime.fromisoformat(h).timestamp(), c) for s in series.values() for h, c in s]
    if not puntos:
        return "<p class='nota'>Sin historial.</p>"
    x0, x1 = min(p[0] for p in puntos), max(p[0] for p in puntos)
    y0, y1 = min(p[1] for p in puntos), max(p[1] for p in puntos)
    y0, y1 = y0 - 0.05, y1 + 0.05
    m = {"i": 48, "d": 130, "s": 12, "b": 28}
    def px(t): return m["i"] + (t - x0) / ((x1 - x0) or 1) * (ancho - m["i"] - m["d"])
    def py(c): return m["s"] + (y1 - c) / ((y1 - y0) or 1) * (alto - m["s"] - m["b"])
    partes = []
    for k in range(5):  # rejilla horizontal
        c = y0 + (y1 - y0) * k / 4
        partes.append(f'<line x1="{m["i"]}" x2="{ancho - m["d"]}" y1="{py(c):.1f}" y2="{py(c):.1f}" class="rejilla"/>'
                      f'<text x="{m["i"] - 6}" y="{py(c) + 4:.1f}" class="eje" text-anchor="end">{c:.2f}</text>')
    for k in range(4):  # marcas de tiempo
        t = x0 + (x1 - x0) * k / 3
        etiqueta = datetime.fromtimestamp(t, LIMA).strftime("%d/%m %H:%M")
        partes.append(f'<text x="{px(t):.1f}" y="{alto - 8}" class="eje" text-anchor="middle">{etiqueta}</text>')
    etiquetas = []
    for i, (casa, serie) in enumerate(sorted(series.items())):
        color = COLORES[i % len(COLORES)]
        coords, previo = [], None
        for h, c in serie:
            x, y = px(datetime.fromisoformat(h).timestamp()), py(c)
            if previo is not None:
                coords.append(f"{x:.1f},{previo:.1f}")
            coords.append(f"{x:.1f},{y:.1f}")
            previo = y
        partes.append(f'<polyline points="{" ".join(coords)}" fill="none" stroke="{color}" stroke-width="2"/>')
        etiquetas.append([py(serie[-1][1]), color, f"{_e(casa)} {serie[-1][1]:.2f}"])
    etiquetas.sort()  # leyendas al final de cada línea, separadas al menos 14 px para que no se monten
    for k in range(1, len(etiquetas)):
        etiquetas[k][0] = max(etiquetas[k][0], etiquetas[k - 1][0] + 14)
    for y, color, texto in etiquetas:
        partes.append(f'<text x="{ancho - m["d"] + 8}" y="{y + 4:.1f}" fill="{color}" class="leyenda">{texto}</text>')
    return f'<svg viewBox="0 0 {ancho} {alto}" role="img" aria-label="Historial de cuotas">{"".join(partes)}</svg>'


def _barras(votos: dict, mercado: dict | None) -> str:
    filas = []
    for r in ("1", "X", "2"):
        v = votos.get(r, 0)
        p = (mercado or {}).get(r, 0) * 100
        filas.append(
            f"<div class='barra'><span class='etq'>{NOMBRE_RESULTADO[r]}</span>"
            f"<div class='pista'><div class='lleno com' style='width:{v}%'></div></div><span>{v:.0f} % votos</span>"
            f"<div class='pista'><div class='lleno mer' style='width:{p:.0f}%'></div></div><span>{p:.0f} % mercado</span></div>"
        )
    return "".join(filas)


def generar_html(inf: dict) -> str:
    partidos = inf.get("partidos", [])
    secciones = []

    # Resumen
    total_cuotas = sum(p["n_cuotas"] for p in partidos)
    fav = inf.get("favorito", {})
    kpis = [
        (len(partidos), "partidos detallados"),
        (total_cuotas, "cuotas normalizadas"),
        (len(inf.get("margenes", [])), "casas de apuestas"),
        (inf.get("historial", {}).get("n_puntos", 0), "movimientos de cuota"),
        (f"{fav.get('aciertos', 0)}/{fav.get('evaluados', 0)}", "aciertos del favorito"),
    ]
    secciones.append("<div class='kpis'>" + "".join(
        f"<div class='kpi'><b>{_e(v)}</b><span>{t}</span></div>" for v, t in kpis) + "</div>")

    # Resultados
    filas = []
    for p in partidos:
        m = {(x["submercado"], x["resultado"]): x for x in p["mejores"]}
        def celda(s, r):
            x = m.get((s, r))
            return f"{x['cuota']:.2f}<small>{_e(x['casa'])}</small>" if x else "—"
        filas.append([
            _hora(p["inicio_utc"]),
            f"<a href='{_e(p['url'])}'>{_e(p['local'])} <b>{_e(p['goles_local'])}-{_e(p['goles_visitante'])}</b> {_e(p['visitante'])}</a>",
            celda("1X2", "1"), celda("1X2", "X"), celda("1X2", "2"),
            celda("Over/Under +2.5", "odds_over"), celda("Both Teams to Score", "btts_yes"),
            str(p["n_casas"]),
        ])
    secciones.append(
        "<section><h2>Resultados de la temporada y mejor cuota de cada resultado</h2>"
        "<p class='nota'>Mejor cuota decimal entre todas las casas (tabla hash por mercado y resultado, una pasada O(n)). "
        "Hora de Lima; se guarda en UTC.</p>"
        + _tabla(["Fecha", "Partido", "1", "X", "2", "Más 2.5", "Ambos marcan", "Casas"], filas, "num") + "</section>")

    # Márgenes
    if inf.get("margenes"):
        maximo = max(x["margen"] for x in inf["margenes"]) or 1
        filas = [[_e(x["casa"]), f"{x['margen'] * 100:.1f} %",
                  f"<div class='pista'><div class='lleno mer' style='width:{x['margen'] / maximo * 100:.0f}%'></div></div>"]
                 for x in inf["margenes"]]
        secciones.append(
            "<section><h2>Margen de cada casa en 1X2</h2><p class='nota'>Margen = Σ 1/cuota − 1. "
            "Menos margen significa mejores cuotas para el apostador.</p>" + _tabla(["Casa", "Margen", ""], filas) + "</section>")

    # Historial
    h = inf.get("historial")
    if h:
        graficos = "".join(
            f"<h3>{NOMBRE_RESULTADO[r]}</h3>" + _grafico_historial(h["series"][r]) for r in ("1", "X", "2") if h["series"].get(r))
        secciones.append(f"<section><h2>Cómo se movieron las cuotas: {_e(h['partido'])}</h2>"
                         f"<p class='nota'>Inicio: {_hora(h['inicio_utc'], '%d/%m/%Y %H:%M')} (hora de Lima). "
                         f"{h['n_puntos']} cambios registrados por OddsPortal.</p>{graficos}</section>")

    # Equipo
    eq = inf.get("equipo", {})
    f = eq.get("ficha")
    if f:
        datos = [("Nombre completo", f.get("full_name")), ("Ciudad", f.get("town")), ("Estadio", f.get("venue")),
                 ("Entrenador", f.get("coach")), ("Últimos resultados", f.get("form")),
                 ("Goles a favor / en contra por partido", f"{f.get('avg_goals_scored')} / {f.get('avg_goals_conceded')}"),
                 ("Partidos con más de 2.5 goles", f"{f.get('over_2_5_pct')} %"), ("Ambos marcan", f"{f.get('btts_pct')} %")]
        logo = f"<img src='{_e(f.get('logo_url'))}' alt='' class='logo'>" if f.get("logo_url") else ""
        filas = [[_hora(x.get("kickoff_utc")), f"{_e(x['home_team'])} <b>{_e(x.get('home_score') or '')}-{_e(x.get('away_score') or '')}</b> {_e(x['away_team'])}",
                  _e(x.get("tournament"))] for x in eq.get("partidos", [])]
        busqueda = ", ".join(f"{_e(b['nombre'])} ({_e(b['pais'])})" for b in eq.get("busqueda", []))
        secciones.append(
            f"<section><h2>{logo}Ficha de equipo: {_e(f.get('name'))}</h2>"
            f"<p class='nota'>Búsqueda «{_e(f.get('name'))}»: {busqueda}</p><div class='dos'>"
            + _tabla(["Dato", "Valor"], [[a, _e(b)] for a, b in datos])
            + _tabla(["Fecha", "Partido", "Torneo"], filas) + "</div></section>")

    # Comunidad
    c = inf.get("comunidad")
    if c and c.get("votos"):
        secciones.append(f"<section><h2>Comunidad frente al mercado: {_e(c['partido'])} ({_e(c['resultado'])})</h2>"
                         "<p class='nota'>Votos de los usuarios de OddsPortal y probabilidad implícita de las mejores cuotas "
                         "(sin margen).</p>" + _barras(c["votos"], c.get("mercado")) + "</section>")

    # Alias
    a = inf.get("alias")
    if a:
        filas = [[f"<code>{_e(e['entrada'])}</code>", f"<code>{_e(e['normalizado'])}</code>",
                  _e(e["exacto"]) if e["exacto"] else "—", _e(", ".join(e["candidatos"])) or "—",
                  str(e["comparaciones_bk"]) if not e["exacto"] else "1 (hash)"] for e in a["ejemplos"]]
        secciones.append(
            f"<section><h2>Normalización de nombres de equipos</h2><p class='nota'>{a['n_alias']} alias en la tabla hash. "
            "Si no hay alias exacto, el árbol BK propone candidatos a 2 ediciones o menos (distancia de Levenshtein) "
            f"sin comparar contra todos (la búsqueda lineal haría {a['n_alias']} comparaciones).</p>"
            + _tabla(["Nombre recibido", "Normalizado", "Alias exacto", "Candidatos (BK)", "Comparaciones"], filas) + "</section>")

    tiempos = ", ".join(f"{k} {v:.0f} s" for k, v in inf.get("tiempos", {}).items())
    return f"""<!DOCTYPE html>
<html lang="es"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Demo Liga 1 · Plataforma y API de Datos Deportivos</title>
<style>
:root {{ --tinta:#111827; --suave:#6b7280; --borde:#e5e7eb; --fondo:#f9fafb; --acento:#2563eb; }}
* {{ box-sizing:border-box; }}
body {{ margin:0; font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif; color:var(--tinta); background:var(--fondo); }}
header {{ background:#0f172a; color:#fff; padding:28px 40px; }}
header h1 {{ margin:0 0 4px; font-size:26px; }} header p {{ margin:0; color:#cbd5e1; }}
main {{ max-width:1100px; margin:0 auto; padding:24px 20px 60px; }}
section {{ background:#fff; border:1px solid var(--borde); border-radius:10px; padding:20px 24px; margin:18px 0; }}
h2 {{ font-size:19px; margin:0 0 6px; display:flex; align-items:center; gap:10px; }} h3 {{ font-size:15px; margin:16px 0 4px; }}
.nota {{ color:var(--suave); margin:0 0 12px; font-size:13px; }}
table {{ border-collapse:collapse; width:100%; font-size:14px; }}
th {{ text-align:left; font-weight:600; color:var(--suave); border-bottom:2px solid var(--borde); padding:6px 8px; }}
td {{ border-bottom:1px solid var(--borde); padding:6px 8px; vertical-align:top; }}
table.num td:nth-child(n+3) {{ font-variant-numeric:tabular-nums; }}
td small {{ display:block; color:var(--suave); font-size:11px; }}
a {{ color:inherit; text-decoration:none; }} a:hover {{ color:var(--acento); }}
.kpis {{ display:grid; grid-template-columns:repeat(5,1fr); gap:12px; }}
.kpi {{ background:#fff; border:1px solid var(--borde); border-radius:10px; padding:14px 16px; }}
.kpi b {{ display:block; font-size:26px; }} .kpi span {{ color:var(--suave); font-size:13px; }}
.pista {{ background:#eef2f7; border-radius:4px; height:12px; min-width:120px; flex:1; }}
.lleno {{ height:100%; border-radius:4px; }} .mer {{ background:var(--acento); }} .com {{ background:#f59e0b; }}
.barra {{ display:grid; grid-template-columns:90px 1fr 110px 1fr 110px; gap:10px; align-items:center; margin:8px 0; font-size:14px; }}
.dos {{ display:grid; grid-template-columns:1fr 1.4fr; gap:20px; }}
.logo {{ width:32px; height:32px; }}
svg {{ width:100%; height:auto; }} .rejilla {{ stroke:#eef2f7; }} .eje {{ fill:var(--suave); font-size:11px; }} .leyenda {{ font-size:11px; font-weight:600; }}
footer {{ color:var(--suave); font-size:12px; text-align:center; }}
@media (max-width:800px) {{ .kpis,.dos {{ grid-template-columns:1fr 1fr; }} .barra {{ grid-template-columns:1fr; }} }}
</style></head><body>
<header><h1>Liga 1 de Perú: cuotas y resultados</h1>
<p>Fuente: {_e(inf.get('fuente'))} · generado {_hora(inf.get('generado_utc'), '%d/%m/%Y %H:%M')} (hora de Lima)
· próximos partidos: {_e(inf.get('proximos', 0))}</p></header>
<main>{''.join(secciones)}
<footer>SIS210 · Algoritmos y Estructuras de Datos · Tiempos de recolección: {_e(tiempos)}<br>
OddsHarvester es software MIT de Jordan Tete. Datos de OddsPortal, solo para uso académico.</footer></main></body></html>"""
