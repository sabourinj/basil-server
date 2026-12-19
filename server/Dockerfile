# basil-server: a grocy-compatible API server, with an admin page at / for API keys and users.
#
# Runs two ways:
#  - As a Home Assistant add-on (HA builds this folder on the device; options come from /data/options.json)
#  - As a plain container:  docker build -t basil-server server/ && docker run -p 9283:9283 -v ./data:/data basil-server
#    For HTTPS, mount a certificate and set BASIL_SSL_CERTFILE and BASIL_SSL_KEYFILE (see the README); it's served on 9443.
FROM python:3.12-slim

WORKDIR /app
COPY pyproject.toml ./
COPY basil_server ./basil_server
RUN pip install --no-cache-dir . && rm -rf /root/.cache

ENV BASIL_DATA_DIR=/data \
    BASIL_OPTIONS_FILE=/data/options.json \
    PYTHONUNBUFFERED=1

EXPOSE 9283 9443
VOLUME ["/data"]
CMD ["python", "-m", "basil_server", "serve", "--host", "0.0.0.0", "--port", "9283"]
