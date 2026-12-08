# Voltrix Energy — Equipo 5: Pronóstico de Generación

Microservicio para estimar la generación futura de energía por planta. Usa
regresión lineal y **descomposición de datos planta por planta** con tres
caminos de ejecución: secuencial (línea base), hilos y procesos.

Incluye integración HTTP real con los contratos de los **Equipos 1 (Inventario),
2 (Telemetría) y 4 (Reportes)**, consumo habilitado para el **Equipo 6
(Mantenimiento Predictivo)**, cascada de resiliencia con `DEMO_FALLBACK`,
despliegue en AWS EC2 con PostgreSQL 16 + CI/CD, y orquestación en Kubernetes
(EKS emulado con Floci).

- Contrato publicado: <https://apolomz.github.io/voltrix-equipo5-pronostico-generacion/>
- Swagger local: <http://localhost:8000/docs>

## Integrantes

- Jhoan Sebastian Fernandez
- Juan Fernando Duque Jojoa
- Jean Paul Davalos Valencia
- Joan Sebastian Rivera Henk
- Martin Stivensson

## Stack

- Python 3.12, FastAPI y Pydantic v2
- NumPy para la regresión lineal (`np.polyfit`)
- `ThreadPoolExecutor` y `ProcessPoolExecutor` para el cálculo paralelo
- PostgreSQL 16 (`postgres:16-alpine`) para persistencia `JSONB` (con fallback en memoria si no está configurada)
- Docker, Docker Compose y GitHub Actions (CI/CD hacia GHCR y EC2)
- Floci (AWS IAM + EKS emulado con k3s) y `kubectl`
- Pytest (`122` pruebas automatizadas) y `httpx.MockTransport`

## Arquitectura

```text
POST /pronosticos/generar
        │
        ▼
app/sources/service.py  ──►  Inventario (Eq1)  ──► valida plantas/activos y capacidadInstaladaKw
        │                 ├─►  Reportes (Eq4)    ──► agregados históricos (fuente primaria)
        │                 ├─►  Telemetría (Eq2)  ──► lecturas W→kW con X-Next-Offset (secundaria)
        │                 └─►  demo.py            ──► respaldo calibrado (si DEMO_FALLBACK=true)
        ▼
app/forecast.py  ──►  secuencial | hilos | procesos (planta por planta)
        │
        ▼
app/store.py  ──►  PostgreSQL 16 (JSONB) o memoria
```

### Precedencia de datos en modo real (`DEMO_MODE=false`)

1. **Inventario de Activos (Equipo 1)** valida que cada `planta_id` exista y extrae `capacidadInstaladaKw` (y activos si `VALIDAR_ACTIVOS=true`). Si la planta no existe (`404`), se propaga `404 PLANTA_NO_ENCONTRADA` sin activar respaldo demo.
2. **Reportes de Generación (Equipo 4)** entrega los agregados históricos diarios/horarios (`energiaKwh`) sin `activoId`. Se requieren al menos **2 observaciones** para regresión lineal.
3. **Telemetría de Plantas (Equipo 2)** actúa como fuente secundaria cuando Reportes falla o entrega `< 2` observaciones; sigue el header `X-Next-Offset`, normaliza unidades de `W` a `kW` (`÷ 1000`) y agrega por periodo.
4. **Respaldo controlado (`DEMO_FALLBACK`)**: si tanto Reportes como Telemetría fallan o tienen `< 2` observaciones:
   - `DEMO_FALLBACK=true`: genera serie sintética calibrada con `capacidadInstaladaKw` y registra advertencia en la respuesta.
   - `DEMO_FALLBACK=false`: responde `502 DATOS_NO_DISPONIBLES` con el esquema estándar `ErrorResponse`.

Todas las peticiones entrantes y salientes propagan `X-Request-Id` y envían `X-Equipo-Consumidor: equipo-5`. Si una dependencia falla, la API responde `502`; si falta configuración, `503`.

## Endpoints

