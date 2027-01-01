FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HB_DATA=/data OPENBLAS_NUM_THREADS=1 PYTHONPATH=/app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY haitham_bot ./haitham_bot
RUN useradd -u 10001 -m bot && mkdir /data && chown bot /data
USER bot
# The MetaApi SDK keeps its small cache in the working directory.
WORKDIR /data
EXPOSE 8443
HEALTHCHECK --interval=30s --timeout=8s --start-period=40s --retries=3 CMD ["python","-c","import os,ssl,urllib.request as u;u.urlopen('https://127.0.0.1:'+os.environ.get('HB_PORT','8443')+'/health',timeout=5,context=ssl._create_unverified_context())"]
CMD ["python","-m","haitham_bot.api"]
