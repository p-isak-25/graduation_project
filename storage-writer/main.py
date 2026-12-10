"""
Storage Writer
Kafka 토픽(stock-prices, anomaly-event, absa-out)을 구독하여
TimescaleDB에 upsert하는 단일 서비스.

MOCK 심볼은 일반 심볼과 완전히 동일하게 처리한다.
news_analysis에는 terminal state(DONE, NLI_DROPPED → DROPPED)만 저장한다.
"""

import os
import json
import logging
import time
import sys
from datetime import datetime, timezone

import psycopg2
import psycopg2.extras
from confluent_kafka import Consumer, KafkaError

# ──────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "kafka:9092")
GROUP_ID = os.getenv("KAFKA_GROUP_ID", "storage-writer")

TOPIC_STOCK_PRICES = os.getenv("TOPIC_STOCK_PRICES", "stock-prices")
TOPIC_ANOMALY_EVENT = os.getenv("TOPIC_ANOMALY_EVENT", "anomaly-event")
TOPIC_ABSA_OUT = os.getenv("TOPIC_ABSA_OUT", "absa-out")

DB_HOST = os.getenv("DB_HOST", "timescaledb")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "epoch_pulse")
DB_USER = os.getenv("DB_USER", "epoch_pulse")
DB_PASS = os.getenv("DB_PASS", "epoch_pulse")

# Terminal states that should be persisted in news_analysis
TERMINAL_STATUSES = {"DONE", "DROPPED", "NLI_DROPPED"}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("storage-writer")


# ──────────────────────────────────────────
# Database helpers
# ──────────────────────────────────────────

def connect_db(retries: int = 10, delay: int = 3):
    """TimescaleDB에 연결. 실패 시 retry."""
    for attempt in range(1, retries + 1):
        try:
            conn = psycopg2.connect(
                host=DB_HOST,
                port=DB_PORT,
                dbname=DB_NAME,
                user=DB_USER,
                password=DB_PASS,
            )
            conn.autocommit = True
            logger.info(f"DB connected (attempt {attempt})")
            return conn
        except Exception as e:
            logger.warning(f"DB connection attempt {attempt}/{retries} failed: {e}")
            if attempt < retries:
                time.sleep(delay)
    logger.critical("Cannot connect to DB after retries. Exiting.")
    sys.exit(1)


def upsert_stock_price(cur, msg: dict):
    """stock_prices 테이블에 (symbol, timestamp) 기준 upsert."""
    data = msg.get("data", {})
    sql = """
        INSERT INTO stock_prices (symbol, timestamp, price, volume, change_percent, source, payload)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (symbol, timestamp)
        DO UPDATE SET
            price          = EXCLUDED.price,
            volume         = EXCLUDED.volume,
            change_percent = EXCLUDED.change_percent,
            source         = EXCLUDED.source,
            payload        = EXCLUDED.payload;
    """
    cur.execute(sql, (
        msg.get("symbol"),
        msg.get("event_time"),
        data.get("price"),
        data.get("volume"),
        data.get("change_percent"),
        msg.get("source", "anomaly-sentinel"),
        json.dumps(msg, ensure_ascii=False),
    ))


def upsert_anomaly(cur, msg: dict):
    """anomalies 테이블에 anomaly_id 기준 upsert."""
    data = msg.get("data", {})
    analysis = msg.get("analysis", {})
    sql = """
        INSERT INTO anomalies
            (anomaly_id, symbol, event_time, detected_at,
             price, previous_price, change_percent,
             algorithm, score, message, details, source, payload)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (anomaly_id)
        DO UPDATE SET
            symbol         = EXCLUDED.symbol,
            event_time     = EXCLUDED.event_time,
            detected_at    = EXCLUDED.detected_at,
            price          = EXCLUDED.price,
            previous_price = EXCLUDED.previous_price,
            change_percent = EXCLUDED.change_percent,
            algorithm      = EXCLUDED.algorithm,
            score          = EXCLUDED.score,
            message        = EXCLUDED.message,
            details        = EXCLUDED.details,
            source         = EXCLUDED.source,
            payload        = EXCLUDED.payload;
    """
    cur.execute(sql, (
        msg.get("anomaly_id"),
        msg.get("symbol"),
        msg.get("event_time"),
        msg.get("detected_at"),
        data.get("price"),
        data.get("previous_price"),
        data.get("change_percent"),
        analysis.get("algorithm", "unknown"),
        analysis.get("score", 0.0),
        msg.get("message", ""),
        json.dumps(analysis.get("details", {}), ensure_ascii=False),
        msg.get("source", "anomaly-sentinel"),
        json.dumps(msg, ensure_ascii=False),
    ))


