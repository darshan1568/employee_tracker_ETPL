FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
ENV DATA_DIR=/data
EXPOSE 8000
CMD ["sh","-c","gunicorn -b 0.0.0.0:${PORT:-8000} -w 2 --preload app:app"]
