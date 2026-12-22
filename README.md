# calle-completa-receptor

Servicio web para la app Calle Completa. Recibe fotos de campo, las deja un momento en cuarentena, quita metadatos, difumina caras y placas, guarda solo la versión difuminada y permite a coordinadores revisar, marcar como procesado y exportar un ZIP para JOSM. Si la subida a Mapillary está configurada, el servidor envía en lote las fotos ya revisadas a la cuenta `ac3colombia`. También recibe notas de voz, con su propio consentimiento, y la traza GPX permanente que Calle Completa sube al terminar un mapatón. No escribe en OpenStreetMap.

Licencia del código: GPL-3.0. Véase `LICENSE`.

Este repositorio recibe la traza GPX del mapatón, publica un reporte de coordinación con mapa y ofrece estadísticas personales de mapeo de Calle Completa. Los bocetos con IA se tratarán más adelante igual que las demás imágenes de IA, siempre etiquetados «aproximado, no calcar». El análisis de fotos ya difuminadas y los informes de error siguen sin implementarse.

## Instalación local

Requisitos: Python 3.12, `ffmpeg`/`ffprobe` para validar y limpiar audios, y `age` si va a crear respaldos.

```bash
python3.12 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python scripts/descargar_modelos.py --destino modelos
cp .env.example .env
```

