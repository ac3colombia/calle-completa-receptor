FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends age ca-certificates curl ffmpeg libglib2.0-0 libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY scripts/descargar_modelos.py scripts/descargar_modelos.py
COPY modelos/manifiesto.json modelos/manifiesto.json
COPY licencias licencias
# Download and pin models at image build, never during a request.
RUN python scripts/descargar_modelos.py --destino /modelos

COPY src src
COPY scripts/respaldo.sh scripts/respaldo.sh
RUN chmod +x scripts/respaldo.sh

ENV PYTHONPATH=/app/src
ENV MODELOS_DIR=/modelos
ENV RUTA_DATOS=/datos

EXPOSE 8000

CMD ["uvicorn", "receptor.main:app", "--host", "0.0.0.0", "--port", "8000"]
