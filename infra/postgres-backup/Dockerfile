FROM postgres:18-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*
# Pinned official release, both supported Railway/CI architectures.
# https://github.com/FiloSottile/age/releases/tag/v1.4.0
RUN set -eu; \
    arch="$(dpkg --print-architecture)"; \
    case "$arch" in \
      amd64) sha=63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd ;; \
      arm64) sha=2d6f8a8c3eb30f365103993601a71fce71e57eeccf6a4c43c42192f899eab436 ;; \
      *) exit 1 ;; \
    esac; \
    curl --fail --silent --show-error --location --retry 3 \
      "https://github.com/FiloSottile/age/releases/download/v1.4.0/age-v1.4.0-linux-$arch.tar.gz" -o /tmp/age.tar.gz; \
    echo "$sha  /tmp/age.tar.gz" | sha256sum -c -; \
    tar -xzf /tmp/age.tar.gz -C /usr/local/bin --strip-components=1 age/age age/age-keygen; \
    rm /tmp/age.tar.gz; \
    age --version | grep -Fx v1.4.0
COPY requirements.txt /opt/backup/requirements.txt
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/backup/requirements.txt
COPY backup.py drive_destination.py /opt/backup/
USER postgres
ENTRYPOINT ["/opt/venv/bin/python", "/opt/backup/backup.py"]
