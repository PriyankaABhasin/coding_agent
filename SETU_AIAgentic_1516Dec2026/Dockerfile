# Chapter 9, Topic 88: one image for the Temporal worker and the CLIs (review, CI, ingest).
#
# - Base pinned by exact tag AND digest: a rebuild gets the same OS layer.
# - Dependencies from requirements.lock with --require-hashes (Linux, CPU-only PyTorch).
# - Runs as a non-root user and works with a read-only root filesystem: the
#   only writes go to /app/work (spans, reports, temp files, git's HOME).
# - The embedding model is baked in and Hugging Face is switched to offline,
#   so the running container never downloads anything (docs/deploy.md, egress).
#
#   docker build -t agentic-reviewer:ch9 .
#   docker run --rm --read-only -v "$PWD/work:/app/work" --env-file .env agentic-reviewer:ch9 review <sha>

FROM python:3.11.18-slim-bookworm@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/opt/hf \
    HOME=/app/work/home \
    TMPDIR=/app/work/tmp

# git: every tool reads the commit under review from git objects.
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.lock .
RUN pip install --require-hashes -r requirements.lock

# Bake in the embedding model, then forbid downloads at run time. (The other
# would-be download, tldextract's public-suffix list, is switched to its bundled
# snapshot in reviewer/redact_detectors.py.)
RUN python -c "from sentence_transformers import SentenceTransformer as S; S('sentence-transformers/all-MiniLM-L6-v2')" \
 && chmod -R a+rX /opt/hf
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1

COPY reviewer/ reviewer/
COPY servers/ servers/
COPY scripts/ scripts/
COPY policies/ policies/
COPY semgrep_rules/ semgrep_rules/
COPY config/ config/
COPY kb/ kb/
COPY target_app/ target_app/
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin reviewer \
 && mkdir -p /app/work/home /app/work/tmp \
 && chown -R reviewer:reviewer /app/work \
 && chmod 0755 /usr/local/bin/docker-entrypoint.sh
USER reviewer
VOLUME ["/app/work"]

ENTRYPOINT ["docker-entrypoint.sh"]
CMD ["worker"]
