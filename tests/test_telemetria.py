"""Pruebas unitarias para el cliente de Telemetría de Plantas (Equipo 2).

Alineado con el contrato OpenAPI 1.2.0 de Telemetría de Plantas y reglas de Equipo 5.
"""

from __future__ import annotations

from datetime import datetime, timezone
import httpx
import pytest

from app.config import Config
from app.sources.errors import DependenciaError, RangoInvalidoError
from app.sources.http import AsyncClienteHttp, ClienteHttp
from app.sources.telemetria import AsyncTelemetriaClient, TelemetriaClient


def test_config_lee_telemetria_base_url(monkeypatch):
    monkeypatch.setenv("TELEMETRIA_BASE_URL", "http://18.188.183.183:8080")
    config = Config.desde_entorno()
    assert config.telemetria_url == "http://18.188.183.183:8080"


def test_telemetria_lecturas_contrato_exacto_equipo2():
    peticiones = []

    def handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        assert request.url.path == "/telemetria/PL-001"
        assert request.url.params.get("limit") == "50"
        assert request.headers.get("X-Equipo-Consumidor") == "equipo-5"
        assert request.headers.get("X-Request-Id") == "req-tel-001"

        return httpx.Response(
            200,
            json=[
                {
                    "plantaId": "PL-001",
                    "activoId": "PL-001-PS-07",
                    "fechaHora": "2026-11-18T15:30:00Z",
                    "metrica": "potencia",
                    "valor": 0,
                    "unidad": "W",
                    "estadoReportado": "fuera_de_servicio",
                }
            ],
            headers={"X-Request-Id": "upstream-tel-001"},
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", client=cliente))
    lecturas = tel.lecturas("PL-001", request_id="req-tel-001")

    assert len(lecturas) == 1
    lec = lecturas[0]
    assert lec.planta_id == "PL-001"
    assert lec.activo_id == "PL-001-PS-07"
    assert lec.metrica == "potencia"
    assert lec.valor == 0.0
    assert lec.unidad == "W"
    assert lec.estado_reportado == "fuera_de_servicio"
    assert len(peticiones) == 1


def test_telemetria_lectura_sin_estado_reportado_asume_none():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json=[
                {
                    "plantaId": "PL-001",
                    "activoId": "PL-001-PS-01",
                    "fechaHora": "2026-11-18T16:00:00Z",
                    "metrica": "potencia",
                    "valor": 120.5,
                    "unidad": "kW",
                }
            ],
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", client=cliente))
    lecturas = tel.lecturas("PL-001")
    assert len(lecturas) == 1
    assert lecturas[0].estado_reportado is None
    assert lecturas[0].valor == 120.5


def test_telemetria_respuesta_vacia_retorna_lista_vacia():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=[])

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", client=cliente))
    assert tel.lecturas("PL-002") == []


def test_telemetria_paginacion_encadenada_x_next_offset():
    peticiones = []

    def handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        offset = int(request.url.params.get("offset", "0"))
        if offset == 0:
            return httpx.Response(
                200,
                json=[
                    {
                        "plantaId": "PL-001",
                        "activoId": "PL-001-PS-01",
                        "fechaHora": "2026-11-01T00:00:00Z",
                        "metrica": "potencia",
                        "valor": 10.0,
                    },
                    {
                        "plantaId": "PL-001",
                        "activoId": "PL-001-PS-02",
                        "fechaHora": "2026-11-01T00:00:00Z",
                        "metrica": "potencia",
                        "valor": 12.0,
                    },
                ],
                headers={"X-Next-Offset": "2"},
            )
        return httpx.Response(
            200,
            json=[
                {
                    "plantaId": "PL-001",
                    "activoId": "PL-001-PS-03",
                    "fechaHora": "2026-11-01T00:00:00Z",
                    "metrica": "potencia",
                    "valor": 14.0,
                }
            ],
            # Sin X-Next-Offset, fin de paginación
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", client=cliente))
    lecturas = tel.lecturas("PL-001")

    assert len(lecturas) == 3
    assert [l.activo_id for l in lecturas] == ["PL-001-PS-01", "PL-001-PS-02", "PL-001-PS-03"]
    assert len(peticiones) == 2
    assert peticiones[0].url.params.get("offset") == "0"
    assert peticiones[1].url.params.get("offset") == "2"


def test_telemetria_filtros_query_params():
    peticiones = []

    def handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        assert request.url.params.get("activoId") == "PL-001-PS-07"
        assert request.url.params.get("tipoActivo") == "panel_solar"
        assert request.url.params.get("metrica") == "potencia"
        assert request.url.params.get("desde") == "2026-11-01T00:00:00Z"
        assert request.url.params.get("hasta") == "2026-11-02T00:00:00Z"
        return httpx.Response(200, json=[])

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", client=cliente))
    tel.lecturas(
        "PL-001",
        desde="2026-11-01T00:00:00Z",
        hasta="2026-11-02T00:00:00Z",
        activo_id="PL-001-PS-07",
        tipo_activo="panel_solar",
        metrica="potencia",
    )
    assert len(peticiones) == 1


def test_telemetria_valida_rango_desde_menor_que_hasta():
    cliente = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json=[])))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", client=cliente))

    d = datetime(2026, 11, 10, 0, 0, 0, tzinfo=timezone.utc)
    h = datetime(2026, 11, 9, 0, 0, 0, tzinfo=timezone.utc)
    with pytest.raises(RangoInvalidoError):
        tel.lecturas("PL-001", desde=d, hasta=h)


