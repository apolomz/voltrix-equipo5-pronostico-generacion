from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone

import httpx
import pytest

from app.config import Config
from app.sources.errors import (
    ConfiguracionIncompletaError,
    DependenciaError,
    PlantaNoEncontradaError,
)
from app.sources.http import ClienteHttp

try:
    from app.sources.service import DataInputService
except ImportError:
    DataInputService = None

try:
    from app.sources.telemetria import TelemetriaClient
except ImportError:
    TelemetriaClient = None

DESDE = datetime(2026, 11, 1, tzinfo=timezone.utc)
HASTA = datetime(2026, 11, 2, tzinfo=timezone.utc)


def _config(**cambios):
    base = Config.desde_entorno()
    valores = dict(
        demo_mode=False,
        inventario_url="http://mock/eq1",
        telemetria_url="http://mock/eq2",
        reportes_url="http://mock/eq4",
        validar_activos=True,
        reportes_generar_si_vacio=False,
        demo_fallback=False,
    )
    valores.update(cambios)
    return replace(base, **valores)


def _handler(reportes_vacio: bool = False, telemetria: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        ruta = request.url.path
        if ruta == "/eq1/plantas":
            return httpx.Response(
                200,
                json={
                    "datos": [{"id": "PL-001", "nombre": "Planta 1", "estado": "operativo"}],
                    "total": 1,
                    "limit": 200,
                    "offset": 0,
                },
                headers={"X-Request-Id": "mock-1"},
            )
        if ruta == "/eq1/plantas/PL-999":
            return httpx.Response(404, json={"codigo": "NO_ENCONTRADO"})
        if ruta == "/eq1/activos":
            return httpx.Response(
                200,
                json={
                    "datos": [
                        {
                            "id": "PL-001-PS-01",
                            "plantaId": "PL-001",
                            "tipo": "panel_solar",
                            "estado": "operativo",
                            "capacidadNominalKw": 120,
                        }
                    ],
                    "total": 1,
                },
            )
        if ruta == "/eq4/reportes/generacion":
            if reportes_vacio:
                return httpx.Response(200, json={"datos": [], "total": 0})
            datos = [
                {
                    "plantaId": "PL-001",
                    "periodoInicio": f"2026-11-01T{hora:02d}:00:00Z",
                    "energiaKwh": 10.0 + hora,
                    "granularidad": "hora",
                }
                for hora in range(24)
            ]
            return httpx.Response(200, json={"datos": datos, "total": 24})
        if ruta == "/eq2/telemetria/PL-001":
            if not telemetria:
                return httpx.Response(200, json=[])
            datos = [
                {
                    "plantaId": "PL-001",
                    "activoId": "PL-001-PS-01",
                    "fechaHora": f"2026-11-01T{hora:02d}:00:00Z",
                    "metrica": "potencia",
                    "valor": 10.0,
                    "unidad": "kW",
                }
                for hora in range(24)
            ]
            return httpx.Response(200, json=datos)
        return httpx.Response(404, json={"codigo": "NO_ENCONTRADO", "ruta": ruta})

    return handler


@pytest.mark.skipif(DataInputService is None, reason="DataInputService pendiente de integración")
def test_data_service_usa_reportes():
    cliente = httpx.Client(transport=httpx.MockTransport(_handler()))
    servicio = DataInputService(_config(), http_client=cliente)
    try:
        resultado = servicio.obtener_series(["PL-001"], "hora", DESDE, HASTA)
    finally:
        servicio.cerrar()

    assert resultado.origen_datos == "dependencias"
    assert len(resultado.series) == 1
    assert len(resultado.series[0].puntos) == 24
    assert resultado.series[0].puntos[0].generacion_kwh == 10.0


@pytest.mark.skipif(DataInputService is None, reason="DataInputService pendiente de integración")
def test_data_service_cae_a_telemetria():
    cliente = httpx.Client(transport=httpx.MockTransport(_handler(reportes_vacio=True, telemetria=True)))
    servicio = DataInputService(_config(), http_client=cliente)
    try:
        resultado = servicio.obtener_series(["PL-001"], "hora", DESDE, HASTA)
    finally:
        servicio.cerrar()

    assert resultado.origen_datos == "dependencias"
    assert len(resultado.series[0].puntos) == 24
    assert all(punto.generacion_kwh == 10.0 for punto in resultado.series[0].puntos)
    assert any("Telemetría" in aviso for aviso in resultado.advertencias)


@pytest.mark.skipif(DataInputService is None, reason="DataInputService pendiente de integración")
def test_data_service_planta_desconocida():
    cliente = httpx.Client(transport=httpx.MockTransport(_handler()))
    servicio = DataInputService(_config(validar_activos=False), http_client=cliente)
    try:
        with pytest.raises(PlantaNoEncontradaError):
            servicio.obtener_series(["PL-999"], "hora", DESDE, HASTA)
    finally:
        servicio.cerrar()


@pytest.mark.skipif(DataInputService is None, reason="DataInputService pendiente de integración")
def test_data_service_configuracion_incompleta():
    servicio = DataInputService(_config(inventario_url=None, validar_activos=False))
    try:
        with pytest.raises(ConfiguracionIncompletaError):
            servicio.obtener_series(["PL-001"], "hora", DESDE, HASTA)
    finally:
        servicio.cerrar()


def test_cliente_http_reintenta_503_y_propaga_headers():
    llamadas = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        if len(llamadas) == 1:
            return httpx.Response(503, json={"mensaje": "arrancando"})
        return httpx.Response(200, json={"ok": True})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    api = ClienteHttp(
        "http://mock", "equipo-2", "Telemetría", retries=1, client=cliente
    )
    assert api.get_json("/x", request_id="req-123") == {"ok": True}
    assert len(llamadas) == 2
    assert llamadas[1].headers["X-Equipo-Consumidor"] == "equipo-5"
    assert llamadas[1].headers["X-Request-Id"] == "req-123"


@pytest.mark.skipif(TelemetriaClient is None, reason="TelemetriaClient pendiente de implementación")
def test_telemetria_sigue_x_next_offset():
    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        if offset == 0:
            return httpx.Response(
                200,
                json=[
                    {
                        "plantaId": "PL-001",
                        "fechaHora": "2026-11-01T00:00:00Z",
                        "metrica": "potencia",
                        "valor": 1,
                        "unidad": "kW",
                    },
                    {
                        "plantaId": "PL-001",
                        "fechaHora": "2026-11-01T01:00:00Z",
                        "metrica": "potencia",
                        "valor": 2,
                        "unidad": "kW",
                    },
                ],
                headers={"X-Next-Offset": "2"},
            )
        return httpx.Response(
            200,
            json=[
                {
                    "plantaId": "PL-001",
                    "fechaHora": "2026-11-01T02:00:00Z",
                    "metrica": "potencia",
                    "valor": 3,
                    "unidad": "kW",
                }
            ],
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    api = TelemetriaClient(
        ClienteHttp("http://mock", "equipo-2", "Telemetría", client=cliente)
    )
    lecturas = api.lecturas("PL-001", DESDE, HASTA)
    assert len(lecturas) == 3


@pytest.mark.skipif(DataInputService is None, reason="DataInputService pendiente de integración")
def test_inventario_caido_devuelve_502():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"mensaje": "sin servicio"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    servicio = DataInputService(_config(validar_activos=False), http_client=cliente)
    try:
        with pytest.raises(DependenciaError) as exc:
            servicio.obtener_series(["PL-001"], "hora", DESDE, HASTA)
    finally:
        servicio.cerrar()
    assert exc.value.status_code == 502


@pytest.mark.skipif(DataInputService is None, reason="DataInputService pendiente de integración")
def test_demo_fallback_completa_plantas_sin_datos():
    cliente = httpx.Client(transport=httpx.MockTransport(_handler(reportes_vacio=True, telemetria=False)))
    servicio = DataInputService(
        _config(validar_activos=False, demo_fallback=True), http_client=cliente
    )
    try:
        resultado = servicio.obtener_series(["PL-001"], "hora", DESDE, HASTA)
    finally:
        servicio.cerrar()
    assert resultado.origen_datos == "demo"
    assert resultado.series[0].origen == "demo"
    assert len(resultado.series[0].puntos) == 24


def test_validar_y_formatear_rango_rfc3339_valido():
    from app.sources.http import validar_y_formatear_rango_rfc3339

    d = datetime(2026, 11, 24, 5, 0, 0, tzinfo=timezone.utc)
    h = datetime(2026, 11, 25, 5, 0, 0, tzinfo=timezone.utc)
    d_str, h_str = validar_y_formatear_rango_rfc3339(d, h)
    assert d_str == "2026-11-24T05:00:00+00:00"
    assert h_str == "2026-11-25T05:00:00+00:00"


def test_validar_rango_rfc3339_rechaza_naive_y_orden_invalido():
    from app.sources.errors import RangoInvalidoError
    from app.sources.http import validar_y_formatear_rango_rfc3339

    naive = datetime(2026, 11, 24, 5, 0, 0)
    con_tz = datetime(2026, 11, 25, 5, 0, 0, tzinfo=timezone.utc)

    with pytest.raises(RangoInvalidoError, match="zona horaria explícita"):
        validar_y_formatear_rango_rfc3339(naive, con_tz)

    with pytest.raises(RangoInvalidoError, match="zona horaria explícita"):
        validar_y_formatear_rango_rfc3339(con_tz, naive)

    # desde >= hasta
    d = datetime(2026, 11, 25, 5, 0, 0, tzinfo=timezone.utc)
    h = datetime(2026, 11, 24, 5, 0, 0, tzinfo=timezone.utc)
    with pytest.raises(RangoInvalidoError, match="menor que 'hasta'"):
        validar_y_formatear_rango_rfc3339(d, h)


def test_cliente_captura_upstream_request_id():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True}, headers={"X-Request-Id": "upstream-uuid-456"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    api = ClienteHttp("http://mock", "equipo-1", "Inventario", client=cliente)
    payload, headers = api.get_json("/plantas", request_id="client-req-123", con_headers=True)
    assert payload == {"ok": True}
    assert headers.get("X-Request-Id") == "upstream-uuid-456"


def test_cliente_http_manejo_429_con_retry_after(monkeypatch):
    import time
    tiempos_sleep = []
    monkeypatch.setattr(time, "sleep", lambda s: tiempos_sleep.append(s))

    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(429, headers={"Retry-After": "1.5", "X-Request-Id": "rate-limit-1"})
        return httpx.Response(200, json={"exito": True}, headers={"X-Request-Id": "ok-2"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    api = ClienteHttp("http://mock", "equipo-4", "Reportes", retries=2, client=cliente)
    resultado = api.get_json("/reportes/generacion")
    assert resultado == {"exito": True}
    assert llamadas == 2
    assert tiempos_sleep == [1.5]


@pytest.mark.anyio
async def test_async_cliente_http():
    from app.sources.http import AsyncClienteHttp

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Equipo-Consumidor") == "equipo-5"
        assert request.headers.get("X-Request-Id") == "async-req-001"
        return httpx.Response(200, json={"status": "ok"}, headers={"X-Request-Id": "up-async-001"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
        api = AsyncClienteHttp("http://mock", "equipo-1", "Inventario", client=aclient)
        res = await api.get_json("/test", request_id="async-req-001")
        assert res == {"status": "ok"}

