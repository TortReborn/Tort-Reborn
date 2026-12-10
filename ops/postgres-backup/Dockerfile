FROM postgres:15-bookworm

RUN apt-get update && apt-get install -y --no-install-recommends age python3 python3-venv ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt /app/requirements.txt
RUN python3 -m venv /opt/backup-env \
    && /opt/backup-env/bin/pip install --no-cache-dir -r /app/requirements.txt
COPY backup.py /app/backup.py
ENV PYTHONUNBUFFERED=1
USER postgres
ENTRYPOINT []
CMD ["/opt/backup-env/bin/python", "/app/backup.py"]
