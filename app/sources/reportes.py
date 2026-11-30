"""Adaptador para el microservicio de Reportes de Generación (Equipo 4)."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

from .errors import DependenciaError, RangoInvalidoError
from .http import AsyncClienteHttp, ClienteHttp, formatear_rfc3339
from .models import REGEX_PLANTA_ID, Agregado, extraer_lista, extraer_total

logger = logging.getLogger("voltrix.equipo5.reportes")


def normalizar_fecha_rfc3339(fecha: datetime | str | None) -> str | None:
    """Normaliza una fecha a RFC 3339 con zona horaria explícita.

    Si recibe un datetime naive, le asigna zona horaria UTC para cumplir
    estrictamente con el contrato del Equipo 4.
    """
    if fecha is None:
        return None
    if isinstance(fecha, str):
        # Si es string, verificar si es naive para anexar Z
        val = fecha.strip()
        if not val:
            return None
        # Si no tiene 'Z' ni offset +/- al final, agregamos 'Z'
        if not (val.endswith("Z") or ("+" in val[10:]) or ("-" in val[10:])):
            val = f"{val}Z"
        return val
    if isinstance(fecha, datetime):
        if fecha.tzinfo is None or fecha.tzinfo.utcoffset(fecha) is None:
            fecha = fecha.replace(tzinfo=timezone.utc)
        return formatear_rfc3339(fecha)
    return None


def validar_rango_reportes(desde: datetime | str | None, hasta: datetime | str | None) -> tuple[str | None, str | None]:
    """Valida y normaliza desde y hasta verificando que desde < hasta si ambos existen."""
    d_str = normalizar_fecha_rfc3339(desde)
    h_str = normalizar_fecha_rfc3339(hasta)

    if isinstance(desde, datetime) and isinstance(hasta, datetime):
        d_cmp = desde if desde.tzinfo else desde.replace(tzinfo=timezone.utc)
        h_cmp = hasta if hasta.tzinfo else hasta.replace(tzinfo=timezone.utc)
        if d_cmp >= h_cmp:
            raise RangoInvalidoError(
                f"El parámetro 'desde' ({d_cmp.isoformat()}) debe ser estrictamente menor que 'hasta' ({h_cmp.isoformat()})."
            )
    return d_str, h_str


class ReportesClient:
    """Cliente síncrono para Reportes de Generación (Equipo 4)."""

    def __init__(self, http: ClienteHttp) -> None:
        self.http = http

    def historial(
        self,
        planta_id: str,
        desde: datetime | str | None = None,
        hasta: datetime | str | None = None,
        granularidad: str = "dia",
        activo_id: str | None = None,
        limit: int = 200,
        offset: int = 0,
        request_id: str | None = None,
    ) -> list[Agregado]:
        """Consulta el histórico de generación con paginación completa y deduplicación.

        Por defecto activo_id=None para obtener agregados consolidados a nivel de planta.
        """
        if planta_id and not REGEX_PLANTA_ID.match(planta_id):
            logger.warning("planta_id=%s no cumple con regex de planta ^PL-(0[0-7][1-9]|0[1-8]0)$", planta_id)

        desde_str, hasta_str = validar_rango_reportes(desde, hasta)

        agregados: list[Agregado] = []
        cur_offset = max(0, offset)
        cur_limit = min(max(1, limit), 200)

        while True:
            params: dict[str, Any] = {
                "plantaId": planta_id,
                "granularidad": granularidad,
                "limit": cur_limit,
                "offset": cur_offset,
            }
            if activo_id is not None:
                params["activoId"] = activo_id
            if desde_str is not None:
                params["desde"] = desde_str
            if hasta_str is not None:
                params["hasta"] = hasta_str

            payload = self.http.get_json(
                "/reportes/generacion",
                params=params,
                request_id=request_id,
            )

            items = extraer_lista(payload, ("datos", "agregados", "data", "items"))
            agregados.extend(_filtrar_agregados(items))
            total = extraer_total(payload)
            cur_offset += len(items)

            if not isinstance(payload, dict) or not items:
                break
            if total is not None:
                if cur_offset >= total:
                    break
            elif len(items) < cur_limit:
                break

        return _deduplicar_agregados(agregados)


class AsyncReportesClient:
    """Cliente asíncrono para Reportes de Generación (Equipo 4)."""

    def __init__(self, http: AsyncClienteHttp) -> None:
        self.http = http

    async def historial(
        self,
        planta_id: str,
        desde: datetime | str | None = None,
        hasta: datetime | str | None = None,
        granularidad: str = "dia",
        activo_id: str | None = None,
        limit: int = 200,
        offset: int = 0,
        request_id: str | None = None,
    ) -> list[Agregado]:
        """Consulta el histórico de generación asíncronamente."""
        if planta_id and not REGEX_PLANTA_ID.match(planta_id):
            logger.warning("planta_id=%s no cumple con regex de planta ^PL-(0[0-7][1-9]|0[1-8]0)$", planta_id)

        desde_str, hasta_str = validar_rango_reportes(desde, hasta)

        agregados: list[Agregado] = []
        cur_offset = max(0, offset)
        cur_limit = min(max(1, limit), 200)

        while True:
            params: dict[str, Any] = {
                "plantaId": planta_id,
                "granularidad": granularidad,
                "limit": cur_limit,
                "offset": cur_offset,
            }
            if activo_id is not None:
                params["activoId"] = activo_id
            if desde_str is not None:
                params["desde"] = desde_str
            if hasta_str is not None:
                params["hasta"] = hasta_str

            payload = await self.http.get_json(
                "/reportes/generacion",
                params=params,
                request_id=request_id,
            )

            items = extraer_lista(payload, ("datos", "agregados", "data", "items"))
            agregados.extend(_filtrar_agregados(items))
            total = extraer_total(payload)
            cur_offset += len(items)

            if not isinstance(payload, dict) or not items:
                break
            if total is not None:
                if cur_offset >= total:
                    break
            elif len(items) < cur_limit:
                break

        return _deduplicar_agregados(agregados)


def _filtrar_agregados(items: list) -> list[Agregado]:
    resultado = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            resultado.append(Agregado.model_validate(item))
        except Exception as exc:
            logger.warning("Error validando modelo Agregado: %s", exc)
            continue
    return resultado


def _deduplicar_agregados(agregados: list[Agregado]) -> list[Agregado]:
    vistos: dict[tuple[str, str | None, str, str], Agregado] = {}
    for ag in agregados:
        inicio_str = ag.periodo_inicio.isoformat()
        clave = (ag.planta_id, ag.activo_id, inicio_str, ag.granularidad)
        vistos[clave] = ag
    return list(vistos.values())
