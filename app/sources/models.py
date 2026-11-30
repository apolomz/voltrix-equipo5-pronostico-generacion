"""Modelos de las APIs proveedoras y series normalizadas (Pydantic v2)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
import re
from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field

REGEX_PLANTA_ID = re.compile(r"^PL-(0[0-7][1-9]|0[1-8]0)$")
REGEX_ACTIVO_ID = re.compile(r"^PL-(0[0-7][1-9]|0[1-8]0)-(PS|TB|BB)-\d{2}$")

TipoEstadoLectura = Literal["operativo", "en_mantenimiento", "fuera_de_servicio"]
TipoActivoLectura = Literal["panel_solar", "turbina", "banco_baterias"]


class ModeloUpstream(BaseModel):
    """Los contratos de otros equipos pueden evolucionar; ignoramos campos extra."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class ResumenPorTipo(ModeloUpstream):
    panel_solar: int = Field(default=0, validation_alias=AliasChoices("panel_solar", "panelSolar"))
    turbina: int = 0
    banco_baterias: int = Field(default=0, validation_alias=AliasChoices("banco_baterias", "bancoBaterias"))


class ResumenPorEstado(ModeloUpstream):
    operativo: int = 0
    en_mantenimiento: int = Field(default=0, validation_alias=AliasChoices("en_mantenimiento", "enMantenimiento"))
    fuera_de_servicio: int = Field(default=0, validation_alias=AliasChoices("fuera_de_servicio", "fueraDeServicio"))


class ResumenPlanta(ModeloUpstream):
    total_activos: int = Field(default=0, validation_alias=AliasChoices("totalActivos", "total_activos"))
    por_tipo: ResumenPorTipo | None = Field(default=None, validation_alias=AliasChoices("porTipo", "por_tipo"))
    por_estado: ResumenPorEstado | None = Field(default=None, validation_alias=AliasChoices("porEstado", "por_estado"))


class Planta(ModeloUpstream):
    id: str = Field(validation_alias=AliasChoices("id", "plantaId", "planta_id", "codigo"))
    nombre: str = Field(default="", validation_alias=AliasChoices("nombre", "name", "descripcion"))
    tipo: str = Field(default="solar", validation_alias=AliasChoices("tipo", "tipoPlanta", "tipo_planta"))
    cliente_id: str | None = Field(default=None, validation_alias=AliasChoices("clienteId", "cliente_id"))
    municipio: str | None = None
    capacidad_instalada_kw: float = Field(
        default=0.0,
        validation_alias=AliasChoices(
            "capacidadInstaladaKw",
            "capacidad_instalada_kw",
            "capacidadNominalKw",
            "capacidad_nominal_kw",
            "capacidadKw",
            "capacidad_kw",
        ),
    )
    creado_en: datetime | str | None = Field(default=None, validation_alias=AliasChoices("creadoEn", "creado_en"))
    resumen: ResumenPlanta | None = None
    estado: str | None = Field(default=None, validation_alias=AliasChoices("estado", "estadoOperativo"))
    ubicacion: str | None = None

    @property
    def capacidad_nominal_kw(self) -> float:
        return self.capacidad_instalada_kw

    @property
    def es_operativa(self) -> bool:
        """Determina si la planta es operativa.

        En el contrato de Equipo 1, el objeto Planta no incluye campo 'estado'.
        Se valida que resumen.porEstado.operativo > 0 si resumen está disponible;
        si resumen es None (ej. en catálogo GET /plantas), se asume True.
        """
        if self.resumen and self.resumen.por_estado is not None:
            return self.resumen.por_estado.operativo > 0
        if self.estado is not None:
            return self.estado.lower() in {"operativo", "operativa", "activo", "activa", "ok"}
        return True


