FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends age ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --system app && useradd --system --gid app --home-dir /app app \
    && mkdir -p /data && chown app:app /data
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY azkar_bot5.py azkar_daily_content.json ./
RUN cp azkar_daily_content.json /data/azkar_daily_content.json && chown app:app /data/azkar_daily_content.json
USER app
CMD ["sh", "-c", "if [ ! -f /data/azkar_daily_content.json ]; then cp /app/azkar_daily_content.json /data/azkar_daily_content.json && echo 'content-seed: copied, file was missing'; else echo 'content-seed: file already present'; fi; grep -o '\"approved\": *[a-z]*' /data/azkar_daily_content.json | head -1; exec python azkar_bot5.py"]
