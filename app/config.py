"""Configuración del servicio leída desde variables de entorno.

Se evalúa en cada petición para que los tests y los cambios de `.env`
no obliguen a reiniciar el proceso. Los valores por defecto están pensados
para el modo demo del Avance 1.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path


_ENV_CARGADO = False


def _cargar_env_local() -> None:
    """Carga variables desde archivo .env local una sola vez si no están en os.environ."""
    global _ENV_CARGADO
    if _ENV_CARGADO or os.getenv("PYTEST_CURRENT_TEST"):
        return
    _ENV_CARGADO = True
    rutas = [
        Path(".env"),
        Path(__file__).resolve().parent.parent / ".env",
        Path("/app/.env"),
    ]
    for ruta in rutas:
        if ruta.exists() and ruta.is_file():
            try:
                for linea in ruta.read_text(encoding="utf-8").splitlines():
                    linea = linea.strip()
                    if not linea or linea.startswith("#") or "=" not in linea:
                        continue
                    k, v = linea.split("=", 1)
                    k = k.strip()
                    v = v.strip().strip("'\"")
                    if k and k not in os.environ:
                        os.environ[k] = v
                break
            except Exception:
                pass


def _bool(nombre: str, defecto: bool) -> bool:
    valor = os.getenv(nombre)
    if valor is None or not valor.strip():
        return defecto
    return valor.strip().lower() in {"1", "true", "yes", "si", "sí", "on"}


def _first_str(nombres: list[str], defecto: str = "") -> str:
    for nombre in nombres:
        valor = os.getenv(nombre)
        if valor is not None and valor.strip():
            return valor.strip()
    return defecto


def _int(nombres: list[str] | str, defecto: int, minimo: int | None = None) -> int:
    if isinstance(nombres, str):
        nombres = [nombres]
    for nombre in nombres:
        valor = os.getenv(nombre)
        if valor is None or not valor.strip():
            continue
        try:
            numero = int(valor)
        except ValueError:
            continue
        if minimo is not None and numero < minimo:
            return minimo
        return numero
    return defecto


def _float(nombres: list[str] | str, defecto: float, minimo: float | None = None) -> float:
    if isinstance(nombres, str):
        nombres = [nombres]
    for nombre in nombres:
        valor = os.getenv(nombre)
        if valor is None or not valor.strip():
            continue
        try:
            numero = float(valor)
        except ValueError:
            continue
        if minimo is not None and numero < minimo:
            return minimo
        return numero
    return defecto


def _url(nombres: list[str] | str) -> str | None:
    if isinstance(nombres, str):
        nombres = [nombres]
    for nombre in nombres:
        valor = os.getenv(nombre, "").strip()
        if valor:
            return valor.rstrip("/")
    return None


@dataclass(frozen=True)
class Config:
    """Parámetros operativos del servicio."""

    demo_mode: bool
    demo_plantas: int
    demo_dias: int
    demo_fallback: bool
    inventario_url: str | None
    telemetria_url: str | None
    reportes_url: str | None
    equipo_consumidor: str
    http_timeout: float
    http_retries: int
    fetch_workers: int
    max_workers: int
    parallel_backend: str
    max_concurrent_requests: int
    max_rango_dias: int
    max_paginas: int
    validar_activos: bool
    reportes_generar_si_vacio: bool
    log_level: str

    @classmethod
    def desde_entorno(cls) -> "Config":
        _cargar_env_local()
        backend = os.getenv("PARALLEL_BACKEND", "thread").strip().lower()
        if backend not in {"thread", "process", "auto"}:
            backend = "thread"
        return cls(
            demo_mode=_bool("DEMO_MODE", True),
            demo_plantas=_int("DEMO_PLANTAS", 80, minimo=1),
            demo_dias=_int("DEMO_DIAS", 30, minimo=2),
            demo_fallback=_bool("DEMO_FALLBACK", False),
            inventario_url=_url(["INVENTARIO_URL", "INVENTARIO_BASE_URL"]),
            telemetria_url=_url(["TELEMETRIA_URL", "TELEMETRIA_BASE_URL"]),
            reportes_url=_url(["REPORTES_URL", "REPORTES_BASE_URL"]),
            equipo_consumidor=_first_str(["EQUIPO_CONSUMIDOR", "X_EQUIPO_CONSUMIDOR"], "equipo-5"),
            http_timeout=_float(["HTTP_TIMEOUT", "HTTP_TIMEOUT_SECONDS"], 5.0, minimo=0.5),
            http_retries=_int(["HTTP_RETRIES", "HTTP_MAX_RETRIES"], 2, minimo=0),
            fetch_workers=_int("FETCH_WORKERS", 8, minimo=1),
            max_workers=_int("MAX_WORKERS", 2, minimo=1),
            parallel_backend=backend,
            max_concurrent_requests=_int("MAX_CONCURRENT_REQUESTS", 1, minimo=1),
            max_rango_dias=_int("MAX_RANGO_DIAS", 31, minimo=1),
            max_paginas=_int("MAX_PAGINAS", 50, minimo=1),
            validar_activos=_bool("VALIDAR_ACTIVOS", True),
            reportes_generar_si_vacio=_bool("REPORTES_GENERAR_SI_VACIO", False),
            log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        )
