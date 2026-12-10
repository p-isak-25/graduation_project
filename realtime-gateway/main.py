"""
Realtime Gateway
DB 조회(REST) + Kafka 실시간 스트림(Socket.IO)을 단일 서버로 제공.

MOCK 심볼은 일반 심볼과 완전히 동일하게 처리한다.
프론트엔드는 이 서버 하나만 바라본다.
"""

import os
import json
import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Optional

import psycopg2
import psycopg2.extras
import socketio
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from confluent_kafka import Consumer, KafkaError

# ──────────────────────────────────────────
# Configuration
# ──────────────────────────────────────────

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "kafka:9092")

DB_HOST = os.getenv("DB_HOST", "timescaledb")
DB_PORT = int(os.getenv("DB_PORT", "5432"))
DB_NAME = os.getenv("DB_NAME", "epoch_pulse")
DB_USER = os.getenv("DB_USER", "epoch_pulse")
DB_PASS = os.getenv("DB_PASS", "epoch_pulse")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("realtime-gateway")


# ──────────────────────────────────────────
# Database pool (simple connection reuse)
# ──────────────────────────────────────────

def get_db_connection():
    """새 DB 연결 생성."""
    return psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASS,
    )


@contextmanager
def db_cursor():
    """DB 커서를 자동으로 열고 닫는 context manager."""
    conn = get_db_connection()
    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ──────────────────────────────────────────
# Kafka → Socket.IO helpers
# ──────────────────────────────────────────

def decode_payload(raw_value):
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
# Socket.IO server
# ──────────────────────────────────────────

sio = socketio.AsyncServer(
    async_mode="asgi",
    cors_allowed_origins="*",
    logger=False,
    engineio_logger=False,
)


@sio.event
async def connect(sid, environ):
    logger.info(f"Socket.IO client connected: {sid}")


@sio.event
async def disconnect(sid):
    logger.info(f"Socket.IO client disconnected: {sid}")


@sio.event
async def subscribe(sid, data):
    """
    클라이언트가 특정 심볼을 구독.
    data = { "symbol": "MOCK" } 또는 { "symbol": "AAPL" }
    MOCK도 일반 심볼과 동일하게 room join.
    """
    symbol = data.get("symbol", "") if isinstance(data, dict) else str(data)
    if symbol:
        sio.enter_room(sid, f"symbol:{symbol}")
        logger.info(f"Client {sid} subscribed to symbol:{symbol}")


@sio.event
async def unsubscribe(sid, data):
    symbol = data.get("symbol", "") if isinstance(data, dict) else str(data)
    if symbol:
        sio.leave_room(sid, f"symbol:{symbol}")
        logger.info(f"Client {sid} unsubscribed from symbol:{symbol}")


# ──────────────────────────────────────────
# FastAPI app
# ──────────────────────────────────────────

fastapi_app = FastAPI(title="Epoch Pulse. Realtime Gateway", version="1.0.0")

fastapi_app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@fastapi_app.get("/api/health")
async def health():
    return {"status": "ok", "ts": datetime.now(timezone.utc).isoformat()}


@fastapi_app.get("/api/symbols")
async def get_symbols():
    """DB에 기록된 모든 심볼 목록. MOCK 포함."""
    with db_cursor() as cur:
        cur.execute("SELECT DISTINCT symbol FROM stock_prices ORDER BY symbol;")
        rows = cur.fetchall()
    return {"symbols": [r["symbol"] for r in rows]}


@fastapi_app.get("/api/symbols/{symbol}/prices")
async def get_prices(
    symbol: str,
    limit: int = Query(default=500, ge=1, le=5000),
    since: Optional[str] = Query(default=None, description="ISO8601 timestamp"),
    before: Optional[str] = Query(default=None, description="ISO8601 timestamp"),
):
    """가격 히스토리 조회. MOCK도 동일 경로."""
    with db_cursor() as cur:
        if since:
            cur.execute(
                """SELECT symbol, timestamp, price, volume, change_percent, source
                   FROM stock_prices
                   WHERE symbol = %s AND timestamp >= %s
                   ORDER BY timestamp ASC
                   LIMIT %s;""",
                (symbol, since, limit),
            )
        elif before:
            cur.execute(
                """SELECT symbol, timestamp, price, volume, change_percent, source
                   FROM stock_prices
                   WHERE symbol = %s AND timestamp < %s
                   ORDER BY timestamp DESC
                   LIMIT %s;""",
                (symbol, before, limit),
            )
        else:
            cur.execute(
                """SELECT symbol, timestamp, price, volume, change_percent, source
                   FROM stock_prices
                   WHERE symbol = %s
                   ORDER BY timestamp DESC
                   LIMIT %s;""",
                (symbol, limit),
            )
        rows = cur.fetchall()

    # timestamp를 ISO8601 문자열로 변환
    for r in rows:
        if r.get("timestamp"):
            r["timestamp"] = r["timestamp"].isoformat()

    # since 조회 외에는 DESC로 가져왔으므로 ASC 순서로 재정렬
    if not since:
        rows.reverse()

    return {"symbol": symbol, "count": len(rows), "prices": rows}


