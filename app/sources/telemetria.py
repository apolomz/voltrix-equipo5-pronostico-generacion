"""Adaptador para el microservicio de Telemetría de Plantas (Equipo 2)."""

from __future__ import annotations

from datetime import datetime
import logging
from typing import Any, Literal
from urllib.parse import quote

from .errors import DependenciaError, RangoInvalidoError
from .http import AsyncClienteHttp, ClienteHttp
from .models import REGEX_PLANTA_ID, Lectura, TipoActivoLectura, extraer_lista
from .reportes import normalizar_fecha_rfc3339, validar_rango_reportes

logger = logging.getLogger("voltrix.equipo5.telemetria")


class TelemetriaClient:
    """Cliente síncrono para Telemetría de Plantas (Equipo 2)."""

    def __init__(self, http: ClienteHttp, max_paginas: int = 50) -> None:
        self.http = http
        self.max_paginas = max(1, max_paginas)

    def lecturas(
        self,
        planta_id: str,
        desde: datetime | str | None = None,
        hasta: datetime | str | None = None,
        activo_id: str | None = None,
        tipo_activo: TipoActivoLectura | str | None = None,
        metrica: str | None = None,
        limit: int = 50,
        offset: int = 0,
        request_id: str | None = None,
    ) -> list[Lectura]:
        """Obtiene lecturas de telemetría paginando mediante el header X-Next-Offset.

        El endpoint GET /telemetria/{plantaId} responde un arreglo directo [...]
        y envía X-Next-Offset cuando existen páginas subsiguientes.
        """
        if planta_id and not REGEX_PLANTA_ID.match(planta_id):
            logger.warning("planta_id=%s no cumple con regex ^PL-(0[0-7][1-9]|0[1-8]0)$", planta_id)

        desde_str, hasta_str = validar_rango_reportes(desde, hasta)

        lecturas: list[Lectura] = []
        cur_offset = max(0, offset)
        cur_limit = max(1, limit)

        ruta = f"/telemetria/{quote(planta_id, safe='')}"

        for _ in range(self.max_paginas):
            params: dict[str, Any] = {
                "limit": cur_limit,
                "offset": cur_offset,
            }
            if desde_str is not None:
                params["desde"] = desde_str
            if hasta_str is not None:
                params["hasta"] = hasta_str
            if activo_id is not None:
                params["activoId"] = activo_id
            if tipo_activo is not None:
                params["tipoActivo"] = tipo_activo
            if metrica is not None:
                params["metrica"] = metrica

            payload, headers = self.http.get_json(
                ruta,
                params=params,
                request_id=request_id,
                con_headers=True,
            )

            items = extraer_lista(payload, ("datos", "lecturas", "data", "items"))
            if not items:
                break

            lecturas.extend(_filtrar_lecturas(items))

            siguiente = _buscar_header(headers, "X-Next-Offset")
            if siguiente is not None:
                try:
                    nuevo_offset = int(siguiente)
                    if nuevo_offset <= cur_offset:
                        break
                    cur_offset = nuevo_offset
                except ValueError:
                    break
            else:
                break

        return _deduplicar_lecturas(lecturas)


class AsyncTelemetriaClient:
    """Cliente asíncrono para Telemetría de Plantas (Equipo 2)."""

    def __init__(self, http: AsyncClienteHttp, max_paginas: int = 50) -> None:
        self.http = http
        self.max_paginas = max(1, max_paginas)

    async def lecturas(
        self,
        planta_id: str,
        desde: datetime | str | None = None,
        hasta: datetime | str | None = None,
        activo_id: str | None = None,
        tipo_activo: TipoActivoLectura | str | None = None,
        metrica: str | None = None,
        limit: int = 50,
        offset: int = 0,
        request_id: str | None = None,
    ) -> list[Lectura]:
        """Obtiene lecturas de telemetría de forma asíncrona."""
        if planta_id and not REGEX_PLANTA_ID.match(planta_id):
            logger.warning("planta_id=%s no cumple con regex ^PL-(0[0-7][1-9]|0[1-8]0)$", planta_id)

        desde_str, hasta_str = validar_rango_reportes(desde, hasta)

        lecturas: list[Lectura] = []
        cur_offset = max(0, offset)
        cur_limit = max(1, limit)

        ruta = f"/telemetria/{quote(planta_id, safe='')}"

        for _ in range(self.max_paginas):
            params: dict[str, Any] = {
                "limit": cur_limit,
                "offset": cur_offset,
            }
            if desde_str is not None:
                params["desde"] = desde_str
            if hasta_str is not None:
                params["hasta"] = hasta_str
            if activo_id is not None:
                params["activoId"] = activo_id
            if tipo_activo is not None:
                params["tipoActivo"] = tipo_activo
            if metrica is not None:
                params["metrica"] = metrica

            payload, headers = await self.http.get_json(
                ruta,
                params=params,
                request_id=request_id,
                con_headers=True,
            )

            items = extraer_lista(payload, ("datos", "lecturas", "data", "items"))
            if not items:
                break

            lecturas.extend(_filtrar_lecturas(items))

            siguiente = _buscar_header(headers, "X-Next-Offset")
            if siguiente is not None:
                try:
                    nuevo_offset = int(siguiente)
                    if nuevo_offset <= cur_offset:
                        break
                    cur_offset = nuevo_offset
                except ValueError:
                    break
            else:
                break

        return _deduplicar_lecturas(lecturas)


def _buscar_header(headers: Any, nombre: str) -> str | None:
    if not headers:
        return None
    for clave, valor in headers.items():
        if clave.lower() == nombre.lower():
            return valor
    return None


def _filtrar_lecturas(items: list) -> list[Lectura]:
    resultado = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            resultado.append(Lectura.model_validate(item))
        except Exception as exc:
            logger.warning("Error validando modelo Lectura: %s", exc)
            continue
    return resultado


def _deduplicar_lecturas(lecturas: list[Lectura]) -> list[Lectura]:
    vistos: dict[tuple[str, str | None, str, str], Lectura] = {}
    for lec in lecturas:
        clave = (lec.planta_id, lec.activo_id, lec.fecha_hora.isoformat(), lec.metrica)
        vistos[clave] = lec
    return list(vistos.values())
