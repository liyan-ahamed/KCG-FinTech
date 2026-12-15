FROM python:3.13-slim
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY pyproject.toml requirements.txt ./
COPY src ./src
RUN pip install --no-cache-dir ".[documents]" uvicorn
COPY models/supervised ./models/supervised
COPY reports/evaluation/supervised/metrics.json ./reports/evaluation/supervised/metrics.json
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/ml/health', timeout=3)" || exit 1
CMD ["uvicorn", "cashbridge_ml.api.integration:app", "--host", "0.0.0.0", "--port", "8000"]
