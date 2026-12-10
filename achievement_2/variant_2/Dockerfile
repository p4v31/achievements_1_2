FROM python:3.12-slim

WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY application.py repository.py webserver.py ./
USER 65532:65532
EXPOSE 8080
CMD ["python", "webserver.py", "--host", "0.0.0.0"]
