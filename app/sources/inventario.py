"""Adaptador para el microservicio de Inventario de Activos (Equipo 1)."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import quote

from .errors import DependenciaError, PlantaNoEncontradaError
from .http import AsyncClienteHttp, ClienteHttp
from .models import (
    REGEX_ACTIVO_ID,
    REGEX_PLANTA_ID,
    Activo,
    Planta,
    extraer_lista,
    extraer_total,
)

logger = logging.getLogger("voltrix.equipo5.inventario")


def validar_id_planta(planta_id: str) -> bool:
    """Valida formato de ID de planta (PL-001 a PL-080, regex ^PL-(0[0-7][1-9]|0[1-8]0)$)."""
    return bool(REGEX_PLANTA_ID.match(planta_id))


def validar_id_activo(activo_id: str) -> bool:
    """Valida formato de ID de activo (<plantaId>-<tipo>-<nn> con PS, TB, BB)."""
    return bool(REGEX_ACTIVO_ID.match(activo_id))


class InventarioClient:
    """Cliente síncrono para el microservicio de Inventario de Activos."""

    def __init__(self, http: ClienteHttp) -> None:
        self.http = http

    def listar_plantas(
        self,
        tipo: str | None = None,
        cliente_id: str | None = None,
        limit: int = 200,
        offset: int = 0,
        request_id: str | None = None,
    ) -> list[Planta]:
        """Obtiene el catálogo de plantas mediante paginación con limit=200 por defecto.

        Soporta filtros opcionales 'tipo' ('solar'|'eolica'|'hibrida') y 'clienteId'.
        """
        plantas: list[Planta] = []
        cur_offset = max(0, offset)
        cur_limit = min(max(1, limit), 200)

        while True:
            params: dict[str, Any] = {"limit": cur_limit, "offset": cur_offset}
            if tipo is not None:
                params["tipo"] = tipo
            if cliente_id is not None:
                params["clienteId"] = cliente_id

            payload = self.http.get_json(
                "/plantas",
                params=params,
                request_id=request_id,
            )
            items = extraer_lista(payload, ("datos", "plantas", "data", "items"))
            plantas.extend(_filtrar_plantas(items))
            total = extraer_total(payload)
            cur_offset += len(items)

            if not isinstance(payload, dict) or not items:
                break
            if total is not None:
                if cur_offset >= total:
                    break
            elif len(items) < cur_limit:
                break

        return _deduplicar_plantas(plantas)

    def obtener_planta(self, planta_id: str, request_id: str | None = None) -> Planta | None:
        """Obtiene una planta por su ID. Retorna None si no existe (404) o si el ID es inválido."""
        if not validar_id_planta(planta_id):
            logger.warning("planta_id=%s no cumple con regex ^PL-(0[0-7][1-9]|0[1-8]0)$", planta_id)
            return None

        try:
            payload = self.http.get_json(
                f"/plantas/{quote(planta_id, safe='')}", request_id=request_id
            )
        except DependenciaError as exc:
            if exc.status_code_upstream == 404:
                return None
            raise

        # El contrato GET /plantas/{plantaId} responde el objeto directo; admitimos envelope si viene
        if isinstance(payload, dict) and "datos" in payload and isinstance(payload["datos"], dict):
            payload = payload["datos"]
        elif isinstance(payload, dict) and "planta" in payload and isinstance(payload["planta"], dict):
            payload = payload["planta"]

        try:
            return Planta.model_validate(payload)
        except Exception as exc:
            logger.warning("Error validando modelo Planta para %s: %s", planta_id, exc)
            return None

    def listar_activos(
        self,
        planta_id: str,
        tipo: str | None = None,
        estado: str | None = None,
        solo_operativos: bool = False,
        limit: int = 200,
        offset: int = 0,
        request_id: str | None = None,
    ) -> list[Activo]:
        """Obtiene los activos de una planta con limit=200 por defecto.

        Si solo_operativos=True, envía estado='operativo' directamente en los query params.
        """
        activos: list[Activo] = []
        cur_offset = max(0, offset)
        cur_limit = min(max(1, limit), 200)

        estado_param = estado
        if solo_operativos and estado_param is None:
            estado_param = "operativo"

        while True:
            params: dict[str, Any] = {
                "plantaId": planta_id,
                "limit": cur_limit,
                "offset": cur_offset,
            }
            if tipo is not None:
                params["tipo"] = tipo
            if estado_param is not None:
                params["estado"] = estado_param

            payload = self.http.get_json(
                "/activos",
                params=params,
                request_id=request_id,
            )
            items = extraer_lista(payload, ("datos", "activos", "data", "items"))
            activos.extend(_filtrar_activos(items))
            total = extraer_total(payload)
            cur_offset += len(items)

            if not isinstance(payload, dict) or not items:
                break
            if total is not None:
                if cur_offset >= total:
                    break
            elif len(items) < cur_limit:
                break

        if solo_operativos:
            activos = [a for a in activos if a.es_operativo]
        return activos

    def obtener_resumen_planta(
        self,
        planta_id: str,
        request_id: str | None = None,
    ) -> dict:
        """Valida existencia de planta, obtiene activos y consolida capacidad nominal."""
        planta = self.obtener_planta(planta_id, request_id=request_id)
        if planta is None:
            raise PlantaNoEncontradaError([planta_id])

        activos = self.listar_activos(planta_id, solo_operativos=False, request_id=request_id)
        activos_operativos = [a for a in activos if a.es_operativo]

        # Si planta tiene resumen.porEstado, podemos cotejar conteos
        conteo_operativos = (
            planta.resumen.por_estado.operativo
            if planta.resumen and planta.resumen.por_estado
            else len(activos_operativos)
        )
        total_activos = (
            planta.resumen.total_activos
            if planta.resumen and planta.resumen.total_activos > 0
            else len(activos)
        )

        capacidad_activos = sum(
            a.capacidad_nominal_kw
            for a in activos_operativos
            if a.capacidad_nominal_kw and a.capacidad_nominal_kw > 0
        )
        capacidad_nominal = (
            planta.capacidad_instalada_kw
            if planta.capacidad_instalada_kw and planta.capacidad_instalada_kw > 0
            else capacidad_activos
        )

        return {
            "planta": planta,
            "total_activos": total_activos,
            "activos_operativos": conteo_operativos,
            "capacidad_nominal_kw": round(capacidad_nominal, 2),
            "activos": activos,
        }


class AsyncInventarioClient:
    """Cliente asíncrono para el microservicio de Inventario de Activos."""

    def __init__(self, http: AsyncClienteHttp) -> None:
        self.http = http

    async def listar_plantas(
        self,
        tipo: str | None = None,
        cliente_id: str | None = None,
        limit: int = 200,
        offset: int = 0,
        request_id: str | None = None,
    ) -> list[Planta]:
        plantas: list[Planta] = []
        cur_offset = max(0, offset)
        cur_limit = min(max(1, limit), 200)

        while True:
            params: dict[str, Any] = {"limit": cur_limit, "offset": cur_offset}
            if tipo is not None:
                params["tipo"] = tipo
            if cliente_id is not None:
                params["clienteId"] = cliente_id

            payload = await self.http.get_json(
                "/plantas",
                params=params,
                request_id=request_id,
            )
            items = extraer_lista(payload, ("datos", "plantas", "data", "items"))
            plantas.extend(_filtrar_plantas(items))
            total = extraer_total(payload)
            cur_offset += len(items)

            if not isinstance(payload, dict) or not items:
                break
            if total is not None:
                if cur_offset >= total:
                    break
            elif len(items) < cur_limit:
                break

        return _deduplicar_plantas(plantas)

    async def obtener_planta(self, planta_id: str, request_id: str | None = None) -> Planta | None:
        if not validar_id_planta(planta_id):
            return None

        try:
            payload = await self.http.get_json(
                f"/plantas/{quote(planta_id, safe='')}", request_id=request_id
            )
        except DependenciaError as exc:
            if exc.status_code_upstream == 404:
                return None
            raise

        if isinstance(payload, dict) and "datos" in payload and isinstance(payload["datos"], dict):
            payload = payload["datos"]
        elif isinstance(payload, dict) and "planta" in payload and isinstance(payload["planta"], dict):
            payload = payload["planta"]

        try:
            return Planta.model_validate(payload)
        except Exception:
            return None

    async def listar_activos(
        self,
        planta_id: str,
        tipo: str | None = None,
        estado: str | None = None,
        solo_operativos: bool = False,
        limit: int = 200,
        offset: int = 0,
        request_id: str | None = None,
    ) -> list[Activo]:
        activos: list[Activo] = []
        cur_offset = max(0, offset)
        cur_limit = min(max(1, limit), 200)

        estado_param = estado
        if solo_operativos and estado_param is None:
            estado_param = "operativo"

        while True:
            params: dict[str, Any] = {
                "plantaId": planta_id,
                "limit": cur_limit,
                "offset": cur_offset,
            }
            if tipo is not None:
                params["tipo"] = tipo
            if estado_param is not None:
                params["estado"] = estado_param

            payload = await self.http.get_json(
                "/activos",
                params=params,
                request_id=request_id,
            )
            items = extraer_lista(payload, ("datos", "activos", "data", "items"))
            activos.extend(_filtrar_activos(items))
            total = extraer_total(payload)
            cur_offset += len(items)

            if not isinstance(payload, dict) or not items:
                break
            if total is not None:
                if cur_offset >= total:
                    break
            elif len(items) < cur_limit:
                break

        if solo_operativos:
            activos = [a for a in activos if a.es_operativo]
        return activos

    async def obtener_resumen_planta(
        self,
        planta_id: str,
        request_id: str | None = None,
    ) -> dict:
        planta = await self.obtener_planta(planta_id, request_id=request_id)
        if planta is None:
            raise PlantaNoEncontradaError([planta_id])

        activos = await self.listar_activos(planta_id, solo_operativos=False, request_id=request_id)
        activos_operativos = [a for a in activos if a.es_operativo]

        conteo_operativos = (
            planta.resumen.por_estado.operativo
            if planta.resumen and planta.resumen.por_estado
            else len(activos_operativos)
        )
        total_activos = (
            planta.resumen.total_activos
            if planta.resumen and planta.resumen.total_activos > 0
            else len(activos)
        )

        capacidad_activos = sum(
            a.capacidad_nominal_kw
            for a in activos_operativos
            if a.capacidad_nominal_kw and a.capacidad_nominal_kw > 0
        )
        capacidad_nominal = (
            planta.capacidad_instalada_kw
            if planta.capacidad_instalada_kw and planta.capacidad_instalada_kw > 0
            else capacidad_activos
        )

        return {
            "planta": planta,
            "total_activos": total_activos,
            "activos_operativos": conteo_operativos,
            "capacidad_nominal_kw": round(capacidad_nominal, 2),
            "activos": activos,
        }


def _filtrar_plantas(items: list) -> list[Planta]:
    resultado = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            resultado.append(Planta.model_validate(item))
        except Exception:
            continue
    return resultado


def _filtrar_activos(items: list) -> list[Activo]:
    resultado = []
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            resultado.append(Activo.model_validate(item))
        except Exception:
            continue
    return resultado


def _deduplicar_plantas(plantas: list[Planta]) -> list[Planta]:
    vistos: dict[str, Planta] = {}
    for planta in plantas:
        vistos[planta.id] = planta
    return list(vistos.values())
