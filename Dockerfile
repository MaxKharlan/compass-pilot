FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir --only-binary=:all: pip==26.3 \
    && python -m pip install --no-cache-dir -r requirements.txt
COPY app.py .
COPY data/ data/
USER 65534:65534
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
