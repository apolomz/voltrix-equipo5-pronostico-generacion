#!/usr/bin/env bash
set -euo pipefail

: "${APP_DIR:?La variable APP_DIR es obligatoria}"
: "${API_IMAGE:?La variable API_IMAGE es obligatoria}"
: "${GHCR_USER:?La variable GHCR_USER es obligatoria}"

if ! IFS= read -r GHCR_TOKEN || [[ -z "$GHCR_TOKEN" ]]; then
  echo "ERROR: No se recibió GHCR_TOKEN por entrada estándar (stdin)." >&2
  exit 1
fi

if [[ ! -d "$APP_DIR" ]]; then
  echo "ERROR: No existe el directorio de la aplicación en EC2: $APP_DIR" >&2
  exit 1
fi

cd "$APP_DIR"

if [[ ! -f ".env" ]]; then
  echo "ERROR: No se encontró $APP_DIR/.env. Este script no crea ni sobrescribe .env para proteger secretos." >&2
  exit 1
fi

if [[ ! -f "docker-compose.yaml" || ! -f "docker-compose.prod.yaml" ]]; then
  echo "ERROR: Faltan docker-compose.yaml o docker-compose.prod.yaml en $APP_DIR." >&2
  exit 1
fi

if docker info >/dev/null 2>&1; then
  USE_SUDO=0
elif sudo -n docker info >/dev/null 2>&1; then
  USE_SUDO=1
else
  echo "ERROR: No se puede ejecutar docker ni con sudo sin contraseña." >&2
  exit 1
fi

run_docker() {
  if [[ "$USE_SUDO" -eq 1 ]]; then
    sudo -n docker "$@"
  else
    docker "$@"
  fi
}

run_compose() {
  local image="$1"
  shift
  if [[ "$USE_SUDO" -eq 1 ]]; then
    sudo -n env "API_IMAGE=$image" docker compose -f docker-compose.yaml -f docker-compose.prod.yaml "$@"
  else
    API_IMAGE="$image" docker compose -f docker-compose.yaml -f docker-compose.prod.yaml "$@"
  fi
}

cleanup() {
  run_docker logout ghcr.io >/dev/null 2>&1 || true
}
trap cleanup EXIT

echo "==> Iniciando sesión en ghcr.io como $GHCR_USER..."
printf '%s\n' "$GHCR_TOKEN" | run_docker login ghcr.io -u "$GHCR_USER" --password-stdin

PREV_IMAGE="$(run_docker inspect --format='{{.Config.Image}}' voltrix-equipo5-api 2>/dev/null || true)"
echo "==> Imagen actual: ${PREV_IMAGE:-ninguna}"
echo "==> Descargando nueva imagen: $API_IMAGE"
run_compose "$API_IMAGE" pull api

echo "==> Levantando servicios sin reconstruir en EC2..."
run_compose "$API_IMAGE" up -d --no-build --remove-orphans

API_PORT="$(grep -E '^API_PORT=' .env 2>/dev/null | tail -n1 | cut -d= -f2- | sed 's/[[:space:]]*#.*//' | tr -d "\"'\r " || true)"
API_PORT="${API_PORT:-8000}"

HEALTH_URL="http://127.0.0.1:${API_PORT}/health"
HEALTH_OK=0
HEALTH_RESPONSE=""

echo "==> Esperando healthcheck en $HEALTH_URL (máximo 60s)..."
for intento in $(seq 1 30); do
  if HEALTH_RESPONSE="$(curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null)" && grep -q '"disponible"' <<<"$HEALTH_RESPONSE"; then
    HEALTH_OK=1
    break
  fi
  echo "    Intento $intento/30: esperando respuesta saludable..."
  sleep 2
done

if [[ "$HEALTH_OK" -ne 1 ]]; then
  echo "ERROR: El healthcheck falló después de 60s para $API_IMAGE." >&2
  echo "==> Últimos logs del contenedor api:" >&2
  run_compose "$API_IMAGE" logs --tail=80 api >&2 || true

  if [[ -n "$PREV_IMAGE" && "$PREV_IMAGE" != "$API_IMAGE" ]] && run_docker image inspect "$PREV_IMAGE" >/dev/null 2>&1; then
    echo "==> Ejecutando rollback automático a la imagen anterior: $PREV_IMAGE" >&2
    run_compose "$PREV_IMAGE" up -d --no-build --pull never >&2 || true

    ROLLBACK_OK=0
    for _ in $(seq 1 15); do
      if ROLLBACK_HEALTH="$(curl -fsS --max-time 5 "$HEALTH_URL" 2>/dev/null)" && grep -q '"disponible"' <<<"$ROLLBACK_HEALTH"; then
        ROLLBACK_OK=1
        echo "==> Rollback saludable: $ROLLBACK_HEALTH" >&2
        break
      fi
      sleep 2
    done

    if [[ "$ROLLBACK_OK" -ne 1 ]]; then
      echo "ADVERTENCIA: El contenedor volvió a $PREV_IMAGE, pero /health aún no respondió 'disponible' tras el rollback." >&2
    fi
  else
    echo "ADVERTENCIA: No hay imagen previa válida en caché local para hacer rollback." >&2
  fi

  exit 1
fi

echo "==> Despliegue saludable: $HEALTH_RESPONSE"
echo "==> Estado de los contenedores:"
run_compose "$API_IMAGE" ps

echo "==> Limpiando imágenes dangling para proteger el disco..."
run_docker image prune -f
