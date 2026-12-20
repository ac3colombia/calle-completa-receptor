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
- estado pendiente o procesado: `procesado_en`, `procesado_por` y `motivo_procesado`
- si el coordinador respondió que el difuminado quedó bien (`difuminado_ok`)
- `publicada_en`, la fecha UTC en que la foto se subió a Mapillary. Queda vacía mientras la foto no se haya subido.

Cuando se acepta una nota de voz, el servicio guarda en la base el id, el id y el nombre de usuario OSM, latitud, longitud, fecha, tipo e id de objeto OSM si vinieron, formato, duración, fecha de guardado y el mismo estado pendiente o procesado. Según `AUDIO_MODO`:

- `guardar` es el valor por defecto: conserva el audio ya sin metadatos del contenedor y guarda también el texto transcrito. Si la transcripción falla, conserva el audio con texto vacío.
- `solo_texto` guarda solo el texto transcrito en el servidor y borra el audio en la misma operación.
- `POR_DECIDIR` sigue siendo una opción explícita: el servicio rechaza la subida y no guarda nada.

Cuando se acepta una traza GPX, el servicio guarda el archivo ya sin metadatos personales y, en la base:

- id de la traza
- id y nombre de usuario OSM
- número de puntos
- rectángulo que cubre la traza (latitud y longitud mínimas y máximas)
- fecha y versión GPX
- fecha de guardado
- el mismo estado pendiente o procesado

La traza pide la misma aceptación vigente y no revocada que las fotos, y `autoriza_guardar`. No pide `autoriza_audio`.

Procesado significa que un coordinador ya vio o oyó el ítem, lo usó para terminar el mapa y ya no lo necesita. Los motivos son `uso_terminado`, `solicitud_titular` y `difuminado_deficiente`.

La bitácora de coordinación guarda la fecha, el id OSM del coordinador, la acción, el id afectado y los filtros usados. No guarda el nombre de usuario. Entre las acciones quedan `marcar_procesado`, `deshacer_procesado`, `difuminado_deficiente`, `solicitud_titular`, `reporte_mapaton` y `subir_mapillary`.

Para el reporte del mapatón el servicio guarda un resumen de changesets públicos de OpenStreetMap: identificadores, conteos y, cuando la descarga del contenido funciona, el desglose por tipo de elemento. Ese resumen no incluye el token de nadie. La descarga es de solo lectura.

## Token de OpenStreetMap

La app Calle Completa envía al servidor el token de OpenStreetMap de la persona. Ese token puede editar datos en OpenStreetMap. El servidor solo lo usa para consultar la identidad: el id numérico y el nombre de usuario. No lo guarda y no lo registra en los logs. Tampoco escribe en OpenStreetMap.

## Qué no se guarda

- El token de OpenStreetMap no se escribe en disco, ni en la base, ni en los logs. El servidor no lo guarda y no lo registra.
- El original de la foto no se conserva. Solo existe en cuarentena mientras dura la subida, y esa carpeta no se publica.
- Si el difuminado falla, se borra el original, la salida a medias y no se crea la fila de la foto.
- El original del audio no se conserva. Solo existe en cuarentena mientras dura la subida.
- Si `AUDIO_MODO` es `solo_texto` y la transcripción falla, no queda el audio, ni el texto, ni la fila.
- El original de la traza GPX no se conserva. Solo existe en cuarentena mientras dura la subida. El archivo guardado no lleva autor, nombre ni descripción del GPX original.
- El servicio no crea notas, changesets ni etiquetas en OpenStreetMap.
- El token de Mapillary no se escribe en el repositorio, ni en la base, ni en los logs.

La caché de identidad vive solo en memoria, 10 minutos, con el hash del token. Al reiniciar el proceso, la caché se vacía.

## Para qué

Las fotos difuminadas y las notas de voz sirven para revisar el trabajo de campo de Calle Completa. La traza GPX sirve para saber por dónde se recorrió el mapatón. Si un coordinador lo pide, el ZIP de JOSM lleva las fotos y, en `audios.txt`, el texto de cada nota. No lleva los archivos de audio ni las trazas. Un coordinador puede ver que una traza existe y descargar el GPX. El reporte `/coordinacion/reporte` muestra el mapa, las trazas, las fotos, los audios, los conteos y el resumen de changesets. El área mapeada que muestra es aproximada. La aceptación deja constancia de que la persona autorizó el guardado de fotos. El audio pide además `autoriza_audio`. La traza pide `autoriza_guardar`.