class Activo(ModeloUpstream):
    id: str = Field(validation_alias=AliasChoices("id", "activoId", "activo_id"))
    planta_id: str = Field(validation_alias=AliasChoices("plantaId", "planta_id"))
    tipo: str = Field(default="panel_solar", validation_alias=AliasChoices("tipo", "tipoActivo", "tipo_activo"))
    estado: str = Field(
        default="operativo",
        validation_alias=AliasChoices("estado", "estadoOperativo", "estado_operativo"),
    )
    capacidad_nominal_kw: float = Field(
        default=0.0,
        validation_alias=AliasChoices(
            "capacidadNominalKw", "capacidad_nominal_kw", "capacidadKw", "capacidad_kw"
        ),
    )
    fecha_instalacion: str | None = Field(
        default=None,
        validation_alias=AliasChoices("fechaInstalacion", "fecha_instalacion"),
    )
    actualizado_en: datetime | str | None = Field(
        default=None,
        validation_alias=AliasChoices("actualizadoEn", "actualizado_en"),
    )

    @property
    def es_operativo(self) -> bool:
        return self.estado.lower() in {"operativo", "operativa", "activo", "activa", "ok"}


class Lectura(ModeloUpstream):
    planta_id: str = Field(validation_alias=AliasChoices("plantaId", "planta_id"))
    activo_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("activoId", "activo_id"),
    )
    fecha_hora: datetime = Field(validation_alias=AliasChoices("fechaHora", "fecha_hora"))
    metrica: str
    valor: float
    unidad: str = ""
    estado_reportado: TipoEstadoLectura | None = Field(
        default=None,
        validation_alias=AliasChoices("estadoReportado", "estado_reportado"),
    )


class Agregado(ModeloUpstream):
    planta_id: str = Field(validation_alias=AliasChoices("plantaId", "planta_id"))
    activo_id: str | None = Field(
        default=None,
        validation_alias=AliasChoices("activoId", "activo_id"),
    )
    tipo_activo: str | None = Field(
        default=None,
        validation_alias=AliasChoices("tipoActivo", "tipo_activo"),
    )
    granularidad: str = "dia"
    periodo_inicio: datetime = Field(
        validation_alias=AliasChoices("periodoInicio", "periodo_inicio")
    )
    periodo_fin: datetime | None = Field(
        default=None,
        validation_alias=AliasChoices("periodoFin", "periodo_fin"),
    )
    energia_kwh: float = Field(
        validation_alias=AliasChoices("energiaKwh", "energia_kwh", "generacionKwh", "generacion_kwh")
    )
    potencia_promedio_kw: float | None = Field(
        default=None,
        validation_alias=AliasChoices("potenciaPromedioKw", "potencia_promedio_kw"),
    )
    potencia_maxima_kw: float | None = Field(
        default=None,
        validation_alias=AliasChoices("potenciaMaximaKw", "potencia_maxima_kw"),
    )
    numero_lecturas: int | None = Field(
        default=None,
        validation_alias=AliasChoices("numeroLecturas", "numero_lecturas"),
    )
    capacidad_nominal_kw: float | None = Field(
        default=None,
        validation_alias=AliasChoices("capacidadNominalKw", "capacidad_nominal_kw"),
    )
    factor_planta: float | None = Field(
        default=None,
        validation_alias=AliasChoices("factorPlanta", "factor_planta"),
    )
    generado_en: datetime | str | None = Field(
        default=None,
        validation_alias=AliasChoices("generadoEn", "generado_en"),
    )


ReporteGeneracion = Agregado


@dataclass(frozen=True)
class PuntoSerie:
    periodo: datetime
    generacion_kwh: float


@dataclass
class SeriePlanta:
    planta_id: str
    puntos: list[PuntoSerie]
    origen: str
    estado_planta: str = "operativo"
    advertencias: list[str] = field(default_factory=list)


@dataclass
class ResultadoSeries:
    series: list[SeriePlanta]
    origen_datos: str
    advertencias: list[str] = field(default_factory=list)


def extraer_lista(payload: Any, claves: tuple[str, ...] = ("datos", "data", "items", "plantas", "activos")) -> list[Any]:
    """Acepta listas directas o payload paginado con clave contenedora."""
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for clave in claves:
            valor = payload.get(clave)
            if isinstance(valor, list):
                return valor
    return []


def extraer_total(payload: Any) -> int | None:
    if isinstance(payload, dict):
        for clave in ("total", "totalElementos", "count"):
            valor = payload.get(clave)
            if isinstance(valor, int):
                return valor
    return None
