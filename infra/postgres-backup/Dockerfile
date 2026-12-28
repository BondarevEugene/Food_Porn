FROM postgres:18-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends age ca-certificates python3 python3-venv \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /opt/backup/requirements.txt
RUN python3 -m venv /opt/venv && /opt/venv/bin/pip install --no-cache-dir -r /opt/backup/requirements.txt
COPY backup.py drive_destination.py /opt/backup/
USER postgres
ENTRYPOINT ["/opt/venv/bin/python", "/opt/backup/backup.py"]
