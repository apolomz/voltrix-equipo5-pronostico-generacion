#!/usr/bin/env bash
# Voltrix Energy - Equipo 5 (Pronóstico de Generación)
# Componente A: despliega la API en el clúster EKS emulado de Floci.
# Versión Linux/macOS de desplegar-api.ps1 (mismos pasos).
#
# Requisito: haber corrido antes floci/crear-cluster.sh.
# Uso (desde la raíz del repo):  bash floci/desplegar-api.sh
set -euo pipefail
cd "$(dirname "$0")"
REPO="$(cd .. && pwd)"

CTX="voltrix-equipo5"
NS="voltrix-equipo5"
IMAGE="voltrix-equipo5-pronostico:1.0.0"
TAR_LOCAL="$(mktemp -d)/voltrix-pronostico.tar"
TAR_NODO="/tmp/voltrix-pronostico.tar"

paso() { printf '\n==> %s\n' "$1"; }
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY || true

paso "Verificando el clúster $CTX"
kubectl --context "$CTX" get nodes >/dev/null 2>&1 \
  || { echo "No hay conexión con el clúster. Corre primero: floci/crear-cluster.sh"; exit 1; }

paso "Construyendo la imagen $IMAGE"
docker build --platform linux/amd64 --provenance=false -t "$IMAGE" "$REPO"

paso "Buscando el contenedor del nodo k3s"
CANDIDATOS=$(docker ps --format '{{.Names}}|{{.Image}}' | grep -Ei 'k3s|eks' \
  | cut -d'|' -f1 | grep -v '^voltrix-floci$' || true)
NODO=$(echo "$CANDIDATOS" | grep "$CTX" | head -n1 || true)
[ -z "$NODO" ] && NODO=$(echo "$CANDIDATOS" | head -n1)
[ -z "$NODO" ] && { echo "No se encontró el contenedor k3s. Revisa con: docker ps"; exit 1; }
echo "Nodo k3s: $NODO"

paso "Importando la imagen en el registro del nodo k3s"
docker save --platform linux/amd64 -o "$TAR_LOCAL" "$IMAGE"
docker cp "$TAR_LOCAL" "$NODO:$TAR_NODO"
# La imagen de k3s de Floci no trae "k3s ctr"; se usa ctr directo.
docker exec "$NODO" ctr -a /run/k3s/containerd/containerd.sock -n k8s.io images import "$TAR_NODO"
docker exec "$NODO" rm -f "$TAR_NODO"
rm -f "$TAR_LOCAL"
docker exec "$NODO" ctr -a /run/k3s/containerd/containerd.sock -n k8s.io images ls -q | grep voltrix-equipo5-pronostico || true

paso "Aplicando manifiestos de floci/k8s"
YA_EXISTIA=false
kubectl --context "$CTX" -n "$NS" get deployment pronostico-api >/dev/null 2>&1 && YA_EXISTIA=true
kubectl --context "$CTX" apply -f k8s
if [ "$YA_EXISTIA" = true ]; then
  kubectl --context "$CTX" -n "$NS" rollout restart deployment/pronostico-api
fi

paso "Esperando PostgreSQL"
kubectl --context "$CTX" -n "$NS" rollout status deployment/voltrix-db --timeout=180s

paso "Esperando las 2 réplicas de la API"
kubectl --context "$CTX" -n "$NS" rollout status deployment/pronostico-api --timeout=300s

paso "Pods y Services (kubectl get pods,svc)"
kubectl --context "$CTX" -n "$NS" get pods,svc -o wide

paso "Prueba de /health a través del Service pronostico-api"
kubectl --context "$CTX" -n "$NS" exec deploy/pronostico-api -- python -c \
  "import urllib.request; print(urllib.request.urlopen('http://pronostico-api:8000/health', timeout=5).read().decode())"

echo
echo "API desplegada en Floci EKS con 2 réplicas."
echo "Para probarla: kubectl --context $CTX -n $NS port-forward svc/pronostico-api 8080:8000"
