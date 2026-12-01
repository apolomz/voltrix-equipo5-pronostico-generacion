"""Pruebas unitarias para el cliente de Inventario de Activos (Equipo 1).

Alineado con los contratos JSON exactos de Equipo 1 y reglas transversales de Equipo 5.
"""

from __future__ import annotations

import httpx
import pytest

from app.config import Config
from app.sources.errors import DependenciaError, PlantaNoEncontradaError
from app.sources.http import AsyncClienteHttp, ClienteHttp
from app.sources.inventario import (
    AsyncInventarioClient,
    InventarioClient,
    validar_id_activo,
    validar_id_planta,
)


def test_config_lee_inventario_base_url(monkeypatch):
    monkeypatch.setenv("INVENTARIO_BASE_URL", "http://inventario-voltrix.duckdns.org:7060")
    config = Config.desde_entorno()
    assert config.inventario_url == "http://inventario-voltrix.duckdns.org:7060"
    assert config.equipo_consumidor == "equipo-5"


def test_validar_id_planta_regex():
    # Válidos: PL-001 a PL-080
    assert validar_id_planta("PL-001") is True
    assert validar_id_planta("PL-009") is True
    assert validar_id_planta("PL-010") is True
    assert validar_id_planta("PL-079") is True
    assert validar_id_planta("PL-080") is True

    # Inválidos
    assert validar_id_planta("PL-000") is False
    assert validar_id_planta("PL-081") is False
    assert validar_id_planta("PL-100") is False
    assert validar_id_planta("PL-999") is False
    assert validar_id_planta("pl-001") is False
    assert validar_id_planta("PL001") is False


def test_validar_id_activo_regex():
    # Válidos: <plantaId>-<tipo>-<nn> con PS, TB, BB
    assert validar_id_activo("PL-001-PS-07") is True
    assert validar_id_activo("PL-080-TB-12") is True
    assert validar_id_activo("PL-015-BB-03") is True

    # Inválidos
    assert validar_id_activo("PL-001-XX-01") is False
    assert validar_id_activo("PL-000-PS-01") is False
    assert validar_id_activo("PL-081-TB-01") is False
    assert validar_id_activo("PL-001-PS-7") is False


