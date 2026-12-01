"""Pruebas unitarias para el cliente de Reportes de Generación (Equipo 4).

Alineado con el contrato OpenAPI oficial de Reportes de Generación y reglas de Equipo 5.
"""

from __future__ import annotations

from datetime import datetime, timezone
import httpx
import pytest

from app.config import Config
from app.sources.errors import DependenciaError, RangoInvalidoError
from app.sources.http import AsyncClienteHttp, ClienteHttp
from app.sources.reportes import AsyncReportesClient, ReportesClient, normalizar_fecha_rfc3339


def test_config_lee_reportes_base_url(monkeypatch):
    monkeypatch.setenv("REPORTES_BASE_URL", "http://18.222.190.108:8080")
    config = Config.desde_entorno()
    assert config.reportes_url == "http://18.222.190.108:8080"


def test_normalizar_fecha_rfc3339():
    naive = datetime(2026, 11, 1, 0, 0, 0)
    normalizada = normalizar_fecha_rfc3339(naive)
    assert "+00:00" in normalizada or normalizada.endswith("Z")

    con_tz = datetime(2026, 11, 1, 5, 0, 0, tzinfo=timezone.utc)
    assert normalizar_fecha_rfc3339(con_tz) == "2026-11-01T05:00:00+00:00"

    str_con_z = "2026-11-01T00:00:00Z"
    assert normalizar_fecha_rfc3339(str_con_z) == "2026-11-01T00:00:00Z"

    str_naive = "2026-11-01T00:00:00"
    assert normalizar_fecha_rfc3339(str_naive) == "2026-11-01T00:00:00Z"

    assert normalizar_fecha_rfc3339(None) is None


def test_reportes_historial_contrato_exacto_equipo4():
    peticiones = []

    def handler(request: httpx.Request) -> httpx.Response:
        peticiones.append(request)
        assert request.url.path == "/reportes/generacion"
        assert request.url.params.get("plantaId") == "PL-001"
        assert request.url.params.get("granularidad") == "dia"
        assert request.url.params.get("desde") == "2026-11-01T00:00:00-05:00"
        assert request.url.params.get("hasta") == "2026-11-03T00:00:00-05:00"
        assert "activoId" not in request.url.params
        assert request.headers.get("X-Equipo-Consumidor") == "equipo-5"
        assert request.headers.get("X-Request-Id") == "req-rep-001"

        return httpx.Response(
            200,
            json={
                "datos": [
                    {
                        "plantaId": "PL-001",
                        "activoId": None,
                        "tipoActivo": None,
                        "granularidad": "dia",
                        "periodoInicio": "2026-11-01T00:00:00-05:00",
                        "periodoFin": "2026-11-02T00:00:00-05:00",
                        "energiaKwh": 1843.52,
                        "potenciaPromedioKw": 76.81,
                        "potenciaMaximaKw": 212.4,
                        "numeroLecturas": 960,
                        "capacidadNominalKw": 250,
                        "factorPlanta": 0.3072,
                        "generadoEn": "2026-11-08T02:15:44Z",
                    },
                    {
                        "plantaId": "PL-001",
                        "activoId": None,
                        "tipoActivo": None,
                        "granularidad": "dia",
                        "periodoInicio": "2026-11-02T00:00:00-05:00",
                        "periodoFin": "2026-11-03T00:00:00-05:00",
                        "energiaKwh": 1702.09,
                        "potenciaPromedioKw": 70.92,
                        "potenciaMaximaKw": 198.7,
                        "numeroLecturas": 960,
                        "capacidadNominalKw": 250,
                        "factorPlanta": 0.2837,
                        "generadoEn": "2026-11-08T02:15:44Z",
                    },
                ],
                "total": 2,
                "limit": 50,
                "offset": 0,
            },
            headers={"X-Request-Id": "upstream-rep-001"},
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    rep = ReportesClient(ClienteHttp("http://mock-rep", "equipo-4", "Reportes", client=cliente))
    datos = rep.historial(
        "PL-001",
        desde="2026-11-01T00:00:00-05:00",
        hasta="2026-11-03T00:00:00-05:00",
        granularidad="dia",
        request_id="req-rep-001",
    )

    assert len(datos) == 2
    assert datos[0].planta_id == "PL-001"
    assert datos[0].activo_id is None
    assert datos[0].energia_kwh == 1843.52
    assert datos[0].potencia_promedio_kw == 76.81
    assert datos[0].potencia_maxima_kw == 212.4
    assert datos[0].numero_lecturas == 960
    assert datos[0].capacidad_nominal_kw == 250.0
    assert datos[0].factor_planta == 0.3072

    assert datos[1].planta_id == "PL-001"
    assert datos[1].energia_kwh == 1702.09
    assert datos[1].factor_planta == 0.2837
    assert len(peticiones) == 1


def test_reportes_datos_vacio_retorna_lista_vacia():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"datos": [], "total": 0, "limit": 50, "offset": 0},
            headers={"X-Request-Id": "rep-vacio"},
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    rep = ReportesClient(ClienteHttp("http://mock-rep", "equipo-4", "Reportes", client=cliente))
    resultado = rep.historial("PL-002", desde="2026-11-01T00:00:00Z", hasta="2026-11-02T00:00:00Z")
    assert resultado == []


