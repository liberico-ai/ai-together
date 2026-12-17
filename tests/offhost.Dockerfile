# No build context or network is needed once these base images are present.
FROM python:3.12-slim AS py
FROM postgres:16
COPY --from=py /usr/local /usr/local
USER postgres
RUN python3 -I -c 'import tarfile,uuid,hashlib,fcntl,tempfile,subprocess,ssl' && postgres --version
