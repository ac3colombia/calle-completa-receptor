(function () {
  var boton = document.getElementById("usar-ubicacion");
  var lat = document.getElementById("lat");
  var lon = document.getElementById("lon");
  var aviso = document.getElementById("ubicacion-aviso");
  if (!boton || !lat || !lon) {
    return;
  }
  boton.addEventListener("click", function () {
    if (!navigator.geolocation) {
      if (aviso) {
        aviso.textContent = "Este navegador no puede leer la ubicación.";
      }
      return;
    }
    boton.disabled = true;
    navigator.geolocation.getCurrentPosition(
      function (posicion) {
        lat.value = String(posicion.coords.latitude);
        lon.value = String(posicion.coords.longitude);
        boton.disabled = false;
        if (aviso) {
          aviso.textContent = "Ubicación tomada del dispositivo.";
        }
      },
      function () {
        boton.disabled = false;
        if (aviso) {
          aviso.textContent = "No se pudo leer la ubicación. Escriba latitud y longitud.";
        }
      }
    );
  });
})();
