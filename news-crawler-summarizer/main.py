import os
import json
import logging
import time
import uuid
import socket
from datetime import datetime, timezone
from confluent_kafka import Consumer, Producer
from concurrent.futures import ThreadPoolExecutor

from news_crawler import NewsCrawlerWorker

logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(name)s: %(message)s')
logger = logging.getLogger("news-crawler-svc")

def decode_payload(raw_value):
    if not raw_value:
        return None
    if isinstance(raw_value, str):
        return raw_value
    try:
        return raw_value.decode("utf-8")
    except UnicodeDecodeError:
        return raw_value.decode("utf-8", errors="replace")

def _delivery_report(err, msg):
    if err is not None:
        logger.error(f"Message delivery failed: {err}")
    else:
        logger.debug(f"Message delivered to {msg.topic()} [{msg.partition()}]")

def process_summary_phase(article, symbol, news_id, producer, raw_out_topic, nli_out_topic, summarizer, raw_news_msg):
    """AI 요약을 생성하고 결과를 Kafka 토픽들에 발행하는 백그라운드 작업"""
    try:
        news_title = article.get("title", "No Title")
        raw_content = article.get("summary", "")
        
        # [2단계] OmniRoute AI 요약 생성 (소요시간 측정 포함)
        start_time = time.time()
        summary_result = summarizer.summarize_article(news_title, raw_content, symbol)
        news_duration = round(time.time() - start_time, 4)
        
        if summary_result:
            ai_summary, summary_model = summary_result
        else:
            ai_summary, summary_model = None, None
            
        # AI 성공 시 요약본, 실패 시 원본 그대로 사용
        final_summary = ai_summary if ai_summary else raw_content
        status_flag = "SUMMARIZED" if ai_summary else "COLLECTED"

        if not ai_summary:
            logger.warning(f"OmniRoute summary failed for {news_id}. Using raw content as fallback.")

        # 원본 또는 요약본으로 업데이트된 raw-news 다시 발행
        raw_news_msg["content"] = final_summary
        raw_news_msg["status"] = status_flag
        raw_news_msg["metadata"]["processing_stats"]["news_duration"] = news_duration
        if summary_model:
            raw_news_msg["metadata"]["summary_model"] = summary_model
            
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        raw_news_msg["metadata"]["trace_timestamps"]["summarized_at"] = now_iso

        producer.produce(
            raw_out_topic,
            value=json.dumps(raw_news_msg, ensure_ascii=False).encode("utf-8"),
            callback=_delivery_report
        )

        # NLI 분석용 태스크 발행 (동일한 객체 복사)
        nli_msg = raw_news_msg.copy()
        producer.produce(
            nli_out_topic,
            value=json.dumps(nli_msg, ensure_ascii=False).encode("utf-8"),
            callback=_delivery_report
        )
        producer.flush() # 업데이트본 전송 확정
        logger.info(f"Phase 2 completed for {news_id} (Summary type: {'AI' if ai_summary else 'Fallback'})")
    except Exception as e:
        logger.error(f"Error in background summary phase for {news_id}: {e}", exc_info=True)


