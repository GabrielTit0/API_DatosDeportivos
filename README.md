# Plataforma y API de Datos Deportivos (Version5)

Proyecto del curso SIS210, Algoritmos y Estructuras de Datos.

## Estructura

```
Version5/
├── .venv/                  entorno de Python 3.12 propio
├── OddsHarvester/          código base (MIT, Jordan Tete), instalado en modo editable
│   ├── LICENSE.txt         licencia original: se conserva
│   ├── src/oddsharvester/  aquí se edita el scraper
│   └── tests/              pruebas del código base
├── API/
│   ├── fuentes/
│   │   ├── base.py                  interfaz Fuente + Partido, Cuota, Origen
│   │   ├── oddsharvester_fuente.py  adaptador: llama a run_scraper() desde Python
│   │   └── __init__.py              fábrica crear_fuente("oddsharvester")
│   └── prueba_liga1.py     primera prueba con la Liga 1
└── datos/
    ├── crudos/             respuesta original de cada consulta (RF-04)
    └── liga1_resultados.json
```

## Instalar (una sola vez)

```powershell
uv venv --python 3.12 .venv
$env:VIRTUAL_ENV = "$PWD\.venv"; uv pip install -e .\OddsHarvester "playwright==1.65.2" pytest pytest-asyncio boto3
```

`-e` (editable) hace que cualquier cambio en `OddsHarvester/src` se use de inmediato, sin reinstalar.
Playwright queda en 1.65.2 para usar el Chromium que ya está descargado en esta PC.

## Usar

```powershell
.venv\Scripts\python -m API.prueba_liga1
```

Pruebas del código base:

```powershell
cd OddsHarvester; ..\.venv\Scripts\python -m pytest -q -p no:cacheprovider
```

Las grabaciones de `OddsHarvester/tests/integration/fixtures/` (273 MB) no están en el repositorio.
Las pruebas unitarias no las necesitan; las de integración vienen desactivadas por defecto.

## Cambios hechos al código de OddsHarvester

Todos están marcados con el comentario `Cambio del proyecto (Version5)`.

1. `core/match_details.py`: lee fechas con meses en español ("13 dic. 2026"). Antes, la fecha de esos
   partidos quedaba vacía. Prueba: `tests/core/test_match_details.py`.

## Licencia

OddsHarvester es software MIT de Jordan Tete (https://github.com/jordantete/OddsHarvester).
Su licencia está en `OddsHarvester/LICENSE.txt` y debe conservarse en cualquier copia.
