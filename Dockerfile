FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml constraints.txt ./
COPY queuepass/ queuepass/
# No demo extra: the emulator does not belong in the image. The demo page works against real Redis.
RUN pip install --no-cache-dir . -c constraints.txt && useradd --system app
USER app
EXPOSE 8105
CMD ["uvicorn", "--factory", "queuepass.api:create_app", "--host", "0.0.0.0", "--port", "8105"]
