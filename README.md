# calle-completa-receptor

Servicio web para la app Calle Completa. Recibe fotos de campo, las deja un momento en cuarentena, quita metadatos, difumina caras y placas, guarda solo la versión difuminada y permite a coordinadores revisar, borrar y exportar un ZIP para JOSM. No escribe en OpenStreetMap.

Licencia del código: GPL-3.0. Véase `LICENSE`.

Este repositorio no incluye un servidor de mapatones. Las fases posteriores (notas de voz, bocetos aproximados, análisis de fotos ya difuminadas e informes de error) quedan solo como diseño: el esquema actual no las implementa.

## Instalación local

Requisitos: Python 3.12, y `age` si va a crear respaldos.

```bash
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python scripts/descargar_modelos.py --destino modelos
cp .env.example .env
```

Complete `.env`. `MAX_GB` es obligatorio y no tiene valor por defecto. `VERSION` también es obligatorio.

```bash
export $(grep -v '^#' .env | xargs)
export RUTA_DATOS="$PWD/datos"
export MODELOS_DIR="$PWD/modelos"
PYTHONPATH=src uvicorn receptor.main:app --host 127.0.0.1 --port 8000
```

Los modelos no se descargan durante una petición. El script comprueba tamaño y SHA-256 según `modelos/manifiesto.json`. La imagen Docker hace esa descarga en la construcción.

## Docker Compose

El archivo de Compose se llama `docker-compose.yml`.

```bash
cp .env.example .env
# Complete MAX_GB y el resto de variables.
docker compose up --build
```

Hay dos servicios que comparten el volumen `datos`: `web` y `retencion`. Un fallo del trabajo diario no tumba la API.

El puerto publicado es `127.0.0.1:8000`. El servicio solo escucha en la máquina local. El acceso público es únicamente a través del túnel. No publique `8000` en todas las interfaces.

## Variables

| Variable | Uso |
| --- | --- |
| `VERSION` | Versión del servicio y del User-Agent `CalleCompletaReceptor/<version>`. |
| `MAX_FOTO_KB` | Tope del JPEG. Por defecto 600. |
| `MAX_FOTOS_DIA` | Tope de fotos aceptadas por usuario y por día. Por defecto 300. El día se corta en America/Bogota. |
| `MAX_GB` | Tope de disco de la base y de las fotos difuminadas. Obligatorio. Sin número acordado: POR_DECIDIR. Si se supera, la subida se rechaza y no se borra nada antiguo. |
| `USUARIOS_PERMITIDOS` | Ids OSM separados por coma. Si está vacía y `MODO_ABIERTO` no es verdadero, el servicio no arranca. |
| `MODO_ABIERTO` | Por defecto `false`. Con `true` y la lista vacía, cualquier usuario OSM autenticado puede usar la API. |
| `RETENCION_FOTOS_DIAS` | Borrado por antigüedad. Provisional 365. POR_DECIDIR. |
| `LIMITE_IP_POR_MINUTO` | Límite por IP en `/v1` y en el acceso de coordinación. Provisional 60 por minuto. POR_DECIDIR. |
| `PROXIES_DE_CONFIANZA` | IPs o redes del proxy de confianza, separadas por coma. Solo si la petición llega desde una de ellas se toma la IP del cliente de `CF-Connecting-IP` o del último salto válido de `X-Forwarded-For`. Vacío: esas cabeceras se ignoran. |
| `OSM_API_BASE` | API para validar el token. Por defecto `https://api.openstreetmap.org`. |
| `OSM_OAUTH_BASE` | Base de OAuth. Por defecto `https://www.openstreetmap.org`. |
| `OSM_OAUTH_CLIENT_ID` | App OAuth de coordinación. Vacío en el ejemplo. |
| `OSM_OAUTH_CLIENT_SECRET` | Secreto de esa app. Solo en el entorno. |
| `OSM_OAUTH_REDIRECT_URI` | URL de retorno. |
| `COORDINADORES` | Ids OSM autorizados a `/coordinacion`. |
| `SESION_COORD_SECRETO` | Firma de la cookie de sesión. |
| `COOKIE_COORD_SEGURA` | Por defecto `true`. La cookie de coordinación lleva `Secure` y caduca a las 8 horas. En pruebas locales por HTTP puede ponerse `false`. |
| `RESPALDO_CONSERVAR` | Cuántas copias cifradas se conservan. Por defecto 7. Al respaldar se borran las más viejas. |
| `RUTA_DATOS` | Raíz del volumen. Por defecto `/datos`. |
| `RESPALDO_DESTINO` | Directorio de copias. |
| `RESPALDO_CLAVE` | Identidad age (`AGE-SECRET-KEY-...`) o destinatario `age1...`. Nunca se registra. |
| `TEXTO_ACEPTACION_VERSION` | Versión vigente del texto. El texto legal sigue POR_DECIDIR. |
| `MODELOS_DIR` | Directorio de modelos ya verificados. |

## API

`GET /salud` no pide autenticación. Devuelve estado y espacio usado. No incluye datos personales.

Las rutas `/v1/*` piden `Authorization: Bearer <token OSM>`. La app envía el token de OpenStreetMap de la persona. Ese token puede editar. El servidor solo lo usa para consultar la identidad con `GET {OSM_API_BASE}/api/0.6/user/details.json` y el User-Agent indicado. No lo guarda y no lo registra en los logs. En memoria queda el hash del token, el id y el nombre de usuario durante 10 minutos. La wiki de OSM indica que `user/details` pide el permiso `read_prefs`.