Complete `.env`. `MAX_GB` tiene valor por defecto 20. `VERSION` es obligatorio.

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
# Complete las variables. `MAX_GB` puede quedar en 20.
docker compose up --build
```

Hay tres servicios que comparten el volumen `datos`: `web`, `retencion` y `mapillary`. Un fallo del trabajo diario o del lote de Mapillary no tumba la API. El servicio `mapillary` no sube nada mientras falten las variables de la cuenta.

El puerto publicado es `127.0.0.1:8000`. El servicio solo escucha en la máquina local. El acceso público es únicamente a través del túnel. No publique `8000` en todas las interfaces.

## Variables

| Variable | Uso |
| --- | --- |
| `VERSION` | Versión del servicio y del User-Agent `CalleCompletaReceptor/<version>`. |
| `MAX_FOTO_KB` | Tope del JPEG. Por defecto 600. |
| `MAX_FOTOS_DIA` | Tope de fotos aceptadas por usuario y por día. Por defecto 300. El día se corta en America/Bogota. |
| `MAX_AUDIO_KB` | Tope del archivo de audio. Por defecto 500. |
| `MAX_AUDIO_SEGUNDOS` | Tope de duración real, medida al decodificar. Por defecto 60. |
| `MAX_AUDIOS_DIA` | Tope de audios aceptados por usuario y por día. Por defecto 1000. El día se corta en America/Bogota. |
| `AUDIO_MODO` | `guardar` (valor por defecto), `solo_texto` o `POR_DECIDIR`. `guardar` conserva el audio ya sin metadatos y también guarda la transcripción; si la transcripción falla, conserva el audio con texto vacío. `solo_texto` transcribe en el servidor, guarda el texto y borra el audio en la misma operación. Si la transcripción falla en `solo_texto`, no queda ni audio ni fila. `POR_DECIDIR` sigue siendo una opción explícita: el servicio rechaza las subidas de audio. |
| `MAX_TRAZA_KB` | Tope del archivo GPX. Provisional 2048. POR_DECIDIR. |
| `MAX_TRAZA_PUNTOS` | Tope de puntos de pista o de ruta en una traza. Provisional 50000. POR_DECIDIR. |
| `MAX_TRAZAS_DIA` | Tope de trazas aceptadas por usuario y por día. Provisional 20. El día se corta en America/Bogota. POR_DECIDIR. |
| `MAX_GB` | Tope de disco de la base, de las fotos difuminadas, de los audios guardados y de las trazas. Por defecto 20. Si se supera, la subida se rechaza y no se borra nada antiguo. |
| `USUARIOS_PERMITIDOS` | Ids OSM separados por coma. Si está vacía y `MODO_ABIERTO` no es verdadero, el servicio no arranca. |
| `MODO_ABIERTO` | Por defecto `false`. Con `true` y la lista vacía, cualquier usuario OSM autenticado puede usar la API. |
| `DIAS_TRAS_PROCESADO` | Días hasta borrar un ítem marcado como procesado. Hoy 30. |
| `RETENCION_MAXIMA_DIAS` | Días hasta borrar fotos, audios y trazas que nadie procesó. Hoy 180: las fotos que no se usan se borran de este servidor a los 180 días. Sustituye a `RETENCION_FOTOS_DIAS` y `RETENCION_AUDIOS_DIAS`. Si esas variables siguen en el entorno, el servicio arranca, las ignora y deja un aviso en el log. |
| `SUPRESION_MODO` | `inmediata` (valor por defecto) borra al momento los datos de quien pide `DELETE /v1/mis-datos`. `procesado` los marca con motivo `solicitud_titular` y los borra después de `DIAS_SUPRESION`. |
| `DIAS_SUPRESION` | Días hasta borrar una solicitud del titular en modo `procesado`. Provisional 30. Es distinto de `DIAS_TRAS_PROCESADO`. |
| `LIMITE_IP_POR_MINUTO` | Límite por IP en `/v1` y en el acceso de coordinación. Provisional 60 por minuto. POR_DECIDIR. |
| `PROXIES_DE_CONFIANZA` | IPs o redes del proxy de confianza, separadas por coma. Solo si la petición llega desde una de ellas se toma la IP del cliente de `CF-Connecting-IP` o del último salto válido de `X-Forwarded-For`. Vacío: esas cabeceras se ignoran. |
| `OSM_API_BASE` | API para validar el token y para descargar, en solo lectura, los changesets públicos. Por defecto `https://api.openstreetmap.org`. |
| `OSM_OAUTH_BASE` | Base de OAuth. Por defecto `https://www.openstreetmap.org`. |
| `OSM_OAUTH_CLIENT_ID` | App OAuth de coordinación. Vacío en el ejemplo. |
| `OSM_OAUTH_CLIENT_SECRET` | Secreto de esa app. Solo en el entorno. |
| `OSM_OAUTH_REDIRECT_URI` | URL de retorno. |
| `COORDINADORES` | Ids OSM autorizados a `/coordinacion` cuando `COORDINACION_ABIERTA` es `false`. Una lista vacía no abre la coordinación. |
| `COORDINACION_ABIERTA` | Por defecto `false`. Con `true`, cualquier usuario OSM autenticado con OAuth y `read_prefs` puede entrar a `/coordinacion`, aunque su id no esté en `COORDINADORES`. Producción permanece cerrada hasta que el entorno en vivo lo habilite. |
| `SESION_COORD_SECRETO` | Firma de la cookie de sesión. |
| `COOKIE_COORD_SEGURA` | Por defecto `true`. La cookie de coordinación lleva `Secure` y caduca a las 8 horas. En pruebas locales por HTTP puede ponerse `false`. |
| `RESPALDO_CONSERVAR` | Cuántas copias cifradas se conservan. Por defecto 7. Al respaldar se borran las más viejas. Un dato borrado sigue en las copias hasta esa rotación. El tiempo real hasta que desaparece del todo es `RESPALDO_CONSERVAR` por el intervalo entre copias. |
| `RUTA_DATOS` | Raíz del volumen. Por defecto `/datos`. |
| `RESPALDO_DESTINO` | Directorio de copias. |
| `RESPALDO_CLAVE` | Identidad age (`AGE-SECRET-KEY-...`) o destinatario `age1...`. Nunca se registra. |
| `TEXTO_ACEPTACION_VERSION` | Versión vigente del texto. El texto de aceptación que muestra la aplicación no está en este repositorio. |
| `MODELOS_DIR` | Directorio de modelos ya verificados. |
| `MAPILLARY_USUARIO` | Cuenta de Mapillary. Vacío por defecto. Con el token, enciende la subida. La cuenta prevista es `ac3colombia`. |
| `MAPILLARY_TOKEN` | Token de acceso de usuario de Mapillary. Vacío por defecto. Solo en el entorno del servidor. Nunca se registra. Sin este valor y sin `MAPILLARY_USUARIO`, la subida permanece apagada. |
| `MAPILLARY_ORGANIZACION` | Id opcional de organización. Vacío: la subida va a la cuenta de usuario. |
| `TEMPORALES_HABILITADO` | Por defecto `false`. Con `false`, las rutas nuevas responden 404 y no aparecen en las páginas. |
| `TEMPORALES_TIPOS` | Pares `clave:Nombre visible` separados por coma. Valor por defecto, aprobado: `escombros:Escombros,refugio_temporal:Refugio temporal,punto_acopio:Punto de acopio,pmu:PMU,punto_agua:Punto de agua,salud_temporal:Atención de salud temporal,cierre_via:Cierre de vía`. Claves en minúsculas, sin espacios. Vacía con el módulo encendido: el servicio no arranca. |
| `TEMPORALES_QUIEN_ENVIA` | `coordinadores` (valor por defecto) o `permitidos`. `permitidos` son los ids de `USUARIOS_PERMITIDOS`. Nunca cualquier usuario: `permitidos` con `MODO_ABIERTO=true` no arranca. |
| `TEMPORALES_DIAS_VIGENCIA` | Días que un punto sigue público después de la última verificación. Por defecto 14. |
| `TEMPORALES_DIAS_TRAS_CIERRE` | Días entre el cierre de la emergencia y el borrado de sus puntos y fotos. Por defecto 30. |
| `TEMPORALES_TIPOS_POSICION_APROXIMADA` | Tipos cuya posición pública se redondea a 3 decimales. Por defecto `refugio_temporal`. |
| `TEMPORALES_PUBLICAR_FOTOS` | Por defecto `false`. Con `false` no existe la foto pública y el GeoJSON no lleva `foto`. |
| `MAX_TEMPORALES_DIA` | Tope de puntos por usuario y por día. Por defecto 200. |
| `MAX_TEMPORALES_PUBLICOS` | Tope de puntos en el GeoJSON de una emergencia. Por defecto 2000. Se muestran los verificados más recientemente. |

