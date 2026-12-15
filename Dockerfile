FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
COPY config ./config
RUN pip install --no-cache-dir .
ENV ICU_DSN=postgresql://postgres@db:5432/icu \
    ICU_CONFIG_DIR=/app/config
EXPOSE 8740
CMD ["icufeed", "serve", "--port", "8740"]
