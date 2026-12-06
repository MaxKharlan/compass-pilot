FROM node:24-bookworm-slim AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: pip==26.3 \
    && python -m pip install --no-cache-dir -r requirements.txt \
    && mkdir data && chown 65534:65534 data
COPY *.py ./
COPY config/ config/
COPY --from=frontend /build/dist frontend/dist/
USER 65534:65534
CMD ["python", "run.py", "--host", "0.0.0.0"]