def upsert_news_analysis(cur, msg: dict):
    """
    news_analysis 테이블에 news_id 기준 upsert.
    NLI_DROPPED → DROPPED 매핑 후 저장.
    terminal state가 아닌 메시지는 무시.
    """
    status = msg.get("status", "")
    if status not in TERMINAL_STATUSES:
        return False  # 비-terminal → 저장하지 않음

    # NLI_DROPPED는 DB에서 DROPPED으로 통일
    db_status = "DROPPED" if status == "NLI_DROPPED" else status

    metadata = msg.get("metadata", {})
    # published_at: metadata.timestamp 또는 trace_timestamps.collected_at 또는 현재 시각
    published_at = (
        metadata.get("timestamp")
        or (metadata.get("trace_timestamps") or {}).get("collected_at")
        or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    )

    sql = """
        INSERT INTO news_analysis
            (news_id, anomaly_id, symbol, title, content, status,
             published_at, source, url, summary_model,
             nli_result, absa_result, metadata)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (news_id)
        DO UPDATE SET
            symbol        = EXCLUDED.symbol,
            title         = EXCLUDED.title,
            content       = EXCLUDED.content,
            status        = EXCLUDED.status,
            published_at  = EXCLUDED.published_at,
            source        = EXCLUDED.source,
            url           = EXCLUDED.url,
            summary_model = EXCLUDED.summary_model,
            nli_result    = EXCLUDED.nli_result,
            absa_result   = EXCLUDED.absa_result,
            metadata      = EXCLUDED.metadata;
    """
    cur.execute(sql, (
        msg.get("news_id"),
        msg.get("anomaly_id"),
        msg.get("symbol"),
        msg.get("title", ""),
        msg.get("content", ""),
        db_status,
        published_at,
        metadata.get("source", "unknown"),
        metadata.get("url", ""),
        metadata.get("summary_model"),
        json.dumps(msg.get("nli_result"), ensure_ascii=False) if msg.get("nli_result") else None,
        json.dumps(msg.get("absa_result"), ensure_ascii=False) if msg.get("absa_result") else None,
        json.dumps(metadata, ensure_ascii=False),
    ))
    return True


# ──────────────────────────────────────────
# Kafka helpers
# ──────────────────────────────────────────

def decode_payload(raw_value):
    """바이트열을 문자열로 디코딩."""
    if not raw_value:
        return None
    if isinstance(raw_value, str):
        return raw_value
    for enc in ["utf-8", "cp949"]:
        try:
            return raw_value.decode(enc)
        except (UnicodeDecodeError, AttributeError):
            continue
    return raw_value.decode("utf-8", errors="replace")


# ──────────────────────────────────────────
# Main loop
# ──────────────────────────────────────────

def main():
    logger.info("Starting Storage Writer …")

    conn = connect_db()
    cur = conn.cursor()

    consumer = Consumer({
        "bootstrap.servers": KAFKA_BOOTSTRAP,
        "group.id": GROUP_ID,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": False,
        "socket.timeout.ms": 10000,
        "session.timeout.ms": 10000,
        "heartbeat.interval.ms": 3000,
        "log_level": 0,
    })
    topics = [TOPIC_STOCK_PRICES, TOPIC_ANOMALY_EVENT, TOPIC_ABSA_OUT]
    consumer.subscribe(topics)
    logger.info(f"Subscribed to topics: {topics}")

    counters = {"stock_prices": 0, "anomalies": 0, "news_analysis": 0, "skipped": 0, "errors": 0}
    last_report = time.time()

    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                if msg.error().code() == KafkaError._PARTITION_EOF:
                    continue
                logger.warning(f"Consumer error: {msg.error()}")
                continue

            topic = msg.topic()
            try:
                payload_str = decode_payload(msg.value())
                if not payload_str:
                    continue

                payload = json.loads(payload_str)

                # DB 연결이 끊어졌으면 재연결
                if conn.closed:
                    logger.warning("DB connection lost. Reconnecting …")
                    conn = connect_db()
                    cur = conn.cursor()

                if topic == TOPIC_STOCK_PRICES:
                    upsert_stock_price(cur, payload)
                    counters["stock_prices"] += 1

                elif topic == TOPIC_ANOMALY_EVENT:
                    upsert_anomaly(cur, payload)
                    counters["anomalies"] += 1

                elif topic == TOPIC_ABSA_OUT:
                    saved = upsert_news_analysis(cur, payload)
                    if saved:
                        counters["news_analysis"] += 1
                    else:
                        counters["skipped"] += 1

                consumer.commit(message=msg, asynchronous=False)

            except psycopg2.Error as db_err:
                counters["errors"] += 1
                logger.error(f"DB error on topic={topic}: {db_err}")
                # 트랜잭션 롤백 후 재연결 시도
                try:
                    conn.rollback()
                except Exception:
                    pass
                try:
                    conn = connect_db()
                    cur = conn.cursor()
                except Exception:
                    pass
            except Exception as e:
                counters["errors"] += 1
                logger.error(f"Processing error on topic={topic}: {e}", exc_info=True)

            # 60초마다 통계 로그
            now = time.time()
            if now - last_report >= 60:
                logger.info(f"Stats: {counters}")
                last_report = now

    except KeyboardInterrupt:
        logger.info("Interrupted by user.")
    finally:
        consumer.close()
        cur.close()
        conn.close()
        logger.info(f"Shutdown. Final stats: {counters}")


if __name__ == "__main__":
    time.sleep(5)  # Kafka / DB 준비 대기
    main()
