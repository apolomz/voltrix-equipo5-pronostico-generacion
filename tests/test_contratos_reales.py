"""Pruebas con respuestas simuladas en el formato EXACTO de los contratos.

Fuentes de los ejemplos:
* Equipo 1 (Inventario de Activos): GET /plantas, GET /plantas/{plantaId},
  GET /activos?plantaId=  -> paginas {datos, total, limit, offset}.
  La planta NO trae `estado`; los activos traen `actualizadoEn` y `fechaInstalacion`.
* Equipo 2 (Telemetria de Plantas): GET /telemetria/{plantaId} -> lista JSON
  (sin envoltorio), potencia en W y cabecera X-Next-Offset si hay mas paginas.
* Equipo 4 (Reportes de Generacion): GET /reportes/generacion -> pagina
  {datos, total, limit, offset} con periodos en -05:00 y campos nulos.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import httpx
import pytest

import app.sources.http as http_mod
from app.config import Config
from app.sources.errors import DependenciaError
from app.sources.http import ClienteHttp
from app.sources.reportes import ReportesClient
from app.sources.service import DataInputService

UTC = timezone.utc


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


# ----------------------------------------------------------------- Equipo 1
PLANTA_001 = {
    "id": "PL-001",
    "nombre": "Microplanta Solar Jamundí",
    "tipo": "solar",
    "clienteId": "CLI-COOP-01",
    "municipio": "Jamundí",
    "capacidadInstaladaKw": 120.5,
    "creadoEn": "2026-11-19T13:00:00Z",
}

PLANTA_001_DETALLE = PLANTA_001 | {
    "resumen": {
        "totalActivos": 2,
        "porTipo": {"panel_solar": 1, "turbina": 1, "banco_baterias": 0},
        "porEstado": {"operativo": 1, "en_mantenimiento": 1, "fuera_de_servicio": 0},
    }
}

ACTIVOS_PL_001 = [
    {
        "id": "PL-001-PS-07",
        "plantaId": "PL-001",
        "tipo": "panel_solar",
        "estado": "operativo",
        "capacidadNominalKw": 0.55,
        "fechaInstalacion": "2025-03-14",
        "actualizadoEn": "2026-11-19T13:00:00Z",
    },
    {
        "id": "PL-001-TB-01",
        "plantaId": "PL-001",
        "tipo": "turbina",
        "estado": "en_mantenimiento",
        "capacidadNominalKw": 50,
        "fechaInstalacion": "2024-08-02",
        "actualizadoEn": "2026-11-19T14:00:00Z",
    },
]

ERROR_NO_DISPONIBLE = {
    "codigo": "NO_DISPONIBLE",
    "mensaje": "No hay conexión con la base de datos.",
    "requestId": "8f1b3d5a-2c7e-4f9a-b6d0-1e4c7a9b2d5f",
}

ERROR_SOBRECARGA = {
    "codigo": "SOBRECARGA",
    "mensaje": "El servicio está atendiendo el máximo de peticiones simultáneas.",
    "requestId": "2e7a4c9b-6d1f-4b8e-a3c5-7f0d2b9e4a1c",
}


def _inventario(request: httpx.Request) -> httpx.Response | None:
    ruta = request.url.path
    if ruta == "/eq1/plantas":
        return httpx.Response(
            200,
            json={"datos": [PLANTA_001], "total": 1, "limit": 200, "offset": 0},
            headers={"X-Request-Id": "mock-eq1"},
        )
    if ruta == "/eq1/plantas/PL-001":
        return httpx.Response(200, json=PLANTA_001_DETALLE, headers={"X-Request-Id": "mock-eq1"})
    if ruta == "/eq1/activos":
        return httpx.Response(
            200,
            json={"datos": ACTIVOS_PL_001, "total": 2, "limit": 200, "offset": 0},
            headers={"X-Request-Id": "mock-eq1"},
        )
    return None


# ----------------------------------------------------------------- Equipo 4
# Ejemplo "PaginaAgregadosEjemplo" del contrato (energía diaria, periodos en -05:00).
PAGINA_REPORTES_DIARIA = {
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
}

PAGINA_REPORTES_VACIA = {"datos": [], "total": 0, "limit": 50, "offset": 0}


# ----------------------------------------------------------------- Equipo 2
def _lecturas_telemetria(horas: int, muestras_por_hora: int) -> list[dict]:
    """Lecturas de un panel con potencia constante de 55 000 W (formato del contrato)."""
    inicio = datetime(2026, 11, 18, tzinfo=UTC)
    paso = timedelta(minutes=60 // muestras_por_hora)
    lecturas = []
    for indice in range(horas * muestras_por_hora):
        momento = inicio + paso * indice
        lectura = {
            "plantaId": "PL-001",
            "activoId": "PL-001-PS-07",
            "fechaHora": momento.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "metrica": "potencia",
            "valor": 55000,
            "unidad": "W",
        }
        if indice % 40 == 0:
            lectura["estadoReportado"] = "operativo"
        lecturas.append(lectura)
    return lecturas


def _consultar_con_telemetria(lecturas: list[dict], dias: int):
    """Reportes vacío y Telemetría paginada con X-Next-Offset, como en el contrato."""
    paginas_pedidas: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        respuesta = _inventario(request)
        if respuesta is not None:
            return respuesta
        if request.url.path == "/eq4/reportes/generacion":
            return httpx.Response(200, json=PAGINA_REPORTES_VACIA)
        if request.url.path == "/eq2/telemetria/PL-001":
            limit = int(request.url.params.get("limit", "50"))
            offset = int(request.url.params.get("offset", "0"))
            paginas_pedidas.append(offset)
            pagina = lecturas[offset : offset + limit]
            cabeceras = {"X-Request-Id": "mock-eq2"}
            if offset + limit < len(lecturas):
                cabeceras["X-Next-Offset"] = str(offset + limit)
            return httpx.Response(200, json=pagina, headers=cabeceras)
        return httpx.Response(404, json={"codigo": "NO_ENCONTRADO"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    servicio = DataInputService(_config(validar_activos=False), http_client=cliente)
    try:
        resultado = servicio.obtener_series(
            ["PL-001"],
            "hora",
            datetime(2026, 11, 18, tzinfo=UTC),
            datetime(2026, 11, 18, tzinfo=UTC) + timedelta(days=dias),
        )
    finally:
        servicio.cerrar()
    return resultado, paginas_pedidas


# ===================================================================== tests
def test_reportes_formato_real_diario_con_zona_horaria_y_nulos():
    """Reportes (-05:00, activoId nulo) + Inventario real -> serie en UTC."""
    llamadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        respuesta = _inventario(request)
        if respuesta is not None:
            return respuesta
        if request.url.path == "/eq4/reportes/generacion":
            params = request.url.params
            if params.get("plantaId") == "PL-001" and params.get("granularidad") == "dia":
                return httpx.Response(200, json=PAGINA_REPORTES_DIARIA)
            return httpx.Response(200, json=PAGINA_REPORTES_VACIA)
        return httpx.Response(404, json={"codigo": "NO_ENCONTRADO"})

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    servicio = DataInputService(_config(), http_client=cliente)
    try:
        resultado = servicio.obtener_series(
            ["PL-001"], "dia", datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 8, tzinfo=UTC)
        )
    finally:
        servicio.cerrar()

    assert resultado.origen_datos == "dependencias"
    puntos = resultado.series[0].puntos
    assert len(puntos) == 2
    # 2026-11-01T00:00:00-05:00 == 2026-11-01T05:00:00Z
    assert puntos[0].periodo == datetime(2026, 11, 1, 5, tzinfo=UTC)
    assert puntos[1].periodo == datetime(2026, 11, 2, 5, tzinfo=UTC)
    assert puntos[0].generacion_kwh == pytest.approx(1843.52)
    assert puntos[1].generacion_kwh == pytest.approx(1702.09)
    # Un activo en mantenimiento y otro operativo no debe generar alertas de plantas caídas.
    assert not any("fuera de servicio" in aviso for aviso in resultado.advertencias)

    # Trazabilidad y parámetros que exige el contrato de Reportes.
    assert all(llamada.headers["X-Equipo-Consumidor"] == "equipo-5" for llamada in llamadas)
    reportes = [r for r in llamadas if r.url.path == "/eq4/reportes/generacion"]
    assert reportes and reportes[0].url.params["plantaId"] == "PL-001"
    assert reportes[0].url.params["granularidad"] == "dia"
    assert reportes[0].url.params["limit"] == "200"


def test_telemetria_formato_real_potencia_en_w_con_paginacion():
    """Reportes vacío -> Telemetría real: lista simple, W, X-Next-Offset, estadoReportado.

    Una lectura por hora (72 en total) para que el resultado no dependa de cómo se
    integre la potencia dentro de la hora.
    """
    lecturas = _lecturas_telemetria(horas=72, muestras_por_hora=1)
    resultado, paginas_pedidas = _consultar_con_telemetria(lecturas, dias=3)

    # Siguió X-Next-Offset hasta agotar las 72 lecturas (el tamaño de página lo decide el cliente).
    assert paginas_pedidas[0] == 0
    assert len(paginas_pedidas) >= 2
    assert paginas_pedidas == sorted(set(paginas_pedidas))
    assert max(paginas_pedidas) < 72

    puntos = resultado.series[0].puntos
    assert len(puntos) == 72
    # 55 000 W = 55 kW durante una hora -> 55 kWh por periodo.
    assert all(punto.generacion_kwh == pytest.approx(55.0) for punto in puntos)
    assert any("Telemetría" in aviso for aviso in resultado.advertencias)


@pytest.mark.xfail(
    reason=(
        "Hallazgo a confirmar con el equipo: _serie_desde_lecturas suma todas las lecturas de "
        "potencia de la hora. Con varias muestras por hora se multiplica la energía "
        "(10 muestras de 55 kW dan 550 en vez de 55 kWh). Debería promediar por activo y "
        "luego sumar los activos."
    ),
    strict=False,
)
def test_telemetria_varias_muestras_por_hora_no_multiplica_la_energia():
    lecturas = _lecturas_telemetria(horas=24, muestras_por_hora=10)  # una cada 6 minutos
    resultado, _ = _consultar_con_telemetria(lecturas, dias=1)

    puntos = resultado.series[0].puntos
    assert len(puntos) == 24
    # Potencia constante de 55 kW durante cada hora = 55 kWh por hora.
    assert all(punto.generacion_kwh == pytest.approx(55.0) for punto in puntos)


def test_inventario_cae_con_error_real_y_se_traduce_a_502():
    """Cuerpo Error real del contrato (503 NO_DISPONIBLE) -> DEPENDENCIA_FALLIDA 502."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            503, json=ERROR_NO_DISPONIBLE, headers={"X-Request-Id": ERROR_NO_DISPONIBLE["requestId"]}
        )

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    servicio = DataInputService(_config(http_retries=0), http_client=cliente)
    try:
        with pytest.raises(DependenciaError) as exc:
            servicio.obtener_series(
                ["PL-001"], "hora", datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 2, tzinfo=UTC)
            )
    finally:
        servicio.cerrar()

    error = exc.value
    assert error.status_code == 502
    assert error.codigo == "DEPENDENCIA_FALLIDA"
    assert error.detalles[0]["campo"] == "equipo-1"
    assert "No hay conexión con la base de datos." in error.detalles[0]["problema"]


