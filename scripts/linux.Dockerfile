FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN apt-get -qq update && apt-get -qq install -y --no-install-recommends git lsof procps zsh && rm -rf /var/lib/apt/lists/*
RUN python3 -m compileall -q /usr/local/lib/python3.12