@fastapi_app.get("/api/symbols/{symbol}/anomalies")
async def get_anomalies(
    symbol: str,
    limit: int = Query(default=100, ge=1, le=1000),
    before: Optional[str] = Query(default=None, description="ISO8601 timestamp"),
):
    """특정 심볼의 이상 탐지 이력 조회."""
    with db_cursor() as cur:
        if before:
            cur.execute(
                """SELECT anomaly_id, symbol, event_time, detected_at,
                          price, previous_price, change_percent,
                          algorithm, score, message, details
                   FROM anomalies
                   WHERE symbol = %s AND event_time < %s
                   ORDER BY event_time DESC
                   LIMIT %s;""",
                (symbol, before, limit),
            )
        else:
            cur.execute(
                """SELECT anomaly_id, symbol, event_time, detected_at,
                          price, previous_price, change_percent,
                          algorithm, score, message, details
                   FROM anomalies
                   WHERE symbol = %s
                   ORDER BY event_time DESC
                   LIMIT %s;""",
                (symbol, limit),
            )
        rows = cur.fetchall()

    for r in rows:
        r["anomaly_id"] = str(r["anomaly_id"])
        if r.get("event_time"):
            r["event_time"] = r["event_time"].isoformat()
        if r.get("detected_at"):
            r["detected_at"] = r["detected_at"].isoformat()
        if isinstance(r.get("details"), str):
            try:
                r["details"] = json.loads(r["details"])
            except Exception:
                pass

    return {"symbol": symbol, "count": len(rows), "anomalies": rows}





@fastapi_app.get("/api/symbols/{symbol}/news")
async def get_news(
    symbol: str,
    limit: int = Query(default=50, ge=1, le=500),
    before: Optional[str] = Query(default=None, description="ISO8601 timestamp"),
):
    """완료된 뉴스 분석 조회. terminal state(DONE, DROPPED)만."""
    with db_cursor() as cur:
        if before:
            cur.execute(
                """SELECT news_id, anomaly_id, symbol, title, content, status,
                          published_at, source, url, summary_model,
                          nli_result, absa_result, metadata
                   FROM news_analysis
                   WHERE symbol = %s AND published_at < %s
                   ORDER BY published_at DESC
                   LIMIT %s;""",
                (symbol, before, limit),
            )
        else:
            cur.execute(
                """SELECT news_id, anomaly_id, symbol, title, content, status,
                          published_at, source, url, summary_model,
                          nli_result, absa_result, metadata
                   FROM news_analysis
                   WHERE symbol = %s
                   ORDER BY published_at DESC
                   LIMIT %s;""",
                (symbol, limit),
            )
        rows = cur.fetchall()

    for r in rows:
        r["news_id"] = str(r["news_id"])
        r["anomaly_id"] = str(r["anomaly_id"])
        if r.get("published_at"):
            r["published_at"] = r["published_at"].isoformat()

    return {"symbol": symbol, "count": len(rows), "news": rows}


@fastapi_app.get("/api/dashboard/summary")
async def dashboard_summary():
    """전체 심볼별 최신가, anomaly 수, news 수 요약 및 최근 이상 탐지 내역 반환."""
    with db_cursor() as cur:
        cur.execute("""
            WITH latest_prices AS (
                SELECT DISTINCT ON (symbol) symbol, price, timestamp, change_percent
                FROM stock_prices
                ORDER BY symbol, timestamp DESC
            ),
            anomaly_counts AS (
                SELECT symbol, COUNT(*) AS anomaly_count
                FROM anomalies
                GROUP BY symbol
            ),
            news_counts AS (
                SELECT symbol, COUNT(*) AS news_count
                FROM news_analysis
                GROUP BY symbol
            )
            SELECT
                lp.symbol,
                lp.price AS latest_price,
                lp.timestamp AS latest_timestamp,
                lp.change_percent AS latest_change_percent,
                COALESCE(ac.anomaly_count, 0) AS anomaly_count,
                COALESCE(nc.news_count, 0) AS news_count
            FROM latest_prices lp
            LEFT JOIN anomaly_counts ac ON lp.symbol = ac.symbol
            LEFT JOIN news_counts nc ON lp.symbol = nc.symbol
            ORDER BY lp.symbol;
        """)
        symbols_rows = cur.fetchall()

        cur.execute("""
            SELECT anomaly_id, symbol, event_time, detected_at,
                   price, previous_price, change_percent,
                   algorithm, score, message, details
            FROM anomalies
            ORDER BY detected_at DESC
            LIMIT 10;
        """)
        anomalies_rows = cur.fetchall()

    for r in symbols_rows:
        if r.get("latest_timestamp"):
            r["latest_timestamp"] = r["latest_timestamp"].isoformat()

    for r in anomalies_rows:
        r["anomaly_id"] = str(r["anomaly_id"])
        if r.get("event_time"):
            r["event_time"] = r["event_time"].isoformat()
        if r.get("detected_at"):
            r["detected_at"] = r["detected_at"].isoformat()
        if isinstance(r.get("details"), str):
            try:
                r["details"] = json.loads(r["details"])
            except Exception:
                pass

    return {"count": len(symbols_rows), "symbols": symbols_rows, "recent_anomalies": anomalies_rows}


