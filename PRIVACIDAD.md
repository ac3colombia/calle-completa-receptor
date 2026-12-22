# Privacidad de calle-completa-receptor

Este es el aviso de privacidad vigente del servicio calle-completa-receptor. Describe qué hace el servicio con los datos que recibe.

El texto de aceptación que muestra la aplicación Calle Completa no está en este repositorio. El servicio solo conoce la versión vigente en `TEXTO_ACEPTACION_VERSION`.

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

Cuando `TEMPORALES_HABILITADO` está activo y AC3 abre una emergencia, el servicio puede recibir puntos temporales. En la base guarda el id interno, un id público aleatorio, la emergencia, el id numérico OSM de quien envió, el tipo, la latitud, la longitud, la fecha de observación, la nota si vino, la ruta de la foto difuminada si vino, cuántas regiones se difuminaron, si el coordinador aceptó el difuminado, el estado, y las fechas de verificación, caducidad y guardado. No guarda el nombre de usuario OSM. El original de la foto solo existe en cuarentena. Si el difuminado falla, no se guarda ni la foto ni el punto. No se recibe audio en este módulo.

Procesado significa que un coordinador ya vio o oyó el ítem, lo usó para terminar el mapa y ya no lo necesita. Los motivos son `uso_terminado`, `solicitud_titular` y `difuminado_deficiente`.

La bitácora de coordinación guarda la fecha, el id OSM del coordinador, la acción, el id afectado y los filtros usados. No guarda el nombre de usuario. Entre las acciones quedan `marcar_procesado`, `deshacer_procesado`, `difuminado_deficiente`, `solicitud_titular`, `reporte_mapaton` y `subir_mapillary`. En emergencias quedan también `abrir_emergencia`, `cerrar_emergencia`, `descargar_archivo_emergencia`, `publicar_temporal`, `verificar_temporal`, `retirar_temporal` y `editar_nota_temporal`. La corrección de una nota queda registrada sin el texto anterior.

Para el reporte del mapatón el servicio guarda un resumen de changesets públicos de OpenStreetMap: identificadores, conteos y, cuando la descarga del contenido funciona, el desglose por tipo de elemento. Ese resumen no incluye el token de nadie. La descarga es de solo lectura.

Para las estadísticas personales el servicio guarda, por id OSM, los changesets públicos de esa persona que llevan marca de Calle Completa: identificador, fechas, conteos, tipo de pregunta y el rectángulo público del changeset, usado para el país. No guarda el token. `GET /statistics/?user_id=` y `GET /v1/estadisticas?user_id=` son públicos porque esos changesets ya son públicos en OpenStreetMap. No publica un ranking.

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

AC3 puede enviar a un repositorio externo, como Mapillary, Panoramax o Wikimedia Commons, las fotos que hayan pasado una revisión básica de AC3. Si `MAPILLARY_USUARIO` y `MAPILLARY_TOKEN` están configurados en el servidor, este servidor sube en lote a la cuenta de Mapillary `ac3colombia` las fotos ya revisadas por un coordinador. La revisión exige difuminado aceptado y la marca «Terminé de usar». El JPEG que permanece en este servidor sigue sin GPS en el EXIF. La copia que sale hacia Mapillary lleva la posición y la hora de captura. El token de Mapillary vive solo en el entorno del servidor. Mientras esas variables estén vacías, no se envía ninguna foto. Este servidor no envía fotos a Panoramax ni a Wikimedia Commons. El contacto de esa cuenta es `contacto@ac3.org.co`.

## Cuánto tiempo

Las fotos, las notas de voz y las trazas que no se usan se borran de este servidor a los 180 días. El servicio trata como no usado lo que nadie procesa: se borra a los `RETENCION_MAXIMA_DIAS` días desde que se guardó. Hoy ese valor es 180.