def main():
    bootstrap_servers = os.getenv("KAFKA_BOOTSTRAP", "kafka:9092")
    in_topic = os.getenv("KAFKA_IN_TOPIC", "anomaly-event")
    raw_out_topic = os.getenv("KAFKA_RAW_OUT_TOPIC", "raw-news")
    nli_out_topic = os.getenv("KAFKA_NLI_OUT_TOPIC", "nli-in")
    group_id = os.getenv("KAFKA_GROUP_ID", "news-crawler-group")

    logger.info(f"Initializing News Crawler Service with brokers: {bootstrap_servers}")

    consumer = Consumer({
        "bootstrap.servers": bootstrap_servers,
        "group.id": group_id,
        "auto.offset.reset": "latest",
        "socket.timeout.ms": 10000,
        "session.timeout.ms": 10000
    })

    producer = Producer({
        "bootstrap.servers": bootstrap_servers
    })

    consumer.subscribe([in_topic])
    logger.info(f"Subscribed to {in_topic}.")

    from news_crawler import NewsCrawlerWorker
    from news_summarizer import MultiAISummarizer
    
    crawler = NewsCrawlerWorker(data_dir="data")
    summarizer = MultiAISummarizer()
    
    # 중복 발송 방지를 위한 간단한 메모리 캐시 (뉴스 ID 기준)
    sent_news_ids = set()

    # 병렬 처리를 위한 스레드 풀 초기화 (max_workers)
    executor = ThreadPoolExecutor(max_workers=20)

    try:
        while True:
            msg = consumer.poll(1.0)
            if msg is None:
                continue
            if msg.error():
                logger.warning(f"Consumer error: {msg.error()}")
                continue

            try:
                payload_str = decode_payload(msg.value())
                if not payload_str:
                    continue

                event_data = json.loads(payload_str)
                symbol = event_data.get("ticker", event_data.get("symbol", "UNKNOWN"))
                logger.info(f"Received anomaly event for symbol: {symbol}")

                crawl_result = crawler.process_event(event_data)
                articles = crawl_result.get("articles", [])

                logger.info(f"Found {len(articles)} articles for {symbol}. Processing summaries and producing to topics...")

                for article in articles:
                    news_title = article.get("title", "No Title")
                    news_url = article.get("link", "#")
                    raw_content = article.get("summary", "")
                    
                    # stream_session_id를 salt로 사용하여 매 세션마다 고유 ID 생성 (중복 발송 방지 캐시 우회)
                    session_id = event_data.get("metadata", {}).get("stream_session_id", "")

                    # URL + session_id 기반 결정론적 UUID 생성 (세션별 고유성 보장)
                    if news_url and news_url != "#":
                        news_id = str(uuid.uuid5(uuid.NAMESPACE_URL, news_url + session_id))
                    else:
                        news_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, (news_title or "") + session_id))
                    
                    if news_id in sent_news_ids:
                        continue
                    
                    sent_news_ids.add(news_id)

                    # [1단계] 원본 데이터 즉시 발행 (COLLECTED 상태)
                    now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                    
                    raw_news_msg = {
                        "news_id": news_id,
                        "anomaly_id": event_data.get("anomaly_id", ""),
                        "symbol": symbol,
                        "title": news_title,
                        "content": raw_content,
                        "status": "COLLECTED",
                        "nli_result": { "label": None, "score": None, "all_scores": None },
                        "absa_result": { "label": None, "score": None, "all_scores": None },
                        "metadata": {
                            "summary_model": None,
                            "timestamp": article.get("published", ""),
                            "source": article.get("source", "Google News"),
                            "url": news_url,
                            "processing_stats": {
                                "news_duration": None,
                                "nli_duration": None,
                                "absa_duration": None
                            },
                            "trace_timestamps": {
                                "collected_at": now_iso,
                                "summarized_at": None,
                                "nli_processed_at": None,
                                "absa_processed_at": None
                            }
                        }
                    }
                    producer.produce(
                        raw_out_topic,
                        value=json.dumps(raw_news_msg, ensure_ascii=False).encode("utf-8"),
                        callback=_delivery_report
                    )
                    producer.flush() # 즉시 전송하여 대시보드에 원본 먼저 표시
                    logger.info(f"Phase 1: Raw news produced for {news_id} ({news_title[:20]}...)")

                    # [2단계] 백그라운드 스레드에서 AI 요약 및 업데이트 진행 (비동기)
                    executor.submit(
                        process_summary_phase,
                        article,
                        symbol,
                        news_id,
                        producer,
                        raw_out_topic,
                        nli_out_topic,
                        summarizer,
                        raw_news_msg.copy() # 스레드 안전을 위해 복사본 전달
                    )

                logger.info(f"Finished Phase 1 for all {len(articles)} articles for {symbol}. Phase 2 is running in background.")


            except json.JSONDecodeError as e:
                logger.error(f"JSON decode error: {e}")
            except Exception as e:
                logger.error(f"Error processing message: {e}", exc_info=True)

    except KeyboardInterrupt:
        logger.info("Service interrupted by user.")
    finally:
        consumer.close()
        executor.shutdown(wait=True)
        logger.info("Service shutdown completed.")

if __name__ == "__main__":
    time.sleep(5)  # Wait slightly for Kafka to be ready during docker compose up
    main()
