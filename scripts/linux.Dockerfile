FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76
RUN echo 'deb http://deb.debian.org/debian trixie-backports main' > /etc/apt/sources.list.d/backports.list \
 && apt-get -qq update \
 && apt-get -qq install -y --no-install-recommends lsof procps zsh \
 && apt-get -qq install -y --no-install-recommends -t trixie-backports git \
 && rm -rf /var/lib/apt/lists/*
RUN dpkg --compare-versions "$(dpkg-query -W -f '${Version}' git)" ge 1:2.48
RUN python3 -m compileall -q /usr/local/lib/python3.12
