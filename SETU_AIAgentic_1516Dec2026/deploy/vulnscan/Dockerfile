# The Python security-review connector (servers/vulnscan_server.py) as a small image.
#
# - Same pinned base (tag AND digest) as the main Dockerfile; dependencies from a hash-checked lock.
# - Only three files go in: no model, no API key, no repository, nothing else from this project.
# - Runs as a non-root user, and needs no writable disk (works with --read-only).
# - It has NO authentication. Put it behind your own HTTPS and access control (see README.md here).
#
# Build from the project folder:
#   docker build -f deploy/vulnscan/Dockerfile -t vulnscan:local .
#   docker run --rm --read-only -p 127.0.0.1:8080:8080 -e VULNSCAN_ALLOWED_HOSTS=localhost:8080 vulnscan:local

FROM python:3.11.18-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY deploy/vulnscan/requirements.lock .
RUN pip install --require-hashes -r requirements.lock

COPY servers/__init__.py servers/vulnscan_core.py servers/vulnscan_server.py servers/

RUN useradd --system --no-create-home --uid 10001 vulnscan
USER 10001

# Platforms set PORT; 8080 is the default they expect. 0.0.0.0 is needed inside a container: the
# platform's proxy is what faces the internet. VULNSCAN_ALLOWED_HOSTS must name your public host.
ENV PORT=8080
EXPOSE 8080
CMD ["python", "-m", "servers.vulnscan_server", "--http", "--host", "0.0.0.0"]