def test_telemetria_error_400_solicitud_invalida():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={
                "codigo": "SOLICITUD_INVALIDA",
                "mensaje": "La solicitud no cumple el contrato.",
                "requestId": "0a4e9c1d-3f2b-4e8a-b7c6-5d1e2f3a4b5c",
                "detalles": [
                    {
                        "campo": "desde",
                        "problema": "debe ser una fecha RFC 3339 con zona horaria",
                    }
                ],
            },
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", retries=0, client=cliente))

    with pytest.raises(DependenciaError) as exc:
        tel.lecturas("PL-001")
    assert exc.value.status_code == 502
    assert exc.value.status_code_upstream == 400


def test_telemetria_error_429_con_retry_after(monkeypatch):
    import time
    tiempos_sleep = []
    monkeypatch.setattr(time, "sleep", lambda s: tiempos_sleep.append(s))
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(429, headers={"Retry-After": "1.2", "X-Request-Id": "rl-tel"})
        return httpx.Response(
            200,
            json=[
                {
                    "plantaId": "PL-001",
                    "activoId": "PL-001-TB-01",
                    "fechaHora": "2026-11-01T00:00:00Z",
                    "metrica": "potencia",
                    "valor": 55.0,
                }
            ],
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", retries=2, client=cliente))
    lecturas = tel.lecturas("PL-001")

    assert len(lecturas) == 1
    assert llamadas == 2
    assert tiempos_sleep == [1.2]


def test_telemetria_error_502_upstream_inventario():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"mensaje": "Fallo dependencia upstream de Telemetría"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", retries=0, client=cliente))

    with pytest.raises(DependenciaError) as exc:
        tel.lecturas("PL-001")
    assert exc.value.status_code == 502
    assert exc.value.status_code_upstream == 502


def test_telemetria_error_503_servicio_no_disponible():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"mensaje": "Base de datos de Telemetría no disponible"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    tel = TelemetriaClient(ClienteHttp("http://mock-tel", "equipo-2", "Telemetría", retries=0, client=cliente))

    with pytest.raises(DependenciaError) as exc:
        tel.lecturas("PL-001")
    assert exc.value.status_code == 502
    assert exc.value.status_code_upstream == 503


@pytest.mark.anyio
async def test_async_telemetria_client():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Equipo-Consumidor") == "equipo-5"
        assert request.headers.get("X-Request-Id") == "async-tel-req"
        return httpx.Response(
            200,
            json=[
                {
                    "plantaId": "PL-001",
                    "activoId": "PL-001-PS-07",
                    "fechaHora": "2026-11-18T15:30:00Z",
                    "metrica": "potencia",
                    "valor": 150.0,
                    "unidad": "kW",
                }
            ],
            headers={"X-Request-Id": "async-tel-up"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
        async_tel = AsyncTelemetriaClient(
            AsyncClienteHttp("http://mock-tel", "equipo-2", "Telemetría", client=aclient)
        )
        lecturas = await async_tel.lecturas("PL-001", request_id="async-tel-req")
        assert len(lecturas) == 1
        assert lecturas[0].valor == 150.0
