# CI/CD — Integración y Despliegue Continuo (GitHub Actions → GHCR → EC2)

Este proyecto utiliza **GitHub Actions** ([`.github/workflows/ci-cd.yml`](../.github/workflows/ci-cd.yml)), **GitHub Container Registry (GHCR)** y un despliegue por SSH con [`scripts/deploy_ec2.sh`](../scripts/deploy_ec2.sh) y [`docker-compose.prod.yaml`](../docker-compose.prod.yaml) para automatizar pruebas, construcción de imagen y despliegue en la instancia EC2.

Construir la imagen en GitHub Actions y descargarla en EC2 desde GHCR evita compilar en la instancia (de 1 GiB de RAM) y no requiere `git` instalado en el servidor.

## 1. Arquitectura del pipeline

1. **Job `ci`** (se ejecuta en cada `push` a `main`, `pull_request` hacia `main` y `workflow_dispatch`):
   - Instala Python 3.12 y las dependencias de `requirements.txt`.
   - Ejecuta `pytest -q`.
   - Valida sintaxis de `scripts/deploy_ec2.sh` (`bash -n`) y la configuración combinada de `docker-compose.yaml` + `docker-compose.prod.yaml`.
   - Construye la imagen Docker, levanta un contenedor en modo demo y corre `scripts/smoke_demo.py`.
2. **Job `build-and-push`** (solo en `push` a `main` o `workflow_dispatch` con `deploy=true`):
   - Inicia sesión en `ghcr.io` usando `GITHUB_TOKEN`.
   - Construye y publica la imagen con etiquetas `ghcr.io/<owner>/<repo>:sha-<commit7>` y `:latest`, aprovechando caché en GitHub Actions.
3. **Job `deploy`** (después de `build-and-push`, con concurrencia serializada en producción):
   - Valida que existan los Secrets requeridos en el repositorio.
   - Copia `docker-compose.yaml`, `docker-compose.prod.yaml` y `scripts/deploy_ec2.sh` a la EC2 vía `scp`.
   - Ejecuta `scripts/deploy_ec2.sh` vía SSH pasando `GITHUB_TOKEN` por `stdin`:
     - Inicia sesión temporalmente en `ghcr.io` (con `logout` garantizado al salir).
     - Registra la imagen previa de `voltrix-equipo5-api`.
     - Descarga la nueva imagen (`docker compose pull api`) y actualiza el servicio sin reconstruir (`up -d --no-build --remove-orphans`).
     - Espera hasta 60 s a que `http://127.0.0.1:${API_PORT}/health` responda `"disponible"`.
     - Si falla el healthcheck, muestra logs recientes y realiza **rollback automático** a la imagen anterior en caché local (`--pull never`).
     - Si el despliegue es saludable, ejecuta `docker image prune -f` para proteger el disco de la EC2.
   - Finalmente, el runner de GitHub Actions valida `http://<EC2_HOST>:8000/health` desde el exterior.

## 2. Secrets requeridos en GitHub

Configúralos en el repositorio de GitHub: **Settings → Secrets and variables → Actions → Repository secrets → New repository secret**.

| Secret | Descripción | Cómo obtenerlo |
|---|---|---|
| `EC2_HOST` | IP pública o DNS público de la instancia EC2 | En la consola de AWS (EC2 → Instances → *Public IPv4 address*) o ejecutando `curl -s https://checkip.amazonaws.com` desde dentro de la EC2. También figura en `postman/Voltrix-EC2.postman_environment.json`. |
| `EC2_USER` | Usuario SSH de la instancia (en Amazon Linux suele ser `ec2-user`; en Ubuntu, `ubuntu`) | Ejecutar `whoami` dentro de la sesión SSH de la EC2. |
| `EC2_APP_DIR` | Ruta absoluta de la carpeta del proyecto en la EC2 donde viven `.env` y `docker-compose.yaml` | Conectar por SSH, entrar al directorio del despliegue y ejecutar `pwd` (por ejemplo, `/home/ec2-user/voltrix-equipo5`). |
| `EC2_SSH_KEY` | Contenido completo de la llave privada `.pem` (incluyendo `BEGIN` y `END`) | Abrir el archivo `.pem` local (por ejemplo `cat /ruta/a/tu-llave.pem`) y pegar todo su contenido. **Nunca** subas archivos `.pem` al repositorio. |

### Variables opcionales de repositorio (`Variables`)

En **Settings → Secrets and variables → Actions → Variables** puedes definir opcionalmente:

- `EC2_SSH_PORT`: puerto SSH si no es `22` (por defecto `22`).
- `EC2_API_PORT`: puerto público de la API para la verificación externa final (por defecto `8000`).

> **Nota sobre permisos de paquetes en GHCR:** asegúrate de que en **Settings → Actions → General → Workflow permissions** esté habilitado **Read and write permissions** (o que el job tenga `packages: write`, ya incluido en el workflow). Si el paquete GHCR se publica como privado, la EC2 igual podrá descargarlo durante el despliegue usando `GITHUB_TOKEN` temporalmente vía `stdin`.

## 3. Consideraciones sobre la instancia EC2

- **Archivo `.env` preservado:** el pipeline **nunca** sobrescribe ni borra `$EC2_APP_DIR/.env`. Las variables de base de datos (`POSTGRES_PASSWORD`), modo real/demo y URLs de los demás equipos permanecen intactas en la EC2.
- **`docker` con o sin `sudo`:** `scripts/deploy_ec2.sh` detecta automáticamente si `EC2_USER` puede hablar directo con el socket de Docker (`docker info`) o si requiere `sudo -n docker`. Si prefieres que `ec2-user` use Docker sin `sudo`, puedes ejecutar una vez dentro de la EC2:
  ```bash
  sudo usermod -aG docker ec2-user
  ```
  (Los cambios de grupo aplican en nuevas sesiones SSH).
- **Security Group:**
  - Puerto `22` (TCP): accesible para conexiones SSH desde GitHub Actions.
  - Puerto `8000` (TCP): accesible para el healthcheck externo y consumidores de la API.
- **IP Elástica (Elastic IP):** si reinicias o detienes la instancia EC2 en AWS y no tiene Elastic IP asociada, su IP pública cambiará y deberás actualizar `EC2_HOST`.

## 4. Cómo ejecutar manualmente y verificar

1. En GitHub, ve a la pestaña **Actions → CI/CD - Voltrix Equipo 5 → Run workflow**.
2. Selecciona la rama `main` y deja marcada la opción **Desplegar en EC2 después de pasar CI**.
3. Al finalizar los 3 jobs (`ci`, `build-and-push`, `deploy`), verifica:
   ```bash
   curl http://<EC2_HOST>:8000/health
   ```
   y en la EC2 (si necesitas inspeccionar contenedores):
   ```bash
   cd <EC2_APP_DIR>
   sudo docker compose -f docker-compose.yaml -f docker-compose.prod.yaml ps
   ```
