ARG VAULT_PYTHON_IMAGE=python:3.13-slim
FROM ${VAULT_PYTHON_IMAGE}

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd --uid 1000 --create-home app \
    && install -d -o app -g app /app/shared_data/image /app/shared_data/uploads/image
COPY . .
VOLUME ["/app/shared_data"]
USER app
EXPOSE 9090
CMD ["gunicorn", "--config", "gunicorn.config.py", "wsgi:app"]
