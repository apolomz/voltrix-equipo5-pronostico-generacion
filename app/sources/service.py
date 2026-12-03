"""DataInputService — orquesta la cascada Inventario → Reportes → Telemetría → Demo.

Reglas de cascada (cuando DEMO_MODE=false):
 1. Inventario (Equipo 1): valida que la planta exista. 404 → PlantaNoEncontradaError
    (nunca activa DEMO_FALLBACK, se propaga directamente).
 2. Reportes (Equipo 4): histórico diario sin activoId.
 3. Si Reportes devuelve [] o lanza DependenciaError → prueba con Telemetría (Equipo 2).
 4. Si ambos fallan o están vacíos:
    - DEMO_FALLBACK=true  → genera datos sintéticos calibrados con capacidadInstaladaKw.
    - DEMO_FALLBACK=false → lanza DatosNoDisponiblesError (502).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from app.config import Config
from app.demo_data import obtener_historico_demo

from .errors import (
    ConfiguracionIncompletaError,
    DatosNoDisponiblesError,
    DependenciaError,
    PlantaNoEncontradaError,
    RangoInvalidoError,
)
from .http import ClienteHttp
from .inventario import InventarioClient
from .models import (
    Agregado,
    Lectura,
    Planta,
    PuntoSerie,
    ResultadoSeries,
    SeriePlanta,
)
from .reportes import ReportesClient
from .telemetria import TelemetriaClient

logger = logging.getLogger("voltrix.equipo5.service")

# Factor de conversión: algunos activos reportan potencia en W → dividir por 1000 para kW
_W_TO_KW = 1_000.0


def _unidad_es_watt(unidad: str | None) -> bool:
    """Devuelve True cuando la unidad indica Watt (no kW)."""
    if not unidad:
        return False
    u = unidad.strip().lower()
    return u in {"w", "watt", "watts", "vatio", "vatios"}


def _normalizar_lectura_kw(lectura: Lectura) -> float:
    """Devuelve el valor de la lectura en kW, convirtiendo desde W si aplica."""
    valor = lectura.valor
    if _unidad_es_watt(lectura.unidad):
        valor = valor / _W_TO_KW
    return valor


def _serie_desde_agregados(planta_id: str, agregados: list[Agregado]) -> SeriePlanta:
    """Convierte una lista de Agregado en SeriePlanta usando periodo_inicio."""
    puntos = [
        PuntoSerie(periodo=a.periodo_inicio, generacion_kwh=max(0.0, a.energia_kwh))
        for a in sorted(agregados, key=lambda a: a.periodo_inicio)
    ]
    return SeriePlanta(planta_id=planta_id, puntos=puntos, origen="dependencias")


def _serie_desde_lecturas(
    planta_id: str, lecturas: list[Lectura], frecuencia: str
) -> SeriePlanta:
    """Agrega lecturas de telemetría por periodo y construye SeriePlanta.

    - Convierte W → kW cuando la unidad lo indica.
    - Agrupa por hora (frecuencia='hora') o por día (frecuencia='dia').
    """
    acum: dict[datetime, float] = {}
    for lec in lecturas:
        fh = lec.fecha_hora
        if frecuencia == "hora":
            clave = fh.replace(minute=0, second=0, microsecond=0)
        else:
            clave = fh.replace(hour=0, minute=0, second=0, microsecond=0)
        valor_kw = _normalizar_lectura_kw(lec)
        acum[clave] = acum.get(clave, 0.0) + valor_kw

    puntos = [
        PuntoSerie(periodo=k, generacion_kwh=max(0.0, v))
        for k, v in sorted(acum.items())
    ]
    advertencias = [
        f"Telemetría usada como fuente secundaria para {planta_id} "
        "porque Reportes no devolvió datos."
    ]
    return SeriePlanta(
        planta_id=planta_id,
        puntos=puntos,
        origen="dependencias",
        advertencias=advertencias,
    )


def _serie_demo(planta_id: str, frecuencia: str, capacidad_kw: float) -> SeriePlanta:
    """Genera una serie sintética calibrada con la capacidad nominal de la planta."""
    historico = obtener_historico_demo(planta_id, frecuencia)
    factor = max(1.0, capacidad_kw / 50.0) if capacidad_kw > 0 else 1.0
    puntos = [
        PuntoSerie(
            periodo=p["periodo"],
            generacion_kwh=round(p["generacion_kwh"] * factor, 4),
        )
        for p in historico
    ]
    aviso = (
        f"Histórico insuficiente (< 2 observaciones) en Reportes/Telemetría "
        f"para {planta_id}; se usó respaldo sintético calibrado."
    )
    return SeriePlanta(
        planta_id=planta_id,
        puntos=puntos,
        origen="demo",
        advertencias=[aviso],
    )


class DataInputService:
    """Servicio principal de ingesta de datos para el motor de pronóstico.

    Params
    ------
    config      : Configuración operativa del servicio.
    http_client : Cliente httpx.Client opcional para tests (mock transport).
                  Si se omite se crea uno interno con timeout configurado.
    """

    def __init__(
        self,
        config: Config,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._config = config
        self._owns_client = http_client is None
        self._http_client = http_client or httpx.Client(
            timeout=config.http_timeout,
        )
        self._inv: InventarioClient | None = None
        self._rep: ReportesClient | None = None
        self._tel: TelemetriaClient | None = None

        if not config.demo_mode:
            self._init_clientes()

    # ------------------------------------------------------------------
    # Clientes HTTP internos
    # ------------------------------------------------------------------
    def _init_clientes(self) -> None:
        cfg = self._config
        retries = cfg.http_retries

        if cfg.inventario_url:
            self._inv = InventarioClient(
                ClienteHttp(
                    cfg.inventario_url,
                    "equipo-1",
                    "Inventario de Activos",
                    retries=retries,
                    client=self._http_client,
                    equipo_consumidor=cfg.equipo_consumidor,
                )
            )

        if cfg.reportes_url:
            self._rep = ReportesClient(
                ClienteHttp(
                    cfg.reportes_url,
                    "equipo-4",
                    "Reportes de Generación",
                    retries=retries,
                    client=self._http_client,
                    equipo_consumidor=cfg.equipo_consumidor,
                )
            )

        if cfg.telemetria_url:
            self._tel = TelemetriaClient(
                ClienteHttp(
                    cfg.telemetria_url,
                    "equipo-2",
                    "Telemetría de Plantas",
                    retries=retries,
                    client=self._http_client,
                    equipo_consumidor=cfg.equipo_consumidor,
                ),
                max_paginas=cfg.max_paginas,
            )

    # ------------------------------------------------------------------
    # API pública
    # ------------------------------------------------------------------
    def obtener_series(
        self,
        planta_ids: list[str],
        frecuencia: str,
        desde: datetime | None = None,
        hasta: datetime | None = None,
        request_id: str | None = None,
    ) -> ResultadoSeries:
        """Devuelve series históricas normalizadas listas para el motor de pronóstico."""
        cfg = self._config

        # ── Modo demo puro ──────────────────────────────────────────────────────
        if cfg.demo_mode:
            logger.info("DEMO_MODE=true: generando series sintéticas para %d plantas.", len(planta_ids))
            series = [
                SeriePlanta(
                    planta_id=pid,
                    puntos=[
                        PuntoSerie(periodo=p["periodo"], generacion_kwh=p["generacion_kwh"])
                        for p in obtener_historico_demo(pid, frecuencia)
                    ],
                    origen="demo",
                )
                for pid in planta_ids
            ]
            return ResultadoSeries(series=series, origen_datos="demo")

        # ── Modo real ───────────────────────────────────────────────────────────
        if not cfg.inventario_url or not (cfg.reportes_url or cfg.telemetria_url):
            raise ConfiguracionIncompletaError(
                "Para DEMO_MODE=false se requieren INVENTARIO_BASE_URL y al menos "
                "REPORTES_BASE_URL o TELEMETRIA_BASE_URL."
            )

        series: list[SeriePlanta] = []
        advertencias_globales: list[str] = []
        alguna_real = False

        for planta_id in planta_ids:
            serie, es_real, avs = self._obtener_serie_planta(
                planta_id, frecuencia, desde, hasta, request_id
            )
            series.append(serie)
            advertencias_globales.extend(avs)
            if es_real:
                alguna_real = True

        origen_datos = "dependencias" if alguna_real else "demo"
        return ResultadoSeries(
            series=series,
            origen_datos=origen_datos,
            advertencias=advertencias_globales,
        )

    def cerrar(self) -> None:
        """Cierra el cliente HTTP interno si fue creado por este servicio."""
        if self._owns_client:
            self._http_client.close()

    # ------------------------------------------------------------------
    # Lógica de cascada por planta
    # ------------------------------------------------------------------
    def _obtener_planta(self, planta_id: str, request_id: str | None) -> Planta:
        """Consulta Inventario: primero individual, luego catálogo como respaldo."""
        if self._inv is None:
            raise ConfiguracionIncompletaError("Inventario no configurado.")

        planta: Planta | None = None
        try:
            planta = self._inv.obtener_planta(planta_id, request_id=request_id)
        except DependenciaError:
            raise

        if planta is None:
            # Intento de respaldo contra catálogo GET /plantas (ej. en mocks de prueba)
            try:
                catalogo = self._inv.listar_plantas(request_id=request_id)
                planta = next((p for p in catalogo if p.id == planta_id), None)
            except DependenciaError:
                pass

        if planta is None:
            raise PlantaNoEncontradaError([planta_id])

        if self._config.validar_activos:
            try:
                self._inv.listar_activos(planta_id=planta_id, request_id=request_id)
            except Exception as e:
                logger.debug("Validación de activos para %s falló: %s", planta_id, e)

        return planta

    def _obtener_serie_planta(
        self,
        planta_id: str,
        frecuencia: str,
        desde: datetime | None,
        hasta: datetime | None,
        request_id: str | None,
    ) -> tuple[SeriePlanta, bool, list[str]]:
        """Cascada para una planta. Devuelve (serie, es_real, advertencias)."""
        cfg = self._config

        # Paso 1: Inventario — validar existencia de la planta (404 propaga inmediatamente)
        planta = self._obtener_planta(planta_id, request_id)
        capacidad_kw = planta.capacidad_instalada_kw or 0.0

        # Paso 2: Reportes — fuente primaria (requiere al menos 2 observaciones)
        granularidad = "hora" if frecuencia == "hora" else "dia"
        if self._rep is not None:
            try:
                agregados = self._rep.historial(
                    planta_id,
                    desde=desde,
                    hasta=hasta,
                    granularidad=granularidad,
                    activo_id=None,
                    request_id=request_id,
                )
                if agregados and len(agregados) >= 2:
                    serie = _serie_desde_agregados(planta_id, agregados)
                    return serie, True, []
                else:
                    logger.info(
                        "Reportes devolvió observaciones insuficientes (%d) para planta_id=%s. Intentando Telemetría.",
                        len(agregados) if agregados else 0,
                        planta_id,
                    )
            except DependenciaError as exc:
                logger.warning(
                    "Reportes falló para planta_id=%s (%s). Intentando Telemetría.",
                    planta_id,
                    exc,
                )

        # Paso 3: Telemetría — fuente secundaria (requiere al menos 2 observaciones agregadas)
        if self._tel is not None:
            try:
                lecturas = self._tel.lecturas(
                    planta_id,
                    desde=desde,
                    hasta=hasta,
                    metrica="potencia",
                    request_id=request_id,
                )
                if lecturas:
                    serie = _serie_desde_lecturas(planta_id, lecturas, frecuencia)
                    if len(serie.puntos) >= 2:
                        return serie, True, serie.advertencias
                    logger.info(
                        "Telemetría devolvió periodos agregados insuficientes (%d) para planta_id=%s.",
                        len(serie.puntos),
                        planta_id,
                    )
                else:
                    logger.info(
                        "Telemetría devolvió lista vacía para planta_id=%s.", planta_id
                    )
            except DependenciaError as exc:
                logger.warning(
                    "Telemetría falló para planta_id=%s (%s).", planta_id, exc
                )

        # Paso 4: Resiliencia — DEMO_FALLBACK o error 502
        if cfg.demo_fallback:
            aviso = (
                f"Histórico insuficiente (< 2 observaciones) en Reportes/Telemetría "
                f"para {planta_id}; se usó respaldo sintético calibrado."
            )
            logger.warning(aviso)
            serie = _serie_demo(planta_id, frecuencia, capacidad_kw)
            serie.advertencias = [aviso]
            return serie, False, [aviso]

        raise DatosNoDisponiblesError(
            f"Histórico insuficiente (< 2 observaciones) para la planta {planta_id}. "
            "Reportes y Telemetría no devolvieron suficientes observaciones para el modelo de pronóstico.",
            [{"campo": "planta_id", "problema": f"Observaciones insuficientes (< 2) para {planta_id}"}],
        )
