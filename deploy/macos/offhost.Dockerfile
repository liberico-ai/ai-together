# Offline build, with both approved bases preloaded. Override to pin their digests.
ARG PY_BASE=python:3.12-slim
ARG PG_BASE=postgres:16
FROM ${PY_BASE} AS py
FROM ${PG_BASE}
COPY --from=py /usr/local /usr/local
USER postgres
RUN python3 -I -c 'import tarfile,uuid,hashlib,fcntl,tempfile,subprocess,ssl' && \
    command -v flock && command -v bash && command -v sha256sum && \
    postgres --version | grep -q ' 16\.'
