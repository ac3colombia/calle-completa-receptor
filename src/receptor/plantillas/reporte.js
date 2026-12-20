(function () {
  var mapa = document.getElementById("mapa");
  var nodoCapas = document.getElementById("capas-mapa");
  if (!mapa || !nodoCapas) {
    return;
  }
  var capas = JSON.parse(nodoCapas.textContent || "{}");
  var zoom = 13;
  var centro = { lat: 4.65, lon: -74.06 };
  var arrastre = null;

  function limitar(valor, min, max) {
    return Math.min(max, Math.max(min, valor));
  }

  function proyectar(lat, lon, z) {
    var seno = Math.sin((lat * Math.PI) / 180);
    var escala = 256 * Math.pow(2, z);
    var x = ((lon + 180) / 360) * escala;
    var y = (0.5 - Math.log((1 + seno) / (1 - seno)) / (4 * Math.PI)) * escala;
    return { x: x, y: y };
  }

  function desproyectar(x, y, z) {
    var escala = 256 * Math.pow(2, z);
    var lon = (x / escala) * 360 - 180;
    var n = Math.PI - (2 * Math.PI * y) / escala;
    var lat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
    return { lat: lat, lon: lon };
  }

  function bboxCapas() {
    var bbox = capas.bbox || {};
    if (bbox.lat_min == null) {
      return null;
    }
    return bbox;
  }

  function ajustarVista() {
    var bbox = bboxCapas();
    if (!bbox) {
      return;
    }
    centro = {
      lat: (bbox.lat_min + bbox.lat_max) / 2,
      lon: (bbox.lon_min + bbox.lon_max) / 2,
    };
    var ancho = mapa.clientWidth || 640;
    var alto = mapa.clientHeight || 448;
    for (var z = 18; z >= 2; z -= 1) {
      var a = proyectar(bbox.lat_max, bbox.lon_min, z);
      var b = proyectar(bbox.lat_min, bbox.lon_max, z);
      if (Math.abs(b.x - a.x) < ancho * 0.8 && Math.abs(b.y - a.y) < alto * 0.8) {
        zoom = z;
        return;
      }
    }
    zoom = 2;
  }

  function origen() {
    var punto = proyectar(centro.lat, centro.lon, zoom);
    return {
      x: punto.x - mapa.clientWidth / 2,
      y: punto.y - mapa.clientHeight / 2,
    };
  }

  function visible(id) {
    var caja = document.getElementById(id);
    return !caja || caja.checked;
  }

  function dibujar() {
    mapa.innerHTML = "";
    var controles = document.createElement("div");
    controles.className = "mapa-controles";
    [["+", 1], ["-", -1]].forEach(function (par) {
      var boton = document.createElement("button");
      boton.type = "button";
      boton.textContent = par[0];
      boton.addEventListener("click", function () {
        zoom = limitar(zoom + par[1], 2, 18);
        dibujar();
      });
      controles.appendChild(boton);
    });
    mapa.appendChild(controles);

    var vista = origen();
    var maxTesela = Math.pow(2, zoom);
    var x0 = Math.floor(vista.x / 256);
    var y0 = Math.floor(vista.y / 256);
    var x1 = Math.floor((vista.x + mapa.clientWidth) / 256);
    var y1 = Math.floor((vista.y + mapa.clientHeight) / 256);
    for (var x = x0; x <= x1; x += 1) {
      for (var y = y0; y <= y1; y += 1) {
        if (y < 0 || y >= maxTesela) {
          continue;
        }
        var teselaX = ((x % maxTesela) + maxTesela) % maxTesela;
        var img = document.createElement("img");
        img.className = "tesela";
        img.alt = "";
        img.src = "https://tile.openstreetmap.org/" + zoom + "/" + teselaX + "/" + y + ".png";
        img.style.left = x * 256 - vista.x + "px";
        img.style.top = y * 256 - vista.y + "px";
        mapa.appendChild(img);
      }
    }

    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    if (visible("capa-trazas")) {
      (capas.trazas || []).forEach(function (traza) {
        var linea = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
        var puntos = (traza.puntos || []).map(function (punto) {
          var p = proyectar(punto[0], punto[1], zoom);
          return p.x - vista.x + "," + (p.y - vista.y);
        });
        linea.setAttribute("points", puntos.join(" "));
        linea.setAttribute("fill", "none");
        linea.setAttribute("stroke", "#001487");
        linea.setAttribute("stroke-width", "3");
        svg.appendChild(linea);
      });
    }
    mapa.appendChild(svg);

    function marcas(lista, clase, prefijo, capaId) {
      if (!visible(capaId)) {
        return;
      }
      (lista || []).forEach(function (item) {
        var p = proyectar(item.lat, item.lon, zoom);
        var marca = document.createElement("a");
        marca.className = "marca " + clase;
        marca.href = prefijo + item.id;
        marca.title = (clase === "marca-foto" ? "Foto " : "Audio ") + item.id + " · OSM " + item.osm_id;
        marca.style.left = p.x - vista.x + "px";
        marca.style.top = p.y - vista.y + "px";
        mapa.appendChild(marca);
      });
    }
    marcas(capas.fotos, "marca-foto", "/coordinacion/fotos/", "capa-fotos");
    marcas(capas.audios, "marca-audio", "/coordinacion/audios/", "capa-audios");
  }

  mapa.addEventListener("mousedown", function (evento) {
    arrastre = { x: evento.clientX, y: evento.clientY, centro: proyectar(centro.lat, centro.lon, zoom) };
  });
  window.addEventListener("mousemove", function (evento) {
    if (!arrastre) {
      return;
    }
    var dx = evento.clientX - arrastre.x;
    var dy = evento.clientY - arrastre.y;
    centro = desproyectar(arrastre.centro.x - dx, arrastre.centro.y - dy, zoom);
    dibujar();
  });
  window.addEventListener("mouseup", function () {
    arrastre = null;
  });
  ["capa-trazas", "capa-fotos", "capa-audios"].forEach(function (id) {
    var caja = document.getElementById(id);
    if (caja) {
      caja.addEventListener("change", dibujar);
    }
  });
  window.addEventListener("resize", dibujar);
  ajustarVista();
  dibujar();
})();
