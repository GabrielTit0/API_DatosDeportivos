"""Catálogo de ligas: qué ligas tiene Kancha y de qué fuente sale cada una.

Para agregar una liga basta una línea aquí: la base, la API y la página la toman de esta lista.
Los `id` son los mismos que usa OddsHarvester, para que una liga no cambie de nombre si cambia de fuente.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Liga:
    id: str
    nombre: str
    pais: str
    fuente: str  # nombre en API.fuentes.FUENTES
    codigo: str = ""  # nombre de la liga dentro de la fuente
    por_temporada: bool = True  # football-data: un archivo por temporada, o uno solo con todas
    nivel: int = 1


LIGAS: dict[str, Liga] = {
    liga.id: liga
    for liga in [
        Liga("peru-liga-1", "Liga 1", "Perú", "oddsharvester"),
        Liga("england-premier-league", "Premier League", "Inglaterra", "football-data", "E0"),
        Liga("spain-laliga", "LaLiga", "España", "football-data", "SP1"),
        Liga("italy-serie-a", "Serie A", "Italia", "football-data", "I1"),
        Liga("germany-bundesliga", "Bundesliga", "Alemania", "football-data", "D1"),
        Liga("france-ligue-1", "Ligue 1", "Francia", "football-data", "F1"),
        Liga("brazil-serie-a", "Brasileirão", "Brasil", "football-data", "BRA", por_temporada=False),
        Liga("argentina-liga-profesional", "Liga Profesional", "Argentina", "football-data", "ARG", por_temporada=False),
        Liga("mexico-liga-mx", "Liga MX", "México", "football-data", "MEX", por_temporada=False),
    ]
}

# Nombres que football-data.co.uk abrevia -> nombre que se muestra. La abreviatura queda como alias.
NOMBRES_OFICIALES: dict[tuple[str, str], str] = {
    (pais, corto): completo
    for pais, nombres in {
        "Inglaterra": {
            "Man United": "Manchester United", "Man City": "Manchester City", "Nott'm Forest": "Nottingham Forest",
            "Wolves": "Wolverhampton", "Spurs": "Tottenham",
        },
        "España": {
            "Ath Madrid": "Atlético de Madrid", "Ath Bilbao": "Athletic de Bilbao", "Sociedad": "Real Sociedad",
            "Vallecano": "Rayo Vallecano", "Espanol": "Espanyol", "Celta": "Celta de Vigo", "Betis": "Real Betis",
            "La Coruna": "Deportivo La Coruña", "Alaves": "Alavés", "Leganes": "Leganés", "Malaga": "Málaga",
            "Santander": "Racing de Santander", "Sp Gijon": "Sporting de Gijón",
        },
        "Italia": {"Milan": "AC Milan", "Verona": "Hellas Verona"},
        "Alemania": {
            "Bayern Munich": "Bayern Múnich", "Dortmund": "Borussia Dortmund", "Leverkusen": "Bayer Leverkusen",
            "M'gladbach": "Borussia Mönchengladbach", "Ein Frankfurt": "Eintracht Frankfurt", "FC Koln": "Colonia",
            "Hertha": "Hertha Berlín", "Hamburg": "Hamburgo",
        },
        "Francia": {
            "Paris SG": "Paris Saint-Germain", "St Etienne": "Saint-Étienne", "Marseille": "Olympique de Marsella",
            "Lyon": "Olympique de Lyon",
        },
    }.items()
    for corto, completo in nombres.items()
}
