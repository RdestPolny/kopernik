FROM python:3.12-slim
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.lock && useradd --system --uid 10001 kopernik && mkdir /data && chown kopernik /data
COPY store.py main.py crawl.py models.py scoring.py ./
COPY static ./static
USER kopernik
ENV PORT=8080 DB_PATH=/data/kopernik.sqlite
EXPOSE 8080
CMD ["sh","-c","exec uvicorn main:root --host 0.0.0.0 --port ${PORT}"]
