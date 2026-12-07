FROM python:3.13-slim

WORKDIR /app
COPY ml/requirements.txt /app/ml/requirements.txt
RUN pip install --no-cache-dir -r /app/ml/requirements.txt
COPY ml /app/ml

ENV PYTHONUNBUFFERED=1
ENTRYPOINT ["python", "-m", "ml.pipelines.train"]
