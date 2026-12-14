# The pipeline image: Python + the project code. PostgreSQL and Ollama run in
# their own containers (see docker-compose.yml).
FROM python:3.12-slim

WORKDIR /app
COPY requirements-docker.txt .
RUN pip install --no-cache-dir -r requirements-docker.txt

COPY . .
# -u = print progress immediately (no output buffering)
CMD ["python", "-u", "docker/run.py"]
