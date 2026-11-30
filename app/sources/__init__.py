"""Capa de entrada de datos y adaptadores de microservicios."""

from .errors import (
    ConfiguracionIncompletaError,
    DatosNoDisponiblesError,
    DependenciaError,
    ErrorDatos,
    PlantaNoEncontradaError,
    RangoInvalidoError,
)
from .http import AsyncClienteHttp, ClienteHttp, formatear_rfc3339, validar_y_formatear_rango_rfc3339
from .inventario import AsyncInventarioClient, InventarioClient, validar_id_activo, validar_id_planta
from .models import (
    Activo,
    Agregado,
    Lectura,
    Planta,
    PuntoSerie,
    ReporteGeneracion,
    ResultadoSeries,
    SeriePlanta,
)
from .reportes import AsyncReportesClient, ReportesClient, normalizar_fecha_rfc3339, validar_rango_reportes
from .service import DataInputService
from .telemetria import AsyncTelemetriaClient, TelemetriaClient

__all__ = [
    "Activo",
    "Agregado",
    "AsyncClienteHttp",
    "AsyncInventarioClient",
    "AsyncReportesClient",
    "AsyncTelemetriaClient",
    "ClienteHttp",
    "ConfiguracionIncompletaError",
    "DataInputService",
    "DatosNoDisponiblesError",
    "DependenciaError",
    "ErrorDatos",
    "InventarioClient",
    "Lectura",
    "Planta",
    "PlantaNoEncontradaError",
    "PuntoSerie",
    "RangoInvalidoError",
    "ReporteGeneracion",
    "ReportesClient",
    "ResultadoSeries",
    "SeriePlanta",
    "TelemetriaClient",
    "formatear_rfc3339",
    "normalizar_fecha_rfc3339",
    "validar_id_activo",
    "validar_id_planta",
    "validar_rango_reportes",
    "validar_y_formatear_rango_rfc3339",
]