| Método | Ruta | Descripción |
|---|---|---|
| `POST` | `/pronosticos/generar?modo=secuencial\|paralelo&backend=auto\|thread\|process&workers=N` | Genera pronósticos para una o varias plantas |
| `GET` | `/pronosticos/{plantaId}` | Consulta el último pronóstico guardado de una planta |
| `GET` | `/dependencias/estado` | Comprueba la conectividad con los equipos 1, 2 y 4 |
| `GET` | `/health` | Salud de la API, PostgreSQL, modo activo y dependencias |
| `GET` | `/openapi.yaml` | Contrato OpenAPI 3.0.3 en YAML |

La solicitud acepta `planta_ids`/`horizonte_periodos` y también los alias
`plantaIds`/`horizontePeriodos` de la plantilla común. Las fechas deben incluir
zona horaria (RFC 3339) y el rango máximo es de 31 días.

## Modo demo (arranque desde cero)

```bash
cp .env.example .env
docker compose up --build -d
docker compose ps
curl http://localhost:8000/health
python scripts/smoke_demo.py --base-url http://localhost:8000
```

El modo demo no llama a otros equipos. Genera `PL-001…PL-080` con perfiles
solares, eólicos e híbridos deterministas, y devuelve `origen_datos: demo`.

Prueba los tres caminos:

```bash
curl -X POST "http://localhost:8000/pronosticos/generar?modo=secuencial" \
  -H "Content-Type: application/json" \
  -d '{"planta_ids":["PL-001","PL-002"],"horizonte_periodos":6,"frecuencia":"hora"}'

curl -X POST "http://localhost:8000/pronosticos/generar?modo=paralelo&backend=thread&workers=2" \
  -H "Content-Type: application/json" \
  -d '{"planta_ids":["PL-001","PL-002"],"horizonte_periodos":6,"frecuencia":"hora"}'

curl -X POST "http://localhost:8000/pronosticos/generar?modo=paralelo&backend=process&workers=2" \
  -H "Content-Type: application/json" \
  -d '{"planta_ids":["PL-001","PL-002"],"horizonte_periodos":6,"frecuencia":"hora"}'
```

## Modo real y mock local

El mock implementa el subconjunto de los contratos de los equipos 1, 2 y 4 que
consume este servicio:

```bash
# Terminal 1
python scripts/mock_dependencias.py

# Terminal 2
DEMO_MODE=false \
INVENTARIO_BASE_URL=http://127.0.0.1:9000/eq1 \
TELEMETRIA_BASE_URL=http://127.0.0.1:9000/eq2 \
REPORTES_BASE_URL=http://127.0.0.1:9000/eq4 \
uvicorn app.main:app --reload --port 8000
```

Luego:

```bash
curl http://localhost:8000/dependencias/estado
curl -X POST "http://localhost:8000/pronosticos/generar" \
  -H "Content-Type: application/json" \
  -d '{"planta_ids":["PL-001"],"horizonte_periodos":6}'
```

En EC2, define las URLs de la hoja `Coordinacion_Voltrix` en `.env` (variables
`INVENTARIO_BASE_URL`, `TELEMETRIA_BASE_URL`, `REPORTES_BASE_URL`). Ninguna URL ni
secreto se escribe en el código.

## Pruebas (`122` tests automatizados)

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
pytest -v
```

Incluye suites unitarias, contratos reales de Equipos 1/2/4 (`tests/test_contratos_reales.py`),
cascada e integración E2E (`tests/test_integracion.py`, `tests/test_sources.py`),
equivalencia numérica (`tests/test_equivalencia.py`), validación OpenAPI (`tests/test_openapi.py`)
y API/persistencia (`tests/test_api.py`). Adicionalmente, `postman/` provee la colección
`Voltrix-Equipo5.postman_collection.json` y entornos para Local y EC2.

## Benchmark de paralelismo

```bash
python scripts/benchmark.py \
  --plants 80 --samples 30000 --horizon 24 --workers 2 --repeats 7 \
  --output benchmarks/benchmark_local.json
