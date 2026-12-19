# Privacidad de calle-completa-receptor

Este aviso describe qué hace el servicio hoy. El texto legal definitivo de la aceptación, el responsable del tratamiento y el canal para ejercer derechos siguen POR_DECIDIR. No sustituye ese texto.

## Qué se guarda

Cuando una persona acepta el texto vigente, el servicio guarda:

- el id numérico de OpenStreetMap
- el nombre de usuario de OpenStreetMap
- la fecha y hora UTC de la aceptación
- `version_texto` y `version_app`
- si la aceptación está revocada
- si `autoriza_audio` es verdadero. Ese consentimiento es aparte: sin él no se aceptan notas de voz. Las aceptaciones anteriores a este campo quedan con el valor falso.

Cuando se acepta una foto, el servicio guarda solo el JPEG ya difuminado y, en la base:

- id de la foto
- id y nombre de usuario OSM
- latitud, longitud y dirección de cámara si vino
- fecha, tipo de pregunta, tipo e id de objeto OSM, respuesta elegida
- cuántas regiones se difuminaron
- fecha de guardado

Cuando se acepta una nota de voz, el servicio guarda en la base el id, el id y el nombre de usuario OSM, latitud, longitud, fecha, tipo e id de objeto OSM si vinieron, formato, duración y fecha de guardado. Según `AUDIO_MODO`:

- `guardar` conserva el audio ya sin metadatos del contenedor.
- `solo_texto` guarda solo el texto transcrito en el servidor y borra el audio en la misma operación.
- `POR_DECIDIR` es el valor por defecto: el servicio rechaza la subida y no guarda nada.

La bitácora de coordinación guarda la fecha, el id OSM del coordinador, la acción, el id afectado y los filtros usados. No guarda el nombre de usuario.

## Token de OpenStreetMap

La app Calle Completa envía al servidor el token de OpenStreetMap de la persona. Ese token puede editar datos en OpenStreetMap. El servidor solo lo usa para consultar la identidad: el id numérico y el nombre de usuario. No lo guarda y no lo registra en los logs. Tampoco escribe en OpenStreetMap.

## Qué no se guarda

- El token de OpenStreetMap no se escribe en disco, ni en la base, ni en los logs. El servidor no lo guarda y no lo registra.
- El original de la foto no se conserva. Solo existe en cuarentena mientras dura la subida, y esa carpeta no se publica.
- Si el difuminado falla, se borra el original, la salida a medias y no se crea la fila de la foto.
- El original del audio no se conserva. Solo existe en cuarentena mientras dura la subida.
- Si `AUDIO_MODO` es `solo_texto` y la transcripción falla, no queda el audio, ni el texto, ni la fila.
- El servicio no crea notas, changesets ni etiquetas en OpenStreetMap.

La caché de identidad vive solo en memoria, 10 minutos, con el hash del token. Al reiniciar el proceso, la caché se vacía.

## Para qué

Las fotos difuminadas y las notas de voz sirven para revisar el trabajo de campo de Calle Completa. Si un coordinador lo pide, el ZIP de JOSM lleva las fotos y, en `audios.txt`, el texto de cada nota. No lleva los archivos de audio. La aceptación deja constancia de que la persona autorizó el guardado de fotos. El audio pide además `autoriza_audio`.

## Cuánto tiempo

`RETENCION_FOTOS_DIAS` tiene un valor provisional de 365 días. Ese plazo sigue POR_DECIDIR. Pasado el plazo, el trabajo diario borra la foto y su archivo.

`RETENCION_AUDIOS_DIAS` tiene un valor provisional de 90 días. Ese plazo sigue POR_DECIDIR. Pasado el plazo, el trabajo diario borra el audio, el texto y la fila.

Los respaldos cifran la base, las fotos difuminadas y los audios guardados. Una foto, un audio o un dato borrado puede seguir en copias anteriores hasta que esas copias se rotan. `RESPALDO_CONSERVAR` indica cuántas copias se guardan; el valor de ejemplo es 7. Al crear un respaldo nuevo, `scripts/respaldo.sh` borra las copias que sobran.

Cuánto tiempo se conserva la bitácora de auditoría sigue POR_DECIDIR. `DELETE /v1/mis-datos` no borra esa bitácora, porque registra actos de coordinadores.

## Quién puede verlo

- La persona autenticada puede ver su propia aceptación y borrar sus fotos y sus audios.
- Un coordinador cuyo id OSM esté en `COORDINADORES` puede ver las fotos difuminadas, oír un audio guardado o leer su texto, y ver el id numérico OSM. No ve un original de foto, porque el original ya no existe.
- `GET /salud` es público y no muestra datos personales.

La lista inicial de coordinadores sigue POR_DECIDIR.

## Cómo pedir el borrado

La persona autenticada puede usar `DELETE /v1/mis-datos`. Eso borra sus fotos, sus audios y sus archivos, y marca sus aceptaciones como revocadas. Después no puede subir fotos ni audios hasta registrar otra vez una aceptación vigente y no revocada. También puede borrar un audio propio con `DELETE /v1/audios/{id}`.

Un coordinador puede hacer el mismo borrado para atender una solicitud. En Colombia, la Ley 1581 de 2012 reconoce derechos de consulta y reclamo sobre datos personales. El canal concreto para ejercerlos, el responsable del tratamiento y el texto de la aceptación siguen POR_DECIDIR.

## Difuminado

Antes de guardar, el servicio difumina caras y placas detectadas. La detección no es perfecta. Una región no detectada puede quedar visible. Por eso un coordinador puede revisar y borrar.

## Notas de voz

El audio puede contener la voz de la persona y de quien esté cerca. Por eso pide un consentimiento aparte. En `guardar`, un coordinador puede oír el archivo ya sin metadatos del contenedor. En `solo_texto`, solo queda el texto. La transcripción usa un modelo local en CPU; el audio no se envía a un servicio externo.

`AUDIO_MODO` sigue en `POR_DECIDIR` hasta que se elija `guardar` o `solo_texto`. Mientras tanto el servicio no acepta audios.

## Puntos que siguen POR_DECIDIR

- Plazo definitivo de `RETENCION_FOTOS_DIAS`.
- Plazo definitivo de `RETENCION_AUDIOS_DIAS`.
- Valor definitivo de `AUDIO_MODO` (`guardar` o `solo_texto`).
- Topes definitivos de `MAX_AUDIO_KB`, `MAX_AUDIO_SEGUNDOS` y `MAX_AUDIOS_DIA`. Hoy los provisionales son 500, 60 y 1000.
- Valor definitivo de `MAX_GB`. Hoy el valor por defecto es 20.
- Número definitivo del límite por IP. Hoy el valor provisional es 60 peticiones por minuto.
- Texto legal de la aceptación, aviso de la Ley 1581, responsable del tratamiento y canal de derechos.
- Lista inicial de `COORDINADORES`.
- Registro de la aplicación OAuth de coordinación, URL pública y URI de retorno.
- Dónde se custodia `RESPALDO_CLAVE`. El cifrado del respaldo usa age.
- Tiempo de conservación de la bitácora de auditoría.
