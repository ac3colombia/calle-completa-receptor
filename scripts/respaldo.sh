#!/bin/sh
# Encrypted backup of the SQLite database and blurred photos.
# Reads RESPALDO_CLAVE from the environment. Does not copy quarantine.
# The key is not passed as a visible age argument when it is an identity.
set -eu

if [ -z "${RUTA_DATOS:-}" ]; then
  echo "Falta RUTA_DATOS." >&2
  exit 1
fi
if [ -z "${RESPALDO_DESTINO:-}" ]; then
  echo "Falta RESPALDO_DESTINO." >&2
  exit 1
fi
if [ -z "${RESPALDO_CLAVE:-}" ]; then
  echo "Falta RESPALDO_CLAVE." >&2
  exit 1
fi

mkdir -p "$RESPALDO_DESTINO"
marca=$(date -u +%Y%m%dT%H%M%SZ)
trabajo=$(mktemp -d)
trap 'rm -rf "$trabajo"' EXIT

mkdir -p "$trabajo/copia/fotos"
if [ -f "$RUTA_DATOS/receptor.sqlite" ]; then
  cp "$RUTA_DATOS/receptor.sqlite" "$trabajo/copia/receptor.sqlite"
fi
if [ -d "$RUTA_DATOS/fotos" ]; then
  cp -a "$RUTA_DATOS/fotos/." "$trabajo/copia/fotos/"
fi

tar -C "$trabajo/copia" -cf "$trabajo/respaldo.tar" .
destino="$RESPALDO_DESTINO/respaldo-$marca.tar.age"

case "$RESPALDO_CLAVE" in
  age1*)
    # Public recipient. Restore needs the matching identity, kept outside the repo.
    age --encrypt -r "$RESPALDO_CLAVE" -o "$destino" "$trabajo/respaldo.tar"
    ;;
  AGE-SECRET-KEY-*)
    identidad="$trabajo/identidad.txt"
    umask 077
    printf '%s\n' "$RESPALDO_CLAVE" > "$identidad"
    age --encrypt -i "$identidad" -o "$destino" "$trabajo/respaldo.tar"
    rm -f "$identidad"
    ;;
  *)
    echo "RESPALDO_CLAVE debe ser una identidad age (AGE-SECRET-KEY-...) o un destinatario age1..." >&2
    exit 1
    ;;
esac

echo "Respaldo escrito."
# Restore, without printing the key:
# 1. age --decrypt -i identidad.txt -o respaldo.tar respaldo-....tar.age
# 2. Stop the web and retention services.
# 3. Replace RUTA_DATOS/receptor.sqlite and RUTA_DATOS/fotos with the archive contents.
# 4. Start the services.
# 5. Check GET /salud.
