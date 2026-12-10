# Slim hosted image: code + Python packages only. The ~1.3 GB of model/data files are NOT baked in; they are
# downloaded and checksum-verified at start by deploy/start.py (see docs/DEPLOY.md). Works on Hugging Face
# Spaces (Docker, port 7860) and Render (it sets $PORT).
FROM python:3.11-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    ICEEDGE_ENV=production ICEEDGE_HOST=0.0.0.0 PORT=7860 HOME=/home/user

# Hugging Face runs containers as uid 1000; the app writes under /app/data, so that user owns /app.
RUN useradd --create-home --uid 1000 user
WORKDIR /app

COPY requirements.txt requirements-deploy.txt ./
RUN python -m pip install pip==26.2 setuptools==84.1.0 \
    && python -m pip install -r requirements-deploy.txt

COPY --chown=user:user . .
RUN mkdir -p /app/data && chown user:user /app/data
USER user

EXPOSE 7860
HEALTHCHECK --interval=60s --timeout=10s --start-period=300s CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/health' % os.environ.get('PORT','7860'), timeout=8)"
CMD ["python", "deploy/start.py"]