def test_obtener_planta_contrato_exacto_equipo1():
    peticiones = []

    def handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        assert request.url.path == "/plantas/PL-003"
        assert request.headers.get("X-Equipo-Consumidor") == "equipo-5"
        assert request.headers.get("X-Request-Id") == "req-trace-123"
        return httpx.Response(
            200,
            json={
                "id": "PL-003",
                "nombre": "Microplanta Híbrida Dagua",
                "tipo": "hibrida",
                "clienteId": "CLI-IND-04",
                "municipio": "Dagua",
                "capacidadInstaladaKw": 180.0,
                "creadoEn": "2026-11-19T13:00:00Z",
                "resumen": {
                    "totalActivos": 16,
                    "porTipo": {
                        "panel_solar": 10,
                        "turbina": 4,
                        "banco_baterias": 2,
                    },
                    "porEstado": {
                        "operativo": 14,
                        "en_mantenimiento": 2,
                        "fuera_de_servicio": 0,
                    },
                },
            },
            headers={"X-Request-Id": "upstream-inv-003"},
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", client=cliente))
    planta = inv.obtener_planta("PL-003", request_id="req-trace-123")

    assert planta is not None
    assert planta.id == "PL-003"
    assert planta.nombre == "Microplanta Híbrida Dagua"
    assert planta.tipo == "hibrida"
    assert planta.cliente_id == "CLI-IND-04"
    assert planta.municipio == "Dagua"
    assert planta.capacidad_instalada_kw == 180.0
    assert planta.capacidad_nominal_kw == 180.0
    # No tiene campo 'estado', pero resumen.porEstado.operativo == 14 > 0 -> es_operativa == True
    assert planta.es_operativa is True
    assert planta.resumen is not None
    assert planta.resumen.total_activos == 16
    assert planta.resumen.por_estado.operativo == 14
    assert len(peticiones) == 1


def test_planta_es_operativa_sin_resumen_asume_true():
    # Cuando proviene de GET /plantas (sin resumen embebido), no debe descartarse
    from app.sources.models import Planta

    planta = Planta.model_validate({
        "id": "PL-001",
        "nombre": "Planta Solar Palmira",
        "tipo": "solar",
        "clienteId": "CLI-IND-01",
        "municipio": "Palmira",
        "capacidadInstaladaKw": 50.0,
        "creadoEn": "2026-11-19T13:00:00Z",
    })
    assert planta.es_operativa is True


def test_planta_no_operativa_cuando_cero_activos_operativos():
    from app.sources.models import Planta

    planta = Planta.model_validate({
        "id": "PL-005",
        "nombre": "Planta Parada",
        "tipo": "eolica",
        "resumen": {
            "totalActivos": 5,
            "porEstado": {
                "operativo": 0,
                "en_mantenimiento": 3,
                "fuera_de_servicio": 2,
            },
        },
    })
    assert planta.es_operativa is False


def test_listar_plantas_usa_limit_200_por_defecto_y_filtros():
    peticiones = []

    def handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        assert request.url.params.get("limit") == "200"
        assert request.url.params.get("tipo") == "solar"
        assert request.url.params.get("clienteId") == "CLI-01"
        return httpx.Response(
            200,
            json={
                "datos": [
                    {
                        "id": "PL-001",
                        "nombre": "Planta Solar 1",
                        "tipo": "solar",
                        "clienteId": "CLI-01",
                        "municipio": "Cali",
                        "capacidadInstaladaKw": 120.0,
                        "creadoEn": "2026-11-19T13:00:00Z",
                    }
                ],
                "total": 1,
                "limit": 200,
                "offset": 0,
            },
            headers={"X-Request-Id": "inv-list-01"},
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", client=cliente))
    plantas = inv.listar_plantas(tipo="solar", cliente_id="CLI-01")

    assert len(plantas) == 1
    assert plantas[0].id == "PL-001"
    assert plantas[0].capacidad_instalada_kw == 120.0
    assert peticiones[0].headers.get("X-Equipo-Consumidor") == "equipo-5"


def test_listar_activos_solo_operativos_envia_query_param_estado():
    peticiones = []

    def handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        assert request.url.params.get("plantaId") == "PL-001"
        assert request.url.params.get("estado") == "operativo"
        assert request.url.params.get("limit") == "200"
        return httpx.Response(
            200,
            json={
                "datos": [
                    {
                        "id": "PL-001-PS-07",
                        "plantaId": "PL-001",
                        "tipo": "panel_solar",
                        "estado": "operativo",
                        "capacidadNominalKw": 0.55,
                        "fechaInstalacion": "2025-03-14",
                        "actualizadoEn": "2026-11-19T13:00:00Z",
                    }
                ],
                "total": 1,
                "limit": 200,
                "offset": 0,
            },
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", client=cliente))
    activos = inv.listar_activos("PL-001", solo_operativos=True)

    assert len(activos) == 1
    assert activos[0].id == "PL-001-PS-07"
    assert activos[0].capacidad_nominal_kw == 0.55
    assert activos[0].es_operativo is True


def test_obtener_planta_404_retorna_none():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"codigo": "PLANTA_NO_ENCONTRADA", "mensaje": "No existe"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", client=cliente))
    planta = inv.obtener_planta("PL-070")
    assert planta is None


def test_obtener_planta_400_lanza_dependencia_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"mensaje": "Parámetro inválido"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", retries=0, client=cliente))

    with pytest.raises(DependenciaError) as exc:
        inv.obtener_planta("PL-010")
    assert exc.value.status_code == 502
    assert exc.value.status_code_upstream == 400


def test_obtener_planta_429_con_retry_after(monkeypatch):
    import time
    tiempos_sleep = []
    monkeypatch.setattr(time, "sleep", lambda s: tiempos_sleep.append(s))
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(429, headers={"Retry-After": "2.0", "X-Request-Id": "rl-1"})
        return httpx.Response(
            200,
            json={"id": "PL-002", "nombre": "P2", "tipo": "solar", "capacidadInstaladaKw": 100},
            headers={"X-Request-Id": "ok-2"},
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", retries=2, client=cliente))
    planta = inv.obtener_planta("PL-002")

    assert planta is not None
    assert planta.id == "PL-002"
    assert llamadas == 2
    assert tiempos_sleep == [2.0]


def test_obtener_planta_503_lanza_dependencia_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"mensaje": "BD no responde"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", retries=0, client=cliente))

    with pytest.raises(DependenciaError) as exc:
        inv.obtener_planta("PL-001")
    assert exc.value.status_code == 502
    assert exc.value.status_code_upstream == 503


def test_obtener_resumen_planta_calcula_con_datos_literales():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/plantas/PL-003":
            return httpx.Response(
                200,
                json={
                    "id": "PL-003",
                    "nombre": "Microplanta Híbrida Dagua",
                    "tipo": "hibrida",
                    "capacidadInstaladaKw": 180.0,
                    "resumen": {
                        "totalActivos": 2,
                        "porEstado": {"operativo": 2, "en_mantenimiento": 0, "fuera_de_servicio": 0},
                    },
                },
            )
        if request.url.path == "/activos":
            return httpx.Response(
                200,
                json={
                    "datos": [
                        {
                            "id": "PL-003-PS-01",
                            "plantaId": "PL-003",
                            "tipo": "panel_solar",
                            "estado": "operativo",
                            "capacidadNominalKw": 100.0,
                        },
                        {
                            "id": "PL-003-TB-01",
                            "plantaId": "PL-003",
                            "tipo": "turbina",
                            "estado": "operativo",
                            "capacidadNominalKw": 80.0,
                        },
                    ],
                    "total": 2,
                    "limit": 200,
                    "offset": 0,
                },
            )
        return httpx.Response(404)

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", client=cliente))
    resumen = inv.obtener_resumen_planta("PL-003")

    assert resumen["planta"].id == "PL-003"
    assert resumen["total_activos"] == 2
    assert resumen["activos_operativos"] == 2
    assert resumen["capacidad_nominal_kw"] == 180.0


def test_obtener_resumen_planta_inexistente_lanza_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"mensaje": "no encontrada"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    inv = InventarioClient(ClienteHttp("http://mock-inv", "equipo-1", "Inventario", client=cliente))

    with pytest.raises(PlantaNoEncontradaError):
        inv.obtener_resumen_planta("PL-009")


@pytest.mark.anyio
async def test_async_inventario_client():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Equipo-Consumidor") == "equipo-5"
        if request.url.path == "/plantas/PL-003":
            return httpx.Response(
                200,
                json={
                    "id": "PL-003",
                    "nombre": "Microplanta Híbrida Dagua",
                    "tipo": "hibrida",
                    "capacidadInstaladaKw": 180.0,
                    "resumen": {"totalActivos": 1, "porEstado": {"operativo": 1}},
                },
                headers={"X-Request-Id": "async-inv-003"},
            )
        if request.url.path == "/activos":
            return httpx.Response(
                200,
                json={
                    "datos": [
                        {
                            "id": "PL-003-PS-07",
                            "plantaId": "PL-003",
                            "tipo": "panel_solar",
                            "estado": "operativo",
                            "capacidadNominalKw": 0.55,
                        }
                    ],
                    "total": 1,
                    "limit": 200,
                    "offset": 0,
                },
            )
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
        async_inv = AsyncInventarioClient(
            AsyncClienteHttp("http://mock-inv", "equipo-1", "Inventario", client=aclient)
        )
        resumen = await async_inv.obtener_resumen_planta("PL-003")
        assert resumen["planta"].id == "PL-003"
        assert resumen["activos_operativos"] == 1
        assert resumen["capacidad_nominal_kw"] == 180.0