# ── Latency stats (캐시 적용) ──────────────────────

_latency_cache = {"data": None, "ts": 0}
_LATENCY_CACHE_TTL = 300  # 5분

@fastapi_app.get("/api/dashboard/latency")
async def dashboard_latency():
    """파이프라인 레이턴시 통계. 5분 캐시 적용으로 DB 부하 최소화."""
    now = time.time()
    if _latency_cache["data"] is not None and now - _latency_cache["ts"] < _LATENCY_CACHE_TTL:
        return _latency_cache["data"]

    with db_cursor() as cur:
        cur.execute("""
            WITH parsed_latency AS (
                SELECT
                    news_id,
                    (metadata->'processing_stats'->>'news_duration')::numeric AS summary_latency,
                    (metadata->'processing_stats'->>'nli_duration')::numeric AS nli_latency,
                    (metadata->'processing_stats'->>'absa_duration')::numeric AS absa_latency,
                    (
                        (metadata->'processing_stats'->>'news_duration')::numeric +
                        (metadata->'processing_stats'->>'nli_duration')::numeric +
                        (metadata->'processing_stats'->>'absa_duration')::numeric
                    ) AS total_latency
                FROM public.news_analysis
                WHERE
                    metadata->'processing_stats' IS NOT NULL
                    AND (metadata->'processing_stats'->>'news_duration') IS NOT NULL
                    AND (metadata->'processing_stats'->>'nli_duration') IS NOT NULL
                    AND (metadata->'processing_stats'->>'absa_duration') IS NOT NULL
            )
            SELECT
                ROUND(MIN(summary_latency), 4) AS min_summary_latency,
                ROUND(MAX(summary_latency), 4) AS max_summary_latency,
                ROUND(AVG(summary_latency), 4) AS avg_summary_latency,
                ROUND(MIN(nli_latency), 4) AS min_nli_latency,
                ROUND(MAX(nli_latency), 4) AS max_nli_latency,
                ROUND(AVG(nli_latency), 4) AS avg_nli_latency,
                ROUND(MIN(absa_latency), 4) AS min_absa_latency,
                ROUND(MAX(absa_latency), 4) AS max_absa_latency,
                ROUND(AVG(absa_latency), 4) AS avg_absa_latency,
                ROUND(MIN(total_latency), 4) AS min_total_latency,
                ROUND(MAX(total_latency), 4) AS max_total_latency,
                ROUND(AVG(total_latency), 4) AS avg_total_latency,
                COUNT(news_id) AS total_news_calculated
            FROM parsed_latency;
        """)
        row = cur.fetchone()

    # Decimal → float 변환
    result = {}
    if row:
        for k, v in row.items():
            result[k] = float(v) if v is not None else None

    _latency_cache["data"] = result
    _latency_cache["ts"] = now
    return result


