# Tutorat RDV — aucune dépendance externe : l'image ne fait que copier le code.
FROM python:3.12-slim

WORKDIR /app
COPY app ./app
COPY static ./static

# Utilisateur non-root ; la base vit dans /data (à monter en volume).
RUN useradd --create-home appuser && mkdir -p /data && chown appuser /data
USER appuser

ENV HOST=0.0.0.0 PORT=8000 TUTORAT_DB=/data/tutorat.db
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s \
  CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health')"

CMD ["python3", "-m", "app"]
