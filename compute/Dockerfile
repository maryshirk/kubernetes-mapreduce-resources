FROM python:3.12-slim-bookworm
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY hw3.py pairs.py config.json reference.json ./
USER 10001:10001
ENTRYPOINT ["python", "/app/pairs.py"]