- `POST /v1/aceptaciones` con `{version_texto, version_app}`. Guarda id OSM, nombre de usuario, fecha UTC y ambas versiones. Un usuario puede tener varias aceptaciones. Si `version_texto` no es la vigente, se rechaza.
- `GET /v1/aceptaciones/mia` devuelve la aceptación más reciente.
- `POST /v1/fotos` recibe JPEG y metadatos en `multipart/form-data`. Exige aceptación vigente y no revocada, y `autoriza_guardar` verdadero. El original solo existe en cuarentena. Si el difuminado falla, se borra todo lo de esa subida.
- `DELETE /v1/fotos/{id}` borra la foto del dueño. Otro usuario recibe 404.
- `DELETE /v1/mis-datos` borra las fotos del usuario y marca sus aceptaciones como revocadas. Las filas de aceptación se conservan.

Campos de la subida: `archivo`, `lat`, `lon`, `fecha`, `tipo_pregunta`, `tipo_objeto`, `id_objeto`, `respuesta`, `autoriza_guardar`, y `direccion_camara` opcional.

Códigos: 400 datos inválidos, 401 sin token o token rechazado, 403 usuario no permitido o sin aceptación vigente, 404 foto inexistente o ajena, 413 foto demasiado grande, 429 límite por IP o tope diario, 507 tope `MAX_GB`.

## Coordinación

`/coordinacion` entra con OAuth 2 de OSM y el permiso `read_prefs`. Después comprueba que el id esté en `COORDINADORES`. La página muestra el id numérico OSM. La cookie guarda un identificador opaco, lleva `Secure` salvo en pruebas locales, y caduca a las 8 horas. El token de OSM no se guarda en la sesión. Si el proceso reinicia, hay que volver a entrar. Salir y los borrados son `POST` con un token anti-CSRF.

La página permite filtrar por fecha y por rectángulo, ver la foto difuminada, borrar una foto, borrar los datos de un usuario con confirmación y descargar un ZIP para JOSM. El ZIP lleva las fotos difuminadas, la posición y la dirección en el EXIF de una copia, y `fotos.txt`. No incluye originales ni tokens. Cada acceso queda en la bitácora, sin nombre de usuario.

El registro de la aplicación OAuth en OSM sigue POR_DECIDIR. Este servicio no crea esa aplicación.

## Difuminado

`difuminar(ruta_entrada, ruta_salida)` devuelve cuántas caras, placas y regiones en total se difuminaron. Corre en CPU con ONNX Runtime.

- Caras: YuNet `face_detection_yunet_2023mar.onnx`, licencia MIT.
- Placas: `tinylens/license-plate-detector-small`, `onnx/model_quantized.onnx` int8, licencia Apache-2.0.

Los hashes están en `modelos/manifiesto.json`. Los avisos de licencia están en `licencias/`.

Límites conocidos:

- Una foto sin caras ni placas puede guardarse con cero regiones si el detector terminó sin error.
- YuNet puede fallar con caras muy grandes, de perfil, tapadas o muy pequeñas. El módulo reescala la imagen y también recorre mosaicos.
- El detector de placas aplasta la entrada a 640×640. Las placas pequeñas o lejanas se pierden a menudo. Por eso las fotos grandes se parten en mosaicos con solape.
- No hay una medición propia con un conjunto amplio de placas colombianas. Las cinco fotos de `ejemplos/` solo comprueban que en cada una se detecta al menos una región.
- El difuminado automático no sustituye la revisión de un coordinador.
- `opencv-python-headless` incluye FFmpeg bajo LGPL-2.1. No se modifica esa biblioteca. Hay que conservar sus avisos.

## Retención

El servicio `retencion` borra fotos más viejas que `RETENCION_FOTOS_DIAS`, borra cuarentena huérfana de más de 1 hora y reconcilia disco y base. El log solo lleva conteos.

## Respaldo y restauración

`scripts/respaldo.sh` copia la base y las fotos difuminadas a `RESPALDO_DESTINO` y las cifra con `age` y `RESPALDO_CLAVE`. No copia la cuarentena. No escribe la clave en la salida. Conserva solo las `RESPALDO_CONSERVAR` copias más recientes (7 si no se indica otra cifra). Un dato ya borrado puede seguir en una copia anterior hasta esa rotación.

Restauración:

1. Descifrar: `age --decrypt -i identidad.txt -o respaldo.tar respaldo-….tar.age`. Si `RESPALDO_CLAVE` es la identidad `AGE-SECRET-KEY-...`, esa misma identidad descifra. Si es un destinatario `age1...`, use el archivo de identidad correspondiente, guardado fuera del repositorio.
2. Parar `web` y `retencion`.
3. Reemplazar `receptor.sqlite` y el directorio `fotos` dentro de `RUTA_DATOS` con el contenido del archivo.
4. Arrancar de nuevo.
5. Comprobar `GET /salud`.

La clave de respaldo no va en el repositorio.

## Pruebas

Las pruebas usan una API falsa de OSM. No usan tokens reales. Antes de correrlas, descargue los modelos:

```bash
python scripts/descargar_modelos.py --destino modelos
pytest
```

La procedencia y la licencia de las cinco imágenes están en `ejemplos/LICENCIAS.md`.

## Privacidad

Véase `PRIVACIDAD.md`.
