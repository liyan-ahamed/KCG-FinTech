FROM python:3.12-slim AS dependencies
WORKDIR /build
RUN python -m venv /opt/venv
COPY requirements.txt .
RUN /opt/venv/bin/pip install --no-cache-dir -r requirements.txt

FROM python:3.12-slim AS runtime
ENV PATH="/opt/venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
RUN groupadd --system cashbridge && useradd --system --gid cashbridge --home /app cashbridge
WORKDIR /app
COPY --from=dependencies /opt/venv /opt/venv
COPY --chown=cashbridge:cashbridge app ./app
COPY --chown=cashbridge:cashbridge alembic ./alembic
COPY --chown=cashbridge:cashbridge alembic.ini ./alembic.ini
COPY --chown=cashbridge:cashbridge scripts ./scripts
RUN mkdir -p /app/var/documents && chown -R cashbridge:cashbridge /app/var
USER cashbridge
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3)" || exit 1
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