## API

`GET /` es una página pública en español que explica el servicio, sin autenticación ni datos personales. Si el navegador pide HTML, los errores de las páginas públicas y de coordinación usan la misma marca. Las rutas `/v1` y `/salud` siguen respondiendo en JSON. `GET /salud` no pide autenticación. Devuelve estado y espacio usado. No incluye datos personales. Las páginas públicas y de coordinación usan la tipografía Poppins y los colores de la guía de marca de AC3, servidos desde este mismo origen.

`GET /banned_versions.txt` es texto plano público, sin autenticación. Es el equivalente de `https://streetcomplete.app/banned_versions.txt` para Calle Completa. Hoy el archivo está vacío: no hay versiones bloqueadas. La app, en la rama `calle-completa`, parte el cuerpo por líneas y cada línea por tabulador. Bloquea la subida solo si el primer campo es exactamente su `USER_AGENT`, hoy `CalleCompleta 65.0` (`CalleCompleta` + espacio + `VERSION_NAME`). Un segundo campo, si existe, es el motivo. Cada línea se compara tal cual: una línea bloquea solo si su primer campo es ese `USER_AGENT`. El cuerpo es solo ese texto plano. Más adelante basta con apuntar la app a esta URL.

Las rutas `/v1/*` piden `Authorization: Bearer <token OSM>`, salvo `GET /v1/estadisticas`, que es pública y se consulta por `user_id`. `GET /statistics/?user_id=` también es pública. La app envía el token de OpenStreetMap de la persona. Ese token puede editar. El servidor solo lo usa para consultar la identidad con `GET {OSM_API_BASE}/api/0.6/user/details.json` y el User-Agent indicado. No lo guarda y no lo registra en los logs. En memoria queda el hash del token, el id y el nombre de usuario durante 10 minutos. La wiki de OSM indica que `user/details` pide el permiso `read_prefs`.

