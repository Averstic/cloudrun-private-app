FROM python:3.12-slim

# Fail fast, don't buffer logs (Cloud Logging needs unbuffered output),
# don't write .pyc files into the image layer.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Copy requirements first so Docker caches the pip layer between code changes.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

# Run as a non-root user. Cloud Run does not require this, but it costs
# nothing and limits the blast radius of a container escape.
RUN useradd --create-home --uid 1000 appuser
USER appuser

# Cloud Run injects PORT (default 8080). The default here is only a fallback
# for `docker run` locally.
ENV PORT=8080
EXPOSE 8080

# Bind to 0.0.0.0, NOT 127.0.0.1, or Cloud Run health checks will never pass.
# Use the shell form so ${PORT} is expanded at runtime.
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1
