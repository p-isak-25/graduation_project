# syntax=docker/dockerfile:1
FROM python:3.10-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 의존성 설치
COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip \
  && pip install --no-cache-dir -r requirements.txt

# 애플리케이션 파일 복사
COPY app.py /app/app.py
COPY historical_streamer.py /app/historical_streamer.py
COPY data/ /app/data/
COPY anomaly_detector.py /app/anomaly_detector.py
COPY kafka_producer.py /app/kafka_producer.py
COPY kafka_demo_consumer.py /app/kafka_demo_consumer.py
COPY live_streamer.py /app/live_streamer.py

# Streamlit 설정
RUN mkdir -p /root/.streamlit
RUN echo '[server]\n\
headless = true\n\
port = 8501\n\
enableCORS = false\n\
enableXsrfProtection = false\n\
' > /root/.streamlit/config.toml

# 포트 노출
EXPOSE 8501

# 실행
ENTRYPOINT ["streamlit", "run", "app.py"]