- `POST /v1/aceptaciones` con `{version_texto, version_app}` y, si corresponde, `autoriza_audio`. Guarda id OSM, nombre de usuario, fecha UTC y ambas versiones. Un usuario puede tener varias aceptaciones. Si `version_texto` no es la vigente, se rechaza. Las filas anteriores a este campo quedan con `autoriza_audio` falso: siguen valiendo para fotos y no autorizan audios.
- `GET /v1/aceptaciones/mia` devuelve la aceptación más reciente, incluido `autoriza_audio`.
- `POST /v1/fotos` recibe JPEG y metadatos en `multipart/form-data`. Exige aceptación vigente y no revocada, y `autoriza_guardar` verdadero. El original solo existe en cuarentena. Si el difuminado falla, se borra todo lo de esa subida.
- `POST /v1/audios` recibe el archivo y metadatos en `multipart/form-data`. Con el valor por defecto `AUDIO_MODO=guardar` conserva el audio y guarda la transcripción; si la transcripción falla, conserva el audio con texto vacío. Exige aceptación vigente, no revocada y con `autoriza_audio` verdadero; si falta, 403. También exige `autoriza_guardar` verdadero. Solo acepta Ogg Opus o MP4 AAC, comprobado por el contenido y no por el nombre. El original solo existe en cuarentena. Se miden tamaño y duración real, se quitan metadatos del contenedor y se borra el temporal.
- `POST /v1/trazas` recibe un archivo GPX en `multipart/form-data`. Exige aceptación vigente y no revocada, y `autoriza_guardar` verdadero. El usuario se identifica con el token OSM; la traza queda a nombre de ese usuario. Solo acepta GPX 1.0 o 1.1 con al menos un punto de pista o de ruta, comprobado por el contenido. El original solo existe en cuarentena. Se guarda una copia sin metadatos personales (autor, nombre, descripción) y se devuelve el id. No hace falta `autoriza_audio`.
- `DELETE /v1/fotos/{id}` borra la foto del dueño. Otro usuario recibe 404.
- `DELETE /v1/audios/{id}` borra el audio o la transcripción del dueño. Otro usuario recibe 404.
- `DELETE /v1/trazas/{id}` borra la traza del dueño. Otro usuario recibe 404.
- `GET /statistics/?user_id=<id OSM>` es la ruta que ya llama la aplicación. También responde `GET /statistics?user_id=<id OSM>`. Es pública, no pide token y acepta el User-Agent de Calle Completa (`CalleCompleta` más la versión). No exige el User-Agent de StreetComplete. El JSON trae los mismos campos que lee el cliente actual: `questTypes`, `countries`, `countryRanks`, `rank`, `currentWeekRank`, `currentWeekQuestTypes`, `currentWeekCountries`, `currentWeekCountryRanks`, `daysActive`, `activeDatesRange`, `activeDates`, `lastUpdate` e `isAnalyzing`.
- `GET /v1/estadisticas?user_id=<id OSM>` es pública. Devuelve el resumen de mapeo de esa persona, con campos propios además de algunos alias. No pide token. Parámetros opcionales: `desde` y `hasta` en `AAAA-MM-DD`, o `dias` (1 a 3650). No mezcle `dias` con las fechas. Sin filtro, el rango es todo el historial descargado.
- `GET /v1/estadisticas/mia` pide `Authorization: Bearer <token OSM>` y devuelve el mismo resumen para quien llama.
- `POST /v1/temporales` recibe un punto temporal en `multipart/form-data` cuando `TEMPORALES_HABILITADO` es verdadero. Identifica con el token OSM, igual que `/v1/fotos`, y aplica `TEMPORALES_QUIEN_ENVIA`. Sin emergencia abierta responde 409. El tipo debe estar en `TEMPORALES_TIPOS`. Con foto exige aceptación vigente y `autoriza_guardar`, pasa por cuarentena, quita metadatos y difumina igual que las fotos. Si el difuminado falla, no guarda ni la foto ni el punto. El punto queda `pendiente`. Responde 201 con `id_publico` y `estado`.
- `GET /temporales/{clave}.geojson` es público. Devuelve los puntos publicados y vigentes de una emergencia abierta. Una emergencia cerrada responde un FeatureCollection vacío con `cerrada: true`. Clave desconocida o módulo apagado: 404.
- `DELETE /v1/mis-datos` aplica `SUPRESION_MODO`, revoca las aceptaciones y responde con la fecha exacta de borrado. En `inmediata` borra fotos, audios, transcripciones y trazas al momento. En `procesado` marca todo lo de esa persona con motivo `solicitud_titular` y lo borra después de `DIAS_SUPRESION`. En ambos modos borra al momento los puntos temporales y las fotos de esa persona. En ambos modos de fotos, audios y trazas, desde ese momento esos ítems no aparecen en la lista, la vista, el ZIP ni ninguna exportación, y no se pueden deshacer. Las filas de aceptación se conservan, revocadas.

Campos de la subida de foto: `archivo`, `lat`, `lon`, `fecha`, `tipo_pregunta`, `tipo_objeto`, `id_objeto`, `respuesta`, `autoriza_guardar`, y `direccion_camara` opcional.

Campos de la subida de audio: `archivo`, `lat`, `lon`, `fecha`, `autoriza_guardar`, y `tipo_objeto` e `id_objeto` opcionales (juntos si se envían).

Campos de la subida de traza: `archivo` y `autoriza_guardar`. `fecha` es opcional; si falta, se toma la del primer punto con hora o la fecha de guardado.

Campos de la subida de punto temporal: `tipo`, `lat`, `lon`, `fecha_observacion`, `nota` opcional, `foto` opcional y `autoriza_guardar` si hay foto.

Campos de `GET /statistics/?user_id=`: los del cliente de estadísticas de Calle Completa. `questTypes` y `currentWeekQuestTypes` suman `changes_count` por `CalleCompleta:quest_type`. `countries` y `currentWeekCountries` suman `changes_count` por país, a partir del centro del rectángulo del changeset. `daysActive` cuenta días con al menos un changeset. `activeDates` son las fechas de los últimos 100 días y `activeDatesRange` es 100. `lastUpdate` es la hora UTC de la última actualización, en ISO-8601 con desplazamiento. `isAnalyzing` es `false` cuando hay un resumen. `rank` y `currentWeekRank` valen `-1`, y `countryRanks` y `currentWeekCountryRanks` van vacíos: este servicio no calcula ranking.

Campos de `GET /v1/estadisticas` y `GET /v1/estadisticas/mia`: `user_id`, `changesets`, `changes` (también `changes_count`), `created_count`, `modified_count`, `deleted_count`, `quest_types` (también `questTypes`: tipo de pregunta → suma de `changes_count`), `rango` (`desde`, `hasta`, `dias`, `primera`, `ultima`), `days_active` (también `daysActive`), `active_dates` (también `activeDates`), `activeDatesRange`, `current_week_quest_types` (también `currentWeekQuestTypes`), `current_week_changesets`, `current_week_changes`, `lastUpdate`, `isAnalyzing`, `truncado`, `desde_cache` y `aviso`. Esta ruta se conserva para consultas propias. La aplicación no la necesita.

Un changeset entra en estas estadísticas, y en el reporte, si `created_by` empieza por `CalleCompleta`, si `hashtags` contiene `CalleCompleta`, o si trae `CalleCompleta:quest_type`. El servidor pide `GET {OSM_API_BASE}/api/0.6/changesets.json?user=<id>` y pagina de a 100, con tope de 40 páginas por usuario. Guarda el historial 15 minutos. No descarga el contenido de cada changeset para este resumen. No llama al servicio alojado de StreetComplete.

La aplicación, cuando vuelva a encender las estadísticas, puede seguir llamando `GET /statistics/?user_id=<id OSM>`. Solo cambia el dominio: el de este servidor en lugar de `streetcomplete.app`. No hace falta cambiar la ruta, la consulta ni el analizador JSON. Este cambio no modifica el repositorio de la aplicación.

Códigos: 400 datos inválidos, 401 sin token o token rechazado, 403 usuario no permitido, sin aceptación vigente o sin `autoriza_audio`, 404 foto, audio, traza inexistente o ajena, o usuario OSM público inexistente en las estadísticas, 413 archivo demasiado grande, 429 límite por IP o tope diario, 503 `AUDIO_MODO` en `POR_DECIDIR`, 507 tope `MAX_GB`.

## Coordinación

`/coordinacion/ayuda` explica en español la pantalla de coordinación: el id OSM de la sesión, los filtros de fecha, latitud, longitud y estado, las fotos, los audios, las trazas, el estado procesado, la revisión del difuminado, el ZIP para JOSM, el lote de Mapillary y el reporte. No pide sesión. Las páginas de coordinación muestran un enlace visible a esa ayuda.

`/estadisticas` entra con el mismo OAuth 2 de OSM y el mismo URI de retorno `/coordinacion/retorno`. Cualquier cuenta OSM puede ver ahí su propio resumen. No hace falta estar en `COORDINADORES`. Un coordinador que ya entró a `/coordinacion` también puede abrir `/estadisticas` y ve sus propias cifras, no las de otra persona. El reporte del mapatón sigue exigiendo sesión de coordinación.

`/coordinacion` entra con OAuth 2 de OSM y el permiso `read_prefs`. El servicio no inicia ese acceso si faltan `OSM_OAUTH_CLIENT_ID` o `OSM_OAUTH_REDIRECT_URI`. Con `COORDINACION_ABIERTA=false` (valor por defecto) comprueba que el id esté en `COORDINADORES`; una lista vacía no abre la coordinación. Con `COORDINACION_ABIERTA=true`, cualquier usuario OSM autenticado puede entrar aunque su id no esté en esa lista. La página muestra el id numérico OSM. La cookie guarda un identificador opaco, lleva `Secure` salvo en pruebas locales, y caduca a las 8 horas. El token de OSM no se guarda en la sesión. Si el proceso reinicia, hay que volver a entrar. Salir y las marcas de procesado son `POST` con un token anti-CSRF.

Cada foto y cada audio está `pendiente` o `procesado`. Procesado significa que un coordinador ya lo vio o lo oyó, lo usó para terminar el mapa y ya no lo necesita. Abrir la foto o reproducir el audio no cambia el estado. Una traza también queda `pendiente` al guardarse. La lista de coordinación muestra que la traza existe y permite descargar el GPX.

`/coordinacion/reporte` usa la misma sesión que `/coordinacion` y solo la ve un coordinador ya ingresado. El período del mapatón es el rango de fechas que se elige en la página. El mapa de fondo usa teselas de OpenStreetMap, con atribución visible y sin clave de API. Encima van las trazas, las fotos difuminadas y los audios. Abrir una foto o un audio desde el mapa no cambia el estado pendiente o procesado. El área mapeada es aproximada: el rectángulo que cubre las trazas, las fotos y los audios de ese período. La traza pertenece al usuario OSM que la subió.

Un changeset cuenta como Calle Completa si `created_by` empieza por `CalleCompleta`, si `hashtags` contiene `CalleCompleta`, o si trae `CalleCompleta:quest_type`. El servidor descarga esos changesets públicos con GET. El reporte del mapatón y las estadísticas personales usan esas mismas marcas. No crea changesets, no los cierra y no escribe en OpenStreetMap. El resumen se guarda 15 minutos para no repetir la consulta en cada visita. Si OSM no responde, la página muestra el último resumen guardado y dice que la descarga no se pudo actualizar.

La página permite filtrar por fecha, por rectángulo y por estado, ver la foto difuminada, oír el audio o leer el texto, ver que una traza existe y descargarla, y descargar un ZIP para JOSM. En la foto, el coordinador responde «¿El difuminado quedó bien?». Si responde que no, la imagen se borra al momento y la fila queda procesada con motivo `difuminado_deficiente`, sin imagen. «Terminé de usar» marca el ítem como procesado. Mientras no se haya borrado, «Deshacer» lo devuelve a pendiente, salvo si el motivo es `solicitud_titular` o `difuminado_deficiente`. La lista muestra el estado y permite marcar como procesadas las seleccionadas: audios, y fotos cuya respuesta de difuminado ya está dada. «Marcar como procesado todo lo de este usuario» usa el motivo `solicitud_titular`. El ZIP lleva las fotos difuminadas, la posición y la dirección en el EXIF de una copia, `fotos.txt` y `audios.txt`. No incluye archivos de audio, originales ni tokens. Cada acceso queda en la bitácora, sin nombre de usuario.

Una foto cuenta como revisada cuando el coordinador aceptó el difuminado (`difuminado_ok = 1`) y la marcó con «Terminé de usar» (`motivo_procesado = uso_terminado`), y el archivo sigue en disco. Las pendientes, las de difuminado deficiente y las de solicitud del titular no se suben. `publicada_en` se escribe solo después de una subida correcta a Mapillary. Si la subida falla, la foto sigue sin publicar y se puede reintentar.

La subida es un lote, no una foto suelta. El horario por defecto es el domingo siguiente a la revisión, en America/Bogota. Si la revisión fue un domingo, espera al domingo siguiente. El servicio `mapillary` de Compose revisa cada hora. Si el domingo se pierde, la siguiente pasada sube lo que ya venció. El botón «Subir lote revisado a Mapillary» sube ahora el lote revisado, sin esperar al domingo. La subida permanece apagada mientras `MAPILLARY_USUARIO` o `MAPILLARY_TOKEN` estén vacíos.

El cargador oficial de línea de comandos de Mapillary no se usa en este servidor: guarda el token en un archivo de configuración y aplica recortes propios que no dejan un resultado por foto. El servidor usa la API de subida documentada: arma un ZIP de cada secuencia, lo envía a `https://rupload.facebook.com/mapillary_public_uploads` y cierra con `POST https://graph.mapillary.com/finish_upload`. La copia que se sube lleva GPS y hora de captura. El JPEG guardado sigue sin EXIF de posición. El correo de contacto de la cuenta es `contacto@ac3.org.co`. Ese dato no es una variable del servidor.

El registro de la aplicación OAuth en OSM sigue POR_DECIDIR. Este servicio no crea esa aplicación.

## Emergencias y puntos temporales

AC3 abre la emergencia y AC3 la cierra. Este módulo no escribe en OpenStreetMap, no crea notas y no propone etiquetas. Los tipos salen solo de `TEMPORALES_TIPOS`. Los edificios destruidos se mapean en OSM fuera de este servidor y no se reciben aquí.

Para abrir: un id de `COORDINADORES` entra a `/coordinacion` y abre `/coordinacion/temporales`. `COORDINACION_ABIERTA=true` no da acceso a estas páginas. El formulario pide nombre y clave. Solo puede haber una emergencia abierta. La clave queda en la URL pública.

Los puntos llegan por `POST /v1/temporales` o por `/coordinacion/temporales/nuevo`, usable desde el teléfono. El coordinador filtra por estado y tipo, corrige la nota antes de publicar, publica con las casillas de revisión, pulsa «Sigue ahí» o «Retirar». Un punto vencido se muestra como vencido.

Para cerrar: en la misma página se escribe la clave. Desde entonces no se aceptan envíos, el GeoJSON público queda vacío y la página muestra la fecha de borrado. Antes de ese borrado se puede descargar un archivo GeoJSON con los mismos campos públicos.

### Conectar uMap

1. En uMap, crear un mapa y añadir una capa.
2. En esa capa, elegir datos remotos.
3. Pegar la URL `https://<servidor>/temporales/<clave>.geojson`.
4. Formato: GeoJSON.
5. Plantilla de ventana emergente:

```
{nombre_tipo}
{nota}
Verificado: {verificado}
Vigente hasta: {caduca}
```

Sin verificar en una instancia real de uMap, y por tanto no comprobado aquí: el intervalo de actualización de la capa remota, el tamaño máximo que uMap acepta, y si hace falta activar su opción de proxy.

## Difuminado

`difuminar(ruta_entrada, ruta_salida)` devuelve cuántas caras, placas y regiones en total se difuminaron. Corre en CPU con ONNX Runtime.

- Caras: YuNet `face_detection_yunet_2023mar.onnx`, licencia MIT.
- Placas: `tinylens/license-plate-detector-small`, `onnx/model_quantized.onnx` int8, licencia Apache-2.0.

Los hashes están en `modelos/manifiesto.json`. Los avisos de licencia están en `licencias/`.

Para medir el difuminado sobre fotos locales, sin red y sin modificar los originales:

```bash
python herramientas/probar_difuminado.py procesar --entrada /ruta/fotos --salida /ruta/resultado
python herramientas/probar_difuminado.py resumen --salida /ruta/resultado --anotaciones /ruta/anotaciones.csv
```

Las carpetas de entrada y de salida deben estar fuera del repositorio. Los modelos tienen que estar ya descargados (`MODELOS_DIR`).

Límites conocidos:

- Una foto sin caras ni placas puede guardarse con cero regiones si el detector terminó sin error.
- YuNet puede fallar con caras muy grandes, de perfil, tapadas o muy pequeñas. El módulo reescala la imagen y también recorre mosaicos.
- El detector de placas aplasta la entrada a 640×640. Las placas pequeñas o lejanas se pierden a menudo. Por eso las fotos grandes se parten en mosaicos con solape.
- No hay una medición propia con un conjunto amplio de placas colombianas. Las cinco fotos de `ejemplos/` solo comprueban que en cada una se detecta al menos una región.
- El difuminado automático no sustituye la revisión de un coordinador.
- `opencv-python-headless` incluye FFmpeg bajo LGPL-2.1. No se modifica esa biblioteca. Hay que conservar sus avisos.

## Transcripción de notas de voz

En `guardar` y en `solo_texto` el servidor transcribe con un modelo local y gratuito que corre en CPU: **Systran/faster-whisper-tiny**, conversión CTranslate2 de Whisper tiny, 39 millones de parámetros, licencia MIT. Los cuatro archivos (`config.json`, `model.bin`, `tokenizer.json`, `vocabulary.txt`) suman 78 203 619 bytes, unos 75 MiB. Se eligió porque es pequeño, multilingüe (incluye español), no pide GPU ni un servicio de pago, y la licencia MIT puede convivir con este repositorio GPL-3.0. La inferencia usa `faster-whisper` (también MIT) en CPU con cuantización int8. El audio se decodifica antes con FFmpeg. Whisper tiny es el modelo más rápido y el menos preciso de esa familia: el texto sirve para revisar el trabajo de campo, no como transcripción certificada. En `guardar`, si la transcripción falla, el audio se conserva con texto vacío.