@fastapi_app.delete("/api/symbols/{symbol}/clear")
async def clear_symbol_data(symbol: str):
    """특정 심볼의 모든 데이터를 DB에서 삭제하고 프론트엔드 리셋 이벤트를 보냄."""
    try:
        with db_cursor() as cur:
            # 순서대로 삭제 (외래 키 제약 조건 고려)
            cur.execute("DELETE FROM news_analysis WHERE symbol = %s", (symbol,))
            cur.execute("DELETE FROM anomalies WHERE symbol = %s", (symbol,))
            cur.execute("DELETE FROM stock_prices WHERE symbol = %s", (symbol,))

        # Socket.IO로 리셋 신호 브로드캐스트 (전체 및 전용 룸)
        await sio.emit("symbol:clear", {"symbol": symbol})
        await sio.emit("symbol:clear", {"symbol": symbol}, room=f"symbol:{symbol}")

        logger.info(f"Successfully cleared data for symbol: {symbol}")
        return {"status": "success", "symbol": symbol}
    except Exception as e:
        logger.error(f"Error clearing symbol {symbol}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ──────────────────────────────────────────
# Kafka → Socket.IO payload flatteners
# ──────────────────────────────────────────

def flatten_anomaly_event(payload):
    """Kafka anomaly-event 메시지를 REST API 스키마와 동일하게 평탄화."""
    data = payload.get("data", {})
    analysis = payload.get("analysis", {})
    return {
        "anomaly_id": payload.get("anomaly_id"),
        "symbol": payload.get("symbol"),
        "event_time": payload.get("event_time"),
        "detected_at": payload.get("detected_at"),
        "price": data.get("price"),
        "previous_price": data.get("previous_price"),
        "change_percent": data.get("change_percent"),
        "algorithm": analysis.get("algorithm"),
        "score": analysis.get("score"),
        "message": payload.get("message"),
        "details": analysis.get("details"),
    }


def flatten_price_tick(payload):
    """Kafka stock-prices 메시지를 REST API 스키마와 동일하게 평탄화."""
    data = payload.get("data", {})
    return {
        "symbol": payload.get("symbol"),
        "timestamp": payload.get("event_time"),
        "price": data.get("price"),
        "volume": data.get("volume"),
        "change_percent": data.get("change_percent"),
        "source": payload.get("source"),
    }


# ──────────────────────────────────────────
# Kafka consumer → Socket.IO broadcast (background thread)
# ──────────────────────────────────────────

def kafka_bridge_thread(main_loop):
    """
    Kafka 토픽 4개를 구독하여 Socket.IO로 실시간 브로드캐스트.
    MOCK 심볼도 동일하게 broadcast.
    main_loop: uvicorn의 asyncio 이벤트 루프 참조.
    """
    import asyncio

    topics = ["stock-prices", "anomaly-event", "raw-news", "absa-out"]

    # Kafka 준비 대기
    time.sleep(5)

    consumer = Consumer({
        "bootstrap.servers": KAFKA_BOOTSTRAP,
        "group.id": "realtime-gateway-bridge",
        "auto.offset.reset": "latest",
        "enable.auto.commit": True,
        "socket.timeout.ms": 10000,
        "session.timeout.ms": 10000,
        "heartbeat.interval.ms": 3000,
        "log_level": 0,
    })
    consumer.subscribe(topics)
    logger.info(f"Kafka bridge subscribed to: {topics}")

    topic_to_event = {
        "stock-prices": "price:tick",
        "anomaly-event": "anomaly:detected",
        "raw-news": "news:progress",
        "absa-out": "news:final",
    }

    while True:
        try:
            msg = consumer.poll(0.5)
            if msg is None:
                continue
            if msg.error():
                if msg.error().code() == KafkaError._PARTITION_EOF:
                    continue
                logger.warning(f"Kafka bridge error: {msg.error()}")
                continue

            topic = msg.topic()
            payload_str = decode_payload(msg.value())
            if not payload_str:
                continue

            try:
                payload = json.loads(payload_str)
            except json.JSONDecodeError:
                continue

            event_name = topic_to_event.get(topic)
            if not event_name:
                continue

            symbol = payload.get("symbol", "")

            # 토픽별 REST API 스키마와 일치하도록 평탄화
            if topic == "anomaly-event":
                emit_payload = flatten_anomaly_event(payload)
            elif topic == "stock-prices":
                emit_payload = flatten_price_tick(payload)
            else:
                emit_payload = payload

            # 메인 이벤트 루프에 thread-safe하게 emit 스케줄링
            async def _emit(ev=event_name, data=emit_payload, sym=symbol):
                await sio.emit(ev, data)
                if sym:
                    await sio.emit(ev, data, room=f"symbol:{sym}")

            asyncio.run_coroutine_threadsafe(_emit(), main_loop)

        except Exception as e:
            logger.error(f"Kafka bridge error: {e}", exc_info=True)
            time.sleep(1)


# ──────────────────────────────────────────
# ASGI app assembly
# ──────────────────────────────────────────

# Socket.IO ASGI 앱을 FastAPI 위에 마운트
app = socketio.ASGIApp(sio, other_asgi_app=fastapi_app)


@fastapi_app.on_event("startup")
async def startup():
    """Kafka bridge 백그라운드 스레드 시작. 현재 이벤트 루프를 전달."""
    import asyncio
    loop = asyncio.get_running_loop()
    bridge = threading.Thread(target=kafka_bridge_thread, args=(loop,), daemon=True)
    bridge.start()
    logger.info("Kafka → Socket.IO bridge thread started.")
