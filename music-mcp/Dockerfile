FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt
COPY providers/ providers/
COPY rpc.py media.py service.py server.py ./
USER 10001:10001
CMD ["python","server.py"]