Los archivos se descargan en la construcción de la imagen o con `scripts/descargar_modelos.py`, nunca durante una petición. El script comprueba tamaño y SHA-256.

## Retención

El servicio `retencion` borra cada día los ítems procesados vencidos, lo pendiente más viejo que `RETENCION_MAXIMA_DIAS` y las solicitudes vencidas. Borra el archivo, la fila y, en los audios, el texto. Las trazas usan las mismas ventanas que las fotos y los audios. Si falta el archivo, borra la fila y sigue. También borra cuarentena huérfana de más de 1 hora y reconcilia disco y base. El log solo lleva conteos, sin ids de usuario.

Lo que nadie procesa se borra a los `RETENCION_MAXIMA_DIAS` días, hoy 180. Un ítem procesado se borra a los `DIAS_TRAS_PROCESADO` días de la marca, hoy 30. Una solicitud del titular en modo `procesado` se borra a los `DIAS_SUPRESION` días.

La misma pasada borra los puntos y las fotos de una emergencia cerrada a los `TEMPORALES_DIAS_TRAS_CIERRE` días y después la fila de la emergencia. Borra los puntos retirados a los `DIAS_TRAS_PROCESADO` días. Ningún punto temporal vive más de `RETENCION_MAXIMA_DIAS` desde `guardado_en`, aunque la emergencia siga abierta. El log solo lleva conteos.

## Respaldo y restauración

`scripts/respaldo.sh` copia solo las aceptaciones a `RESPALDO_DESTINO` y las cifra con `age` y `RESPALDO_CLAVE`. No incluye fotos, audios, transcripciones, trazas, bitácora ni cuarentena. No escribe la clave en la salida. Conserva solo las `RESPALDO_CONSERVAR` copias más recientes (7 si no se indica otra cifra). La rotación no cambia. Un dato ya borrado sigue en las copias hasta que esas copias rotan. El tiempo real hasta que desaparece del todo es `RESPALDO_CONSERVAR` por el intervalo entre copias. El destino del respaldo y la custodia de `RESPALDO_CLAVE` siguen POR_DECIDIR.

Restauración:

1. Descifrar: `age --decrypt -i identidad.txt -o respaldo.tar respaldo-….tar.age`. Si `RESPALDO_CLAVE` es la identidad `AGE-SECRET-KEY-...`, esa misma identidad descifra. Si es un destinatario `age1...`, use el archivo de identidad correspondiente, guardado fuera del repositorio.
2. Parar `web` y `retencion`.
3. Restaurar solo la tabla `aceptaciones` desde `receptor.sqlite` del archivo. Las fotos, los audios y las trazas no están en el respaldo.
4. Arrancar de nuevo.
5. Comprobar `GET /salud`.

La clave de respaldo no va en el repositorio.

## Pruebas

Las pruebas usan una API falsa de OSM y un subidor falso de Mapillary. No usan tokens reales, no inician sesión en Mapillary y no llaman a la API real de OpenStreetMap, tampoco para changesets. Antes de correrlas, descargue los modelos:

```bash
python scripts/descargar_modelos.py --destino modelos
pytest
```

La procedencia y la licencia de las cinco imágenes están en `ejemplos/LICENCIAS.md`.

## Privacidad

Véase `PRIVACIDAD.md`. Ese archivo es el aviso vigente del servicio. El texto de aceptación que ve quien usa la aplicación no está en este repositorio: el servicio solo compara `TEXTO_ACEPTACION_VERSION`. Quien quiera borrar sus fotos puede escribir a contacto@ac3.org.co; ese canal es adicional a `DELETE /v1/mis-datos`. Si la subida a Mapillary está configurada, este servidor envía en lote las fotos ya revisadas. No envía fotos a Panoramax ni a Wikimedia Commons. AC3 puede enviar las que hayan pasado una revisión básica. Lo que nadie usa se borra a los 180 días. Lo procesado se borra a los 30 días.
