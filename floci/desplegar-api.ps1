<#
  Voltrix Energy - Equipo 5 (Pronóstico de Generación)
  Componente A: despliega la API en el clúster EKS emulado de Floci.

  1. Construye la imagen Docker de la API con el Dockerfile del repo.
  2. La importa en el registro de imágenes (containerd) del nodo k3s.
  3. Aplica los manifiestos de floci/k8s/ (ConfigMap, Secret, PostgreSQL,
     Deployment con 2 réplicas y Service).
  4. Espera a que todo quede Running y verifica /health a través del Service.

  Requisito: haber corrido antes floci/crear-cluster.ps1.
  Uso (desde la raíz del repo):
      powershell -ExecutionPolicy Bypass -File floci/desplegar-api.ps1
#>

$ErrorActionPreference = "Continue"
Set-Location $PSScriptRoot
$Repo = Split-Path $PSScriptRoot -Parent

$Ctx      = "voltrix-equipo5"
$Ns       = "voltrix-equipo5"
$Image    = "voltrix-equipo5-pronostico:1.0.0"
$TarLocal = Join-Path $env:TEMP "voltrix-pronostico.tar"
$TarNodo  = "/tmp/voltrix-pronostico.tar"

function Assert-Ok([string]$Mensaje) { if ($LASTEXITCODE -ne 0) { throw $Mensaje } }
function Paso([string]$Texto) { Write-Host "`n==> $Texto" -ForegroundColor Cyan }

# kubectl debe usar el perfil floci-voltrix, no credenciales sueltas.
Remove-Item Env:AWS_ACCESS_KEY_ID, Env:AWS_SECRET_ACCESS_KEY -ErrorAction SilentlyContinue

# --- 1. Clúster disponible ------------------------------------------------
Paso "Verificando el clúster $Ctx"
$null = kubectl --context $Ctx get nodes 2>&1
if ($LASTEXITCODE -ne 0) {
    throw "No hay conexión con el clúster. Corre primero: floci/crear-cluster.ps1"
}

# --- 2. Imagen de la API --------------------------------------------------
Paso "Construyendo la imagen $Image"
docker build --platform linux/amd64 --provenance=false -t $Image $Repo
Assert-Ok "Falló la construcción de la imagen"

# --- 3. Importar la imagen en el nodo k3s -----------------------------------
Paso "Buscando el contenedor del nodo k3s"
$candidatos = docker ps --format "{{.Names}}|{{.Image}}" |
    Where-Object { $_ -match "k3s" -or $_ -match "eks" } |
    ForEach-Object { ($_ -split "\|")[0] } |
    Where-Object { $_ -ne "voltrix-floci" }
$Nodo = $candidatos | Where-Object { $_ -match $Ctx } | Select-Object -First 1
if (-not $Nodo) { $Nodo = $candidatos | Select-Object -First 1 }
if (-not $Nodo) { throw "No se encontró el contenedor k3s. Revisa con: docker ps" }
Write-Host "Nodo k3s: $Nodo"

Paso "Importando la imagen en el registro del nodo k3s"
docker save --platform linux/amd64 -o $TarLocal $Image
Assert-Ok "No se pudo exportar la imagen"
docker cp $TarLocal "${Nodo}:$TarNodo"
Assert-Ok "No se pudo copiar la imagen al nodo"
# La imagen de k3s de Floci no trae "k3s ctr"; se usa ctr directo contra el
# containerd de k3s, en el namespace k8s.io que usa Kubernetes.
docker exec $Nodo ctr -a /run/k3s/containerd/containerd.sock -n k8s.io images import $TarNodo
Assert-Ok "No se pudo importar la imagen en k3s"
docker exec $Nodo rm -f $TarNodo | Out-Null
Remove-Item $TarLocal -ErrorAction SilentlyContinue
docker exec $Nodo ctr -a /run/k3s/containerd/containerd.sock -n k8s.io images ls -q | Select-String "voltrix-equipo5-pronostico"

# --- 4. Manifiestos -------------------------------------------------------
Paso "Aplicando manifiestos de floci/k8s"
$null = kubectl --context $Ctx -n $Ns get deployment pronostico-api 2>&1
$yaExistia = ($LASTEXITCODE -eq 0)

kubectl --context $Ctx apply -f k8s
Assert-Ok "Falló kubectl apply"

# Si el Deployment ya existía, se reinicia para tomar la imagen recién importada.
if ($yaExistia) {
    kubectl --context $Ctx -n $Ns rollout restart deployment/pronostico-api
}

Paso "Esperando PostgreSQL"
kubectl --context $Ctx -n $Ns rollout status deployment/voltrix-db --timeout=180s
Assert-Ok "PostgreSQL no quedó listo. Revisa: kubectl -n $Ns describe pod -l app=voltrix-db"

Paso "Esperando las 2 réplicas de la API"
kubectl --context $Ctx -n $Ns rollout status deployment/pronostico-api --timeout=300s
Assert-Ok "La API no quedó lista. Revisa: kubectl -n $Ns logs -l app=pronostico-api"

# --- 5. Evidencia ---------------------------------------------------------
Paso "Pods y Services (kubectl get pods,svc)"
kubectl --context $Ctx -n $Ns get pods,svc -o wide

Paso "Prueba de /health a través del Service pronostico-api"
kubectl --context $Ctx -n $Ns exec deploy/pronostico-api -- python -c "import urllib.request; print(urllib.request.urlopen('http://pronostico-api:8000/health', timeout=5).read().decode())"

Write-Host "`nAPI desplegada en Floci EKS con 2 réplicas." -ForegroundColor Green
Write-Host "Para probarla desde tu PC:  kubectl --context $Ctx -n $Ns port-forward svc/pronostico-api 8080:8000"
Write-Host "y abre http://localhost:8080/docs"
