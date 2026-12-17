FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8000 \
    ALCOVIA_DATA_DIR=/srv/data ALCOVIA_ACTIONS_LOG=/srv/actions_log.jsonl
WORKDIR /srv

COPY pyproject.toml ./
COPY app ./app
COPY data ./data
RUN pip install --no-cache-dir .

EXPOSE 8000
CMD ["app"]