def test_reportes_429_con_retry_after_reintenta_y_lee_pagina_real(monkeypatch):
    """429 SOBRECARGA con Retry-After: 1 -> espera 1 s, reintenta y obtiene la página real."""
    esperas: list[float] = []
    monkeypatch.setattr(http_mod.time, "sleep", esperas.append)
    llamadas: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        llamadas.append(request)
        if len(llamadas) == 1:
            return httpx.Response(
                429,
                json=ERROR_SOBRECARGA,
                headers={"Retry-After": "1", "X-Request-Id": ERROR_SOBRECARGA["requestId"]},
            )
        return httpx.Response(200, json=PAGINA_REPORTES_DIARIA)

    cliente = httpx.Client(transport=httpx.MockTransport(handler))
    api = ReportesClient(
        ClienteHttp("http://mock/eq4", "equipo-4", "Reportes de Generación", retries=1, client=cliente)
    )
    agregados = api.historial(
        "PL-001", datetime(2026, 11, 1, tzinfo=UTC), datetime(2026, 11, 8, tzinfo=UTC), "dia"
    )

    assert len(llamadas) == 2
    assert esperas == [1.0]
    assert len(agregados) == 2
    assert agregados[0].activo_id is None
    assert agregados[0].energia_kwh == pytest.approx(1843.52)
    assert agregados[0].periodo_inicio == datetime(2026, 11, 1, 5, tzinfo=UTC)
