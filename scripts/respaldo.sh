#!/bin/sh
# Encrypted backup of acceptance rows only.
# Reads RESPALDO_CLAVE from the environment. Does not copy photos, audios, traces, or quarantine.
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

mkdir -p "$trabajo/copia"
if [ -f "$RUTA_DATOS/receptor.sqlite" ]; then
  # Copy a consistent snapshot, then keep only the acceptances table.
  python3 - "$RUTA_DATOS/receptor.sqlite" "$trabajo/copia/receptor.sqlite" <<'PY'
import sqlite3
import sys

origen, destino = sys.argv[1], sys.argv[2]
fuente = sqlite3.connect(origen)
copia = sqlite3.connect(destino)
fuente.backup(copia)
fuente.close()
for tabla in ("fotos", "audios", "trazas", "auditoria", "temporales", "emergencias"):
    copia.execute(f"DROP TABLE IF EXISTS {tabla}")
copia.commit()
# VACUUM drops leftover pages from tables that are not part of the backup.
copia.execute("VACUUM")
copia.close()
PY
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

# Keep only the newest RESPALDO_CONSERVAR archives. Deleted live data remains
# in older copies until those copies rotate. The real time until a deleted
# item fully disappears is RESPALDO_CONSERVAR times the interval between copies.
# This script does not change that rotation.
conservar="${RESPALDO_CONSERVAR:-7}"
case "$conservar" in
  ''|*[!0-9]*)
    echo "RESPALDO_CONSERVAR debe ser un entero mayor o igual que 1." >&2
    exit 1
    ;;
esac
if [ "$conservar" -lt 1 ]; then
  echo "RESPALDO_CONSERVAR debe ser un entero mayor o igual que 1." >&2
  exit 1
fi
# List newest first, then drop everything after the keep count.
# shellcheck disable=SC2012
sobrantes=$(ls -1t "$RESPALDO_DESTINO"/respaldo-*.tar.age 2>/dev/null | tail -n +"$((conservar + 1))" || true)
if [ -n "$sobrantes" ]; then
  printf '%s\n' "$sobrantes" | while IFS= read -r viejo; do
    [ -n "$viejo" ] && rm -f "$viejo"
  done
fi

echo "Respaldo escrito."
# Restore, without printing the key:
# 1. age --decrypt -i identidad.txt -o respaldo.tar respaldo-....tar.age
# 2. Stop the web and retention services.
# 3. Restore only the aceptaciones table from receptor.sqlite in the archive. Photos, audios, and traces are not in the backup.
# 4. Start the services.
# 5. Check GET /salud.