Si `MAPILLARY_USUARIO` y `MAPILLARY_TOKEN` están configurados en el servidor, las fotos ya revisadas por un coordinador pueden subirse en lote a la cuenta de Mapillary `ac3colombia`. La revisión exige difuminado aceptado y la marca «Terminé de usar». El JPEG que permanece en este servidor sigue sin GPS en el EXIF. La copia que sale hacia Mapillary lleva la posición y la hora de captura. El token de Mapillary vive solo en el entorno del servidor. Mientras esas variables estén vacías, no se envía ninguna foto. El contacto de esa cuenta es `contacto@ac3.org.co`.

## Cuánto tiempo

Lo que nadie procesa se borra a los `RETENCION_MAXIMA_DIAS` días desde que se guardó. El valor provisional es 180, igual para fotos, audios y trazas. Ese plazo sigue POR_DECIDIR.

Lo marcado como procesado se borra a los `DIAS_TRAS_PROCESADO` días desde la marca. El valor provisional es 30. Se borra el archivo, la fila y, en los audios, el texto.

Si el coordinador indica que el difuminado no quedó bien, la imagen se borra en el acto. Una foto con una cara o una placa visible no espera 30 días. La fila queda procesada, sin imagen, hasta el plazo de lo procesado.

`DELETE /v1/mis-datos` depende de `SUPRESION_MODO`. Con `inmediata`, valor por defecto, borra al momento fotos, audios, transcripciones y trazas, y revoca las aceptaciones. Con `procesado`, marca todo lo de esa persona con motivo `solicitud_titular`, revoca las aceptaciones al momento y borra a los `DIAS_SUPRESION` días. El valor provisional es 30, distinto de `DIAS_TRAS_PROCESADO`. En ambos modos, desde la solicitud esos ítems dejan de aparecer en la lista, la vista, el ZIP y cualquier exportación, y no se pueden deshacer. La respuesta indica la fecha exacta de borrado.

`RETENCION_FOTOS_DIAS` y `RETENCION_AUDIOS_DIAS` ya no se usan. Si siguen en el entorno, el servicio arranca, las ignora y deja un aviso en el log.

Los respaldos cifran solo las aceptaciones. No incluyen fotos, audios, transcripciones, trazas ni el resumen de changesets. Un dato de aceptación borrado o revocado sigue en las copias hasta que esas copias rotan. `RESPALDO_CONSERVAR` indica cuántas copias se guardan; el valor de ejemplo es 7. El tiempo real hasta que el dato desaparece del todo es `RESPALDO_CONSERVAR` por el intervalo entre copias. La rotación no cambia. El destino del respaldo y la custodia de `RESPALDO_CLAVE` siguen POR_DECIDIR.

Cuánto tiempo se conserva el resumen de changesets sigue POR_DECIDIR. Mientras tanto el resumen queda en la base local y se reutiliza durante 15 minutos.

Cuánto tiempo se conserva la bitácora de auditoría sigue POR_DECIDIR. `DELETE /v1/mis-datos` no borra esa bitácora, porque registra actos de coordinadores.

## Quién puede verlo

- La persona autenticada puede ver su propia aceptación y pedir el borrado de sus datos.
- Un coordinador puede ver las fotos difuminadas, oír un audio guardado o leer su texto, ver que una traza existe y descargar el GPX, ver el reporte del mapatón y ver el id numérico OSM. No ve un original de foto, porque el original ya no existe. El acceso exige el ingreso con OpenStreetMap. Con `COORDINACION_ABIERTA` en `false` (valor por defecto) el id OSM también debe estar en `COORDINADORES`. Con `COORDINACION_ABIERTA=true`, cualquier usuario OSM autenticado puede entrar a coordinación aunque no esté en esa lista.
- `GET /` y `GET /salud` son públicos y no muestran datos personales. El reporte del mapatón no es público.

La lista inicial de coordinadores sigue POR_DECIDIR. Abrir la coordinación a cualquier usuario OSM autenticado durante el piloto exige poner `COORDINACION_ABIERTA=true` en el entorno en vivo; el valor por defecto deja el acceso cerrado.

