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
from .models import Activo, Agregado, Lectura, Planta, PuntoSerie, ResultadoSeries, SeriePlanta

__all__ = [
    "Activo",
    "Agregado",
    "AsyncClienteHttp",
    "AsyncInventarioClient",
    "ClienteHttp",
    "ConfiguracionIncompletaError",
    "DatosNoDisponiblesError",
    "DependenciaError",
    "ErrorDatos",
    "InventarioClient",
    "Lectura",
    "Planta",
    "PlantaNoEncontradaError",
    "PuntoSerie",
    "RangoInvalidoError",
    "ResultadoSeries",
    "SeriePlanta",
    "formatear_rfc3339",
    "validar_id_activo",
    "validar_id_planta",
    "validar_y_formatear_rango_rfc3339",
]
