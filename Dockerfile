FROM python:3.11-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 FASTEMBED_CACHE_PATH=/opt/models

COPY pyproject.toml README.md ./
COPY src ./src
COPY study/results.json ./study/results.json
RUN pip install --no-cache-dir .

# Bake the embedding models in, so the container starts without downloading them.
RUN python -c "from mrl.search.embed import Embedder; Embedder().query('warm up')"

RUN useradd --create-home app && mkdir -p /app/data && chown app /app/data
USER app

EXPOSE 8000
HEALTHCHECK --start-period=60s CMD python -c "import urllib.request as u; u.urlopen('http://localhost:8000/health')"
CMD ["uvicorn", "mrl.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