def test_reportes_valida_rango_desde_menor_que_hasta():
    cliente = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"datos": []})))
    rep = ReportesClient(ClienteHttp("http://mock-rep", "equipo-4", "Reportes", client=cliente))

    d = datetime(2026, 11, 5, 0, 0, 0, tzinfo=timezone.utc)
    h = datetime(2026, 11, 4, 0, 0, 0, tzinfo=timezone.utc)
    with pytest.raises(RangoInvalidoError):
        rep.historial("PL-001", desde=d, hasta=h)


def test_reportes_paginacion_completa():
    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        if offset == 0:
            return httpx.Response(
                200,
                json={
                    "datos": [
                        {
                            "plantaId": "PL-001",
                            "periodoInicio": "2026-11-01T00:00:00Z",
                            "energiaKwh": 100.0,
                            "granularidad": "dia",
                        }
                    ],
                    "total": 2,
                    "limit": 1,
                    "offset": 0,
                },
            )
        return httpx.Response(
            200,
            json={
                "datos": [
                    {
                        "plantaId": "PL-001",
                        "periodoInicio": "2026-11-02T00:00:00Z",
                        "energiaKwh": 200.0,
                        "granularidad": "dia",
                    }
                ],
                "total": 2,
                "limit": 1,
                "offset": 1,
            },
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    rep = ReportesClient(ClienteHttp("http://mock-rep", "equipo-4", "Reportes", client=cliente))
    datos = rep.historial("PL-001", limit=1)
    assert len(datos) == 2
    assert datos[0].energia_kwh == 100.0
    assert datos[1].energia_kwh == 200.0


def test_reportes_error_400_solicitud_invalida():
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
    rep = ReportesClient(ClienteHttp("http://mock-rep", "equipo-4", "Reportes", retries=0, client=cliente))

    with pytest.raises(DependenciaError) as exc:
        rep.historial("PL-001")
    assert exc.value.status_code == 502
    assert exc.value.status_code_upstream == 400


def test_reportes_error_429_con_retry_after(monkeypatch):
    import time
    tiempos_sleep = []
    monkeypatch.setattr(time, "sleep", lambda s: tiempos_sleep.append(s))
    llamadas = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal llamadas
        llamadas += 1
        if llamadas == 1:
            return httpx.Response(429, headers={"Retry-After": "1.5", "X-Request-Id": "rl-rep"})
        return httpx.Response(
            200,
            json={
                "datos": [
                    {
                        "plantaId": "PL-001",
                        "periodoInicio": "2026-11-01T00:00:00Z",
                        "energiaKwh": 50.0,
                    }
                ],
                "total": 1,
                "limit": 50,
                "offset": 0,
            },
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    rep = ReportesClient(ClienteHttp("http://mock-rep", "equipo-4", "Reportes", retries=2, client=cliente))
    datos = rep.historial("PL-001")

    assert len(datos) == 1
    assert llamadas == 2
    assert tiempos_sleep == [1.5]


def test_reportes_error_502_upstream_reportes():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(502, json={"mensaje": "Fallo dependencia upstream"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    rep = ReportesClient(ClienteHttp("http://mock-rep", "equipo-4", "Reportes", retries=0, client=cliente))

    with pytest.raises(DependenciaError) as exc:
        rep.historial("PL-001")
    assert exc.value.status_code == 502
    assert exc.value.status_code_upstream == 502


def test_reportes_error_503_bd_no_disponible():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"mensaje": "Base de datos no disponible"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    rep = ReportesClient(ClienteHttp("http://mock-rep", "equipo-4", "Reportes", retries=0, client=cliente))

    with pytest.raises(DependenciaError) as exc:
        rep.historial("PL-001")
    assert exc.value.status_code == 502
    assert exc.value.status_code_upstream == 503


@pytest.mark.anyio
async def test_async_reportes_client():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("X-Equipo-Consumidor") == "equipo-5"
        assert request.headers.get("X-Request-Id") == "async-rep-req"
        return httpx.Response(
            200,
            json={
                "datos": [
                    {
                        "plantaId": "PL-001",
                        "periodoInicio": "2026-11-01T00:00:00Z",
                        "energiaKwh": 123.45,
                        "potenciaPromedioKw": 15.0,
                    }
                ],
                "total": 1,
                "limit": 50,
                "offset": 0,
            },
            headers={"X-Request-Id": "async-rep-up"},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as aclient:
        async_rep = AsyncReportesClient(
            AsyncClienteHttp("http://mock-rep", "equipo-4", "Reportes", client=aclient)
        )
        datos = await async_rep.historial("PL-001", request_id="async-rep-req")
        assert len(datos) == 1
        assert datos[0].planta_id == "PL-001"
        assert datos[0].energia_kwh == 123.45
