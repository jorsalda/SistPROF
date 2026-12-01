FROM python:3.12-slim-bookworm

# Instalar dependencias del sistema para WeasyPrint Y limpiar cache
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpango-1.0-0 \
    libharfbuzz0b \
    libffi-dev \
    libgdk-pixbuf2.0-0 \
    shared-mime-info \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copiar requirements e instalar dependencias Python
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copiar el resto del código
COPY . .

# Exponer puerto y comando de inicio
EXPOSE 8080
CMD ["gunicorn", "--bind", "0.0.0.0:8080", "run:app"]