Lo marcado como procesado se borra a los 30 días desde la marca. El servicio usa `DIAS_TRAS_PROCESADO`, hoy 30. Ese plazo no es el mismo que el de lo que nadie usa. Se borra el archivo, la fila y, en los audios, el texto.

Si el coordinador indica que el difuminado no quedó bien, la imagen se borra en el acto. Una foto con una cara o una placa visible no espera 30 días. La fila queda procesada, sin imagen, hasta el plazo de lo procesado.

Los puntos temporales publicados caducan a los `TEMPORALES_DIAS_VIGENCIA` días desde la última verificación, hoy 14, y dejan de verse en el mapa. Un coordinador puede volver a verificarlos. Al cerrar la emergencia, el GeoJSON público queda vacío. Los puntos y las fotos de esa emergencia se borran a los `TEMPORALES_DIAS_TRAS_CIERRE` días, hoy 30, y después se borra la fila de la emergencia. Un punto retirado se borra a los `DIAS_TRAS_PROCESADO` días. Ningún punto vive más de `RETENCION_MAXIMA_DIAS` desde que se guardó, aunque la emergencia siga abierta. El log de retención solo lleva conteos.

`DELETE /v1/mis-datos` depende de `SUPRESION_MODO`. Con `inmediata`, valor por defecto, borra al momento fotos, audios, transcripciones y trazas, y revoca las aceptaciones. En ambos modos borra al momento los puntos temporales y las fotos de esa persona, publicados o no, y los saca del mapa. Con `procesado`, marca todo lo de esa persona con motivo `solicitud_titular`, revoca las aceptaciones al momento y borra a los `DIAS_SUPRESION` días. Hoy ese plazo es 30, distinto de `DIAS_TRAS_PROCESADO`. En ambos modos, desde la solicitud esos ítems dejan de aparecer en la lista, la vista, el ZIP y cualquier exportación, y no se pueden deshacer. La respuesta indica la fecha exacta de borrado.

`RETENCION_FOTOS_DIAS` y `RETENCION_AUDIOS_DIAS` ya no se usan. Si siguen en el entorno, el servicio arranca, las ignora y deja un aviso en el log.

Los respaldos cifran solo las aceptaciones. No incluyen fotos, audios, transcripciones, trazas ni el resumen de changesets. Un dato de aceptación borrado o revocado sigue en las copias hasta que esas copias rotan. `RESPALDO_CONSERVAR` indica cuántas copias se guardan; el valor de ejemplo es 7. El tiempo real hasta que el dato desaparece del todo es `RESPALDO_CONSERVAR` por el intervalo entre copias. La rotación no cambia. El destino del respaldo y la custodia de `RESPALDO_CLAVE` siguen sin publicarse en este aviso.

El resumen de changesets queda en la base local y se reutiliza durante 15 minutos. Cuánto tiempo se conserva después sigue sin fijarse en este aviso.

Cuánto tiempo se conserva la bitácora de auditoría sigue sin fijarse en este aviso. `DELETE /v1/mis-datos` no borra esa bitácora, porque registra actos de coordinadores. Los respaldos tampoco incluyen emergencias, puntos temporales ni sus fotos.

## Quién puede verlo

