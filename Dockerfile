FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 RTL_HOST=0.0.0.0 RTL_OPEN_BROWSER=0
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir var && chown 10001:10001 var
COPY app.py serve.py benchscore.py benchmark.py storage.py schema.sql ./
COPY tools/ tools/
COPY demo/ demo/
COPY site/ site/
USER 10001:10001
EXPOSE 8000
CMD ["python", "serve.py"]
