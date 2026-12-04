FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV SILKREEL_DB=/data/silkreel.db
RUN mkdir -p /data
EXPOSE 13340
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "13340"]