```

Especificaciones reales de hardware local donde se ejecutaron los benchmarks
(`benchmarks/benchmark_20261125_wsl_*.json` y `benchmarks/benchmark_rivera.json`):

- **CPU:** AMD Ryzen 5 5600G (6 núcleos físicos / 12 hilos lógicos)
- **RAM / SO (WSL2):** 7.2 GB RAM asignados, Linux 6.18.58.1-WSL2 x86_64 (Python 3.10.12, NumPy 2.2.6) — hasta **2.31×** con 8 procesos (80 plantas × 100k muestras)
- **RAM / SO (Windows):** 15.85 GB RAM total, Windows 11 x86_64 (Python 3.14.7, NumPy 2.5.5) — hasta **1.73×** (40 plantas) y **1.56×** (80 plantas) con 8 procesos (30k muestras)

En EC2 (1 GiB RAM) se utiliza `PARALLEL_BACKEND=thread` y `MAX_WORKERS=2` para mantener
bajo consumo de memoria sin duplicar intérpretes, logrando `1.12×–1.20×` de mejora.
Ver [`docs/DECISION_PARALELISMO.md`](docs/DECISION_PARALELISMO.md).

## Estructura

```text
app/
  config.py            variables de entorno y carga .env
  forecast.py          motor secuencial/hilos/procesos
  main.py              API FastAPI, trazabilidad y manejo JSON de errores
  schemas.py           contrato Pydantic v2
  store.py             PostgreSQL 16 (JSONB) o memoria
  sources/             capa de entrada de datos
    demo.py            generador determinista
    http.py            cliente httpx con reintentos y trazabilidad
    inventario.py      Equipo 1
    telemetria.py      Equipo 2 (X-Next-Offset, W→kW)
    reportes.py        Equipo 4
    service.py         DataInputService (cascada y DEMO_FALLBACK)
  services/
    pronostico.py      caso de uso generar_pronosticos
floci/                 IaC Floci EKS + manifiestos k8s/ + políticas IAM
postman/               colección y entornos Postman (Local y EC2)
scripts/               benchmark.py, deploy_ec2.sh, mock_dependencias.py, smoke_demo.py
tests/                 122 pruebas automatizadas en pytest
docs/                  CONTRATO_API.md, DECISION_PARALELISMO.md, FUENTES_DATOS.md
```

## Despliegue

### 1. AWS EC2 con Docker Compose y CI/CD

- `docker-compose.yaml` levanta `voltrix-equipo5-api` (`384m` RAM, usuario no-root `appuser`) y `voltrix-equipo5-db` (`postgres:16-alpine`, `256m` RAM en red interna aislada `voltrix-network`).
- El pipeline `.github/workflows/ci-cd.yml` ejecuta `pytest -q`, valida Compose y smoke test Docker en cada PR/push a `main`, publica la imagen en GHCR y despliega por SSH en EC2 mediante `scripts/deploy_ec2.sh` con rollback automático si falla `/health` (ver [`docs/CICD.md`](docs/CICD.md)).

### 2. Kubernetes (EKS emulado con Floci)

Requiere Docker en modo root, AWS CLI v2 y `kubectl`. Ejecuta ambos scripts en orden desde la raíz del repositorio:

**Windows (PowerShell):**

```powershell
powershell -ExecutionPolicy Bypass -File floci/crear-cluster.ps1
powershell -ExecutionPolicy Bypass -File floci/desplegar-api.ps1
kubectl --context voltrix-equipo5 -n voltrix-equipo5 get pods,svc,deploy
```

**Linux / macOS (Bash):**

```bash
bash floci/crear-cluster.sh
bash floci/desplegar-api.sh
kubectl --context voltrix-equipo5 -n voltrix-equipo5 get pods,svc,deploy
```

Para detalles completos de IAM, probes, `port-forward` y limpieza, consulta [`floci/README.md`](floci/README.md).

## Contratos externos integrados

La integración HTTP real en `app/sources/` implementa los contratos exactos de los
Equipos 1 (Inventario de Activos), 2 (Telemetría de Plantas, OpenAPI 1.2.0 con
paginación `X-Next-Offset` y normalización `W` → `kW`) y 4 (Reportes de
Generación con paginación por `total` y rangos RFC 3339), verificados con
`tests/test_inventario.py`, `tests/test_telemetria.py`, `tests/test_reportes.py` y
`tests/test_contratos_reales.py`.