- La persona autenticada puede ver su propia aceptación y pedir el borrado de sus datos.
- Un coordinador puede ver las fotos difuminadas, oír un audio guardado o leer su texto, ver que una traza existe y descargar el GPX, ver el reporte del mapatón y ver el id numérico OSM. No ve un original de foto, porque el original ya no existe. El acceso exige el ingreso con OpenStreetMap. Con `COORDINACION_ABIERTA` en `false` (valor por defecto) el id OSM también debe estar en `COORDINADORES`. Con `COORDINACION_ABIERTA=true`, cualquier usuario OSM autenticado puede entrar a coordinación aunque no esté en esa lista.
- `GET /`, `GET /salud` y `GET /banned_versions.txt` son públicos y no muestran datos personales. El reporte del mapatón no es público.
- Si el módulo está encendido, `GET /temporales/{clave}.geojson` es público y no pide autenticación. Solo muestra puntos publicados, vigentes, de una emergencia abierta, después de la revisión de un coordinador. Cada punto lleva id público, tipo, nombre del tipo, nota, fechas en día (`AAAA-MM-DD`) y, si `TEMPORALES_PUBLICAR_FOTOS` es verdadero, el enlace de la foto ya difuminada y aceptada. No lleva id ni nombre de usuario OSM, ni id interno, ni ruta de archivo, ni hora exacta, ni nombres, teléfonos o conteos de personas. Un `refugio_temporal` sale con la posición redondeada a 3 decimales y `posicion_aproximada: true`. Una emergencia cerrada responde un mapa vacío.
- Cualquier persona puede pedir `GET /statistics/?user_id=` o `GET /v1/estadisticas?user_id=` y leer el resumen agregado de changesets públicos de Calle Completa de ese id OSM. Quien entra con OpenStreetMap ve su propio resumen en `/estadisticas`. `GET /v1/estadisticas/mia` exige el token OSM de quien llama.

La lista inicial de coordinadores no se publica en este aviso. Abrir la coordinación a cualquier usuario OSM autenticado exige poner `COORDINACION_ABIERTA=true` en el entorno; el valor por defecto deja el acceso cerrado.

## Cómo pedir el borrado

La persona autenticada puede usar `DELETE /v1/mis-datos`. Después no puede subir fotos, audios ni trazas hasta registrar otra vez una aceptación vigente y no revocada.

Quien quiera que se borren sus fotos puede escribir a contacto@ac3.org.co. Se llevará a cabo el proceso correspondiente. Ese correo cubre las solicitudes de borrado de fotos guardadas en este servidor. Pedir el borrado por correo es adicional a `DELETE /v1/mis-datos`. El borrado en este servidor no retira de Mapillary una copia que ya se haya subido.

Un coordinador puede marcar como procesado todo lo de un usuario con motivo `solicitud_titular`, para atender una solicitud. En Colombia, la Ley 1581 de 2012 reconoce derechos de consulta y reclamo sobre datos personales.

## Difuminado

Antes de guardar, el servicio difumina caras y placas detectadas. La detección no es perfecta. Una región no detectada puede quedar visible. Por eso un coordinador revisa cada foto y, si el difuminado no quedó bien, la imagen se borra al momento.

## Notas de voz

El audio puede contener la voz de la persona y de quien esté cerca. Por eso pide un consentimiento aparte. En `guardar`, un coordinador puede oír el archivo ya sin metadatos del contenedor y leer el texto. En `solo_texto`, solo queda el texto. El audio y el texto siguen el mismo estado y los mismos plazos que las fotos. La transcripción usa un modelo local en CPU; el audio no se envía a un servicio externo.

`AUDIO_MODO` por defecto es `guardar`: el servicio recibe notas de voz, conserva el archivo y guarda la transcripción. `POR_DECIDIR` puede elegirse de forma explícita; en ese caso el servicio no acepta audios.

## Trazas GPX

La traza describe el recorrido. Puede revelar por dónde pasó la persona, a qué hora y, si el archivo original traía esos datos, el nombre de quien lo grabó. Por eso se exige la aceptación vigente, `autoriza_guardar`, y se guarda una copia sin autor, nombre ni descripción. Un coordinador puede ver que la traza existe, descargarla y verla en el mapa del reporte. El archivo no se publica en una URL abierta. La traza pertenece al usuario OSM que la subió.

## Reporte del mapatón

El reporte muestra ubicaciones de fotos, audios y trazas. Por eso solo lo ve un coordinador con la misma sesión de `/coordinacion`. El navegador del coordinador pide teselas a `tile.openstreetmap.org`; el servidor no envía a OSM las fotos, los audios ni las trazas. El área mostrada es aproximada.
