# Hugging Face Space wrapper: fetch the private GitHub repo at build time with a read-only token
# (Space secret GITHUB_TOKEN, mounted only during this step), then build the repo's own Dockerfile steps.
FROM python:3.11-slim-bookworm AS source
ARG REPO=NamanVasani/National-Hockey-League
ARG REF=main
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
RUN --mount=type=secret,id=GITHUB_TOKEN,mode=0444,required=true \
    git clone --depth 1 --branch "$REF" \
      "https://x-access-token:$(cat /run/secrets/GITHUB_TOKEN)@github.com/${REPO}.git" /src \
    && rm -rf /src/.git /src/data /src/research

FROM python:3.11-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    ICEEDGE_ENV=production ICEEDGE_HOST=0.0.0.0 PORT=7860 HOME=/home/user
RUN useradd --create-home --uid 1000 user
WORKDIR /app
COPY --from=source /src/requirements.txt /src/requirements-deploy.txt ./
RUN python -m pip install pip==26.2 setuptools==84.1.0 && python -m pip install -r requirements-deploy.txt
COPY --from=source --chown=user:user /src/ ./
RUN mkdir -p /app/data && chown user:user /app/data
USER user
EXPOSE 7860
CMD ["python", "deploy/start.py"]