## Cómo pedir el borrado

La persona autenticada puede usar `DELETE /v1/mis-datos`. Después no puede subir fotos, audios ni trazas hasta registrar otra vez una aceptación vigente y no revocada.

Un coordinador puede marcar como procesado todo lo de un usuario con motivo `solicitud_titular`, para atender una solicitud. En Colombia, la Ley 1581 de 2012 reconoce derechos de consulta y reclamo sobre datos personales. El canal concreto para ejercerlos, el responsable del tratamiento y el texto de la aceptación siguen POR_DECIDIR.

## Difuminado

Antes de guardar, el servicio difumina caras y placas detectadas. La detección no es perfecta. Una región no detectada puede quedar visible. Por eso un coordinador revisa cada foto y, si el difuminado no quedó bien, la imagen se borra al momento.

## Notas de voz

El audio puede contener la voz de la persona y de quien esté cerca. Por eso pide un consentimiento aparte. En `guardar`, un coordinador puede oír el archivo ya sin metadatos del contenedor y leer el texto. En `solo_texto`, solo queda el texto. El audio y el texto siguen el mismo estado y los mismos plazos que las fotos. La transcripción usa un modelo local en CPU; el audio no se envía a un servicio externo.

`AUDIO_MODO` por defecto es `guardar`: el servicio recibe notas de voz, conserva el archivo y guarda la transcripción. `POR_DECIDIR` puede elegirse de forma explícita; en ese caso el servicio no acepta audios.

## Trazas GPX

La traza describe el recorrido. Puede revelar por dónde pasó la persona, a qué hora y, si el archivo original traía esos datos, el nombre de quien lo grabó. Por eso se exige la aceptación vigente, `autoriza_guardar`, y se guarda una copia sin autor, nombre ni descripción. Un coordinador puede ver que la traza existe, descargarla y verla en el mapa del reporte. El archivo no se publica en una URL abierta. La traza pertenece al usuario OSM que la subió.

## Reporte del mapatón

El reporte muestra ubicaciones de fotos, audios y trazas. Por eso solo lo ve un coordinador con la misma sesión de `/coordinacion`. El navegador del coordinador pide teselas a `tile.openstreetmap.org`; el servidor no envía a OSM las fotos, los audios ni las trazas. El área mostrada es aproximada.

## Puntos que siguen POR_DECIDIR

- Plazo definitivo de `DIAS_TRAS_PROCESADO`. Hoy el valor provisional es 30.
- Plazo definitivo de `RETENCION_MAXIMA_DIAS`. Hoy el valor provisional es 180.
- Plazo definitivo de `DIAS_SUPRESION` y modo definitivo de `SUPRESION_MODO`. Hoy el modo por defecto es `inmediata` y el plazo provisional es 30.
- Valor definitivo de `AUDIO_MODO` si más adelante se elige `solo_texto` o `POR_DECIDIR`. Hoy el valor por defecto es `guardar`.
- Topes definitivos de `MAX_AUDIO_KB`, `MAX_AUDIO_SEGUNDOS` y `MAX_AUDIOS_DIA`. Hoy los provisionales son 500, 60 y 1000.
- Topes definitivos de `MAX_TRAZA_KB`, `MAX_TRAZA_PUNTOS` y `MAX_TRAZAS_DIA`. Hoy los provisionales son 2048, 50000 y 20.
- Valor definitivo de `MAX_GB`. Hoy el valor por defecto es 20.
- Número definitivo del límite por IP. Hoy el valor provisional es 60 peticiones por minuto.
- Texto legal de la aceptación, aviso de la Ley 1581, responsable del tratamiento y canal de derechos.
- Lista inicial de `COORDINADORES`.
- Si el piloto deja `COORDINACION_ABIERTA` en `true` o vuelve a la lista cerrada. El valor por defecto es `false`.
- Registro de la aplicación OAuth de coordinación, URL pública y URI de retorno.
- Destino del respaldo y dónde se custodia `RESPALDO_CLAVE`. El cifrado del respaldo usa age.
- Tiempo de conservación de la bitácora de auditoría.
- Tiempo de conservación del resumen de changesets del reporte.
