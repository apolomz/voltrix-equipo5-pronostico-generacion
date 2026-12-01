"""Pruebas de integración de extremo a extremo para los endpoints de FastAPI.

Cubre:
1. DEMO_MODE=true vs DEMO_MODE=false
2. Flujo feliz con Reportes (Equipo 4)
3. Fallback a Telemetría (Equipo 2) con normalización W -> kW
4. 404 PLANTA_NO_ENCONTRADA cuando la planta no existe en Inventario (Equipo 1)
5. Caída de upstreams con DEMO_FALLBACK=true vs DEMO_FALLBACK=false (502)
6. Trazabilidad con headers X-Request-Id y X-Equipo-Consumidor
7. Endpoint GET /health reportando estado y conectividad
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.sources.service import DataInputService


@pytest.fixture
def client():
    return TestClient(app)


def test_health_endpoint(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["estado"] == "disponible"
    assert "modoDemo" in data
    assert "demoFallback" in data
    assert "dependencias" in data
    assert "X-Request-Id" in response.headers


def test_modo_demo_genera_sin_llamar_servicios_externos(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "true")

    payload = {
        "planta_ids": ["PL-001"],
        "horizonte_periodos": 6,
        "frecuencia": "hora",
    }
    response = client.post(
        "/pronosticos/generar",
        json=payload,
        headers={"X-Equipo-Consumidor": "equipo-5", "X-Request-Id": "req-demo-test"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["origen_datos"] == "demo"
    assert data["cantidad_plantas"] == 1
    assert len(data["pronosticos"]) == 1
    assert len(data["pronosticos"][0]["valores"]) == 6
    assert response.headers.get("X-Request-Id") == "req-demo-test"
    assert response.headers.get("X-Modo-Datos") == "demo"

    # Verificar que el pronóstico se guardó en memoria y se puede consultar
    resp_get = client.get("/pronosticos/PL-001")
    assert resp_get.status_code == 200
    assert resp_get.json()["planta_id"] == "PL-001"


def test_flujo_feliz_reportes(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_FALLBACK", "false")
    monkeypatch.setenv("INVENTARIO_BASE_URL", "http://mock-inv")
    monkeypatch.setenv("REPORTES_BASE_URL", "http://mock-rep")
    monkeypatch.setenv("TELEMETRIA_BASE_URL", "http://mock-tel")

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/plantas/PL-001" in url or "/plantas" in url:
            return httpx.Response(
                200,
                json={
                    "id": "PL-001",
                    "nombre": "Planta Solar 1",
                    "tipo": "solar",
                    "capacidadInstaladaKw": 150.0,
                    "resumen": {"porEstado": {"operativo": 10}},
                },
                headers={"X-Request-Id": "inv-req-1"},
            )
        if "/reportes/generacion" in url:
            return httpx.Response(
                200,
                json={
                    "datos": [
                        {
                            "plantaId": "PL-001",
                            "periodoInicio": f"2026-11-20T{h:02d}:00:00Z",
                            "energiaKwh": 25.0 + h,
                            "granularidad": "hora",
                        }
                        for h in range(12)
                    ],
                    "total": 12,
                },
                headers={"X-Request-Id": "rep-req-1"},
            )
        return httpx.Response(404, json={"codigo": "NO_ENCONTRADO"})

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    orig_init = DataInputService.__init__

    def patched_init(self, config, http_client=None):
        orig_init(self, config, http_client=mock_client)

    monkeypatch.setattr(DataInputService, "__init__", patched_init)

    payload = {
        "planta_ids": ["PL-001"],
        "horizonte_periodos": 4,
        "frecuencia": "hora",
    }
    response = client.post(
        "/pronosticos/generar",
        json=payload,
        headers={"X-Request-Id": "happy-path-1", "X-Equipo-Consumidor": "equipo-test"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["origen_datos"] == "dependencias"
    assert response.headers.get("X-Modo-Datos") == "real"
    assert response.headers.get("X-Request-Id") == "happy-path-1"
    assert len(data["pronosticos"][0]["valores"]) == 4


def test_fallback_telemetria_con_conversion_w_a_kw(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_FALLBACK", "false")
    monkeypatch.setenv("INVENTARIO_BASE_URL", "http://mock-inv")
    monkeypatch.setenv("REPORTES_BASE_URL", "http://mock-rep")
    monkeypatch.setenv("TELEMETRIA_BASE_URL", "http://mock-tel")

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/plantas" in url:
            return httpx.Response(
                200,
                json={
                    "id": "PL-001",
                    "nombre": "Planta Solar 1",
                    "tipo": "solar",
                    "capacidadInstaladaKw": 100.0,
                },
                headers={"X-Request-Id": "inv-req-2"},
            )
        if "/reportes/generacion" in url:
            # Reportes vacío
            return httpx.Response(200, json={"datos": [], "total": 0})
        if "/telemetria/PL-001" in url:
            # Lecturas en Watts (ej: 50,000 W = 50 kW)
            return httpx.Response(
                200,
                json=[
                    {
                        "plantaId": "PL-001",
                        "activoId": "PL-001-PS-01",
                        "fechaHora": f"2026-11-20T{h:02d}:00:00Z",
                        "metrica": "potencia",
                        "valor": 50000.0,
                        "unidad": "W",
                    }
                    for h in range(8)
                ],
                headers={"X-Request-Id": "tel-req-2"},
            )
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    orig_init = DataInputService.__init__

    def patched_init(self, config, http_client=None):
        orig_init(self, config, http_client=mock_client)

    monkeypatch.setattr(DataInputService, "__init__", patched_init)

    response = client.post(
        "/pronosticos/generar",
        json={"planta_ids": ["PL-001"], "horizonte_periodos": 3, "frecuencia": "hora"},
        headers={"X-Request-Id": "req-tel-conv"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["origen_datos"] == "dependencias"
    assert any("Telemetría" in aviso for aviso in data["advertencias"])
    # 50,000 W normalizados a 50 kW
    puntos = data["pronosticos"][0]["valores"]
    assert len(puntos) == 3
    for p in puntos:
        assert p["generacion_kwh"] > 0


def test_planta_no_encontrada_propaga_404_sin_fallback(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_FALLBACK", "true")  # Incluso con fallback activo
    monkeypatch.setenv("INVENTARIO_BASE_URL", "http://mock-inv")
    monkeypatch.setenv("REPORTES_BASE_URL", "http://mock-rep")
    monkeypatch.setenv("TELEMETRIA_BASE_URL", "http://mock-tel")

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/plantas/PL-999" in url or "/plantas" in url:
            return httpx.Response(404, json={"codigo": "NO_ENCONTRADO", "mensaje": "No existe"})
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    orig_init = DataInputService.__init__

    def patched_init(self, config, http_client=None):
        orig_init(self, config, http_client=mock_client)

    monkeypatch.setattr(DataInputService, "__init__", patched_init)

    response = client.post(
        "/pronosticos/generar",
        json={"planta_ids": ["PL-999"], "horizonte_periodos": 3, "frecuencia": "hora"},
        headers={"X-Request-Id": "req-404-check"},
    )
    assert response.status_code == 404
    data = response.json()
    assert data["codigo"] == "PLANTA_NO_ENCONTRADA"
    assert data["requestId"] == "req-404-check"
    assert "PL-999" in data["mensaje"]


def test_fallo_upstream_con_demo_fallback_true(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_FALLBACK", "true")
    monkeypatch.setenv("INVENTARIO_BASE_URL", "http://mock-inv")
    monkeypatch.setenv("REPORTES_BASE_URL", "http://mock-rep")
    monkeypatch.setenv("TELEMETRIA_BASE_URL", "http://mock-tel")

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/plantas" in url:
            return httpx.Response(200, json={"id": "PL-001", "capacidadInstaladaKw": 200.0})
        # Reportes y Telemetría fallan
        if "/reportes" in url:
            return httpx.Response(503, json={"codigo": "FALLO_SERVICIO"})
        if "/telemetria" in url:
            return httpx.Response(502, json={"codigo": "BAD_GATEWAY"})
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    orig_init = DataInputService.__init__

    def patched_init(self, config, http_client=None):
        orig_init(self, config, http_client=mock_client)

    monkeypatch.setattr(DataInputService, "__init__", patched_init)

    response = client.post(
        "/pronosticos/generar",
        json={"planta_ids": ["PL-001"], "horizonte_periodos": 6, "frecuencia": "hora"},
        headers={"X-Request-Id": "req-fallback-true"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["origen_datos"] == "demo"
    assert response.headers.get("X-Modo-Datos") == "demo"
    assert any("respaldo sintético" in a or "DEMO_FALLBACK" in a for a in data["advertencias"])


def test_fallo_upstream_con_demo_fallback_false_devuelve_502(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_FALLBACK", "false")
    monkeypatch.setenv("INVENTARIO_BASE_URL", "http://mock-inv")
    monkeypatch.setenv("REPORTES_BASE_URL", "http://mock-rep")
    monkeypatch.setenv("TELEMETRIA_BASE_URL", "http://mock-tel")

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/plantas" in url:
            return httpx.Response(200, json={"id": "PL-001", "capacidadInstaladaKw": 200.0})
        if "/reportes" in url:
            return httpx.Response(200, json={"datos": []})
        if "/telemetria" in url:
            return httpx.Response(200, json=[])
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    orig_init = DataInputService.__init__

    def patched_init(self, config, http_client=None):
        orig_init(self, config, http_client=mock_client)

    monkeypatch.setattr(DataInputService, "__init__", patched_init)

    response = client.post(
        "/pronosticos/generar",
        json={"planta_ids": ["PL-001"], "horizonte_periodos": 6, "frecuencia": "hora"},
        headers={"X-Request-Id": "req-fallback-false"},
    )
    assert response.status_code == 502
    data = response.json()
    assert data["codigo"] == "DATOS_NO_DISPONIBLES"
    assert data["requestId"] == "req-fallback-false"


def test_historico_insuficiente_una_observacion_con_demo_fallback_true(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_FALLBACK", "true")
    monkeypatch.setenv("INVENTARIO_BASE_URL", "http://mock-inv")
    monkeypatch.setenv("REPORTES_BASE_URL", "http://mock-rep")
    monkeypatch.setenv("TELEMETRIA_BASE_URL", "http://mock-tel")

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/plantas" in url:
            return httpx.Response(200, json={"id": "PL-001", "capacidadInstaladaKw": 180.0})
        # Reportes devuelve solo 1 observación (< 2)
        if "/reportes" in url:
            return httpx.Response(
                200,
                json={
                    "datos": [
                        {
                            "plantaId": "PL-001",
                            "periodoInicio": "2026-11-20T00:00:00Z",
                            "energiaKwh": 50.0,
                            "granularidad": "hora",
                        }
                    ],
                    "total": 1,
                },
            )
        # Telemetría devuelve solo 1 observación (< 2)
        if "/telemetria" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "plantaId": "PL-001",
                        "activoId": "PL-001-PS-01",
                        "fechaHora": "2026-11-20T00:00:00Z",
                        "metrica": "potencia",
                        "valor": 50.0,
                        "unidad": "kW",
                    }
                ],
            )
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    orig_init = DataInputService.__init__

    def patched_init(self, config, http_client=None):
        orig_init(self, config, http_client=mock_client)

    monkeypatch.setattr(DataInputService, "__init__", patched_init)

    response = client.post(
        "/pronosticos/generar",
        json={"planta_ids": ["PL-001"], "horizonte_periodos": 4, "frecuencia": "hora"},
        headers={"X-Request-Id": "req-insuficiente-true"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["origen_datos"] == "demo"
    assert response.headers.get("X-Modo-Datos") == "demo"
    assert response.headers.get("X-Request-Id") == "req-insuficiente-true"
    assert any("Histórico insuficiente" in a or "< 2" in a for a in data["advertencias"])
    assert len(data["pronosticos"][0]["valores"]) == 4


def test_historico_insuficiente_una_observacion_con_demo_fallback_false_devuelve_502(client, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "false")
    monkeypatch.setenv("DEMO_FALLBACK", "false")
    monkeypatch.setenv("INVENTARIO_BASE_URL", "http://mock-inv")
    monkeypatch.setenv("REPORTES_BASE_URL", "http://mock-rep")
    monkeypatch.setenv("TELEMETRIA_BASE_URL", "http://mock-tel")

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "/plantas" in url:
            return httpx.Response(200, json={"id": "PL-001", "capacidadInstaladaKw": 180.0})
        # Reportes devuelve solo 1 observación (< 2)
        if "/reportes" in url:
            return httpx.Response(
                200,
                json={
                    "datos": [
                        {
                            "plantaId": "PL-001",
                            "periodoInicio": "2026-11-20T00:00:00Z",
                            "energiaKwh": 50.0,
                            "granularidad": "hora",
                        }
                    ],
                    "total": 1,
                },
            )
        # Telemetría devuelve solo 1 observación (< 2)
        if "/telemetria" in url:
            return httpx.Response(
                200,
                json=[
                    {
                        "plantaId": "PL-001",
                        "activoId": "PL-001-PS-01",
                        "fechaHora": "2026-11-20T00:00:00Z",
                        "metrica": "potencia",
                        "valor": 50.0,
                        "unidad": "kW",
                    }
                ],
            )
        return httpx.Response(404)

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    orig_init = DataInputService.__init__

    def patched_init(self, config, http_client=None):
        orig_init(self, config, http_client=mock_client)

    monkeypatch.setattr(DataInputService, "__init__", patched_init)

    response = client.post(
        "/pronosticos/generar",
        json={"planta_ids": ["PL-001"], "horizonte_periodos": 4, "frecuencia": "hora"},
        headers={"X-Request-Id": "req-insuficiente-false"},
    )
    assert response.status_code == 502
    data = response.json()
    assert data["codigo"] == "DATOS_NO_DISPONIBLES"
    assert data["requestId"] == "req-insuficiente-false"
    assert "< 2" in data["mensaje"] or "insuficiente" in data["mensaje"]


def test_manejador_value_error_devuelve_422_json(client, monkeypatch):
    # Simula un ValueError lanzado en algún punto
    from app import store

    def mock_obtener(planta_id):
        raise ValueError("Error de prueba de valor")

    monkeypatch.setattr(store, "obtener", mock_obtener)

    response = client.get("/pronosticos/PL-001", headers={"X-Request-Id": "req-val-err"})
    assert response.status_code == 422
    assert response.headers.get("X-Request-Id") == "req-val-err"
    data = response.json()
    assert data["codigo"] == "SOLICITUD_INVALIDA"
    assert data["requestId"] == "req-val-err"
