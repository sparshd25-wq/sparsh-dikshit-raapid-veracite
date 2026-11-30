FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY . .
RUN useradd -m app && chown -R app /app
USER app
EXPOSE 8000
HEALTHCHECK CMD python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/v1/health')" || exit 1
# docker build -t veracite . && docker run -p 8000:8000 --env-file .env veracite   ->  http://localhost:8000
CMD ["uvicorn", "veracite.api:app", "--host", "0.0.0.0", "--port", "8000"]
