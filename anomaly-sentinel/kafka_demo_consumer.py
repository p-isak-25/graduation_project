import os
import json
import logging
import threading
from typing import Callable, Dict, Any, Optional

logger = logging.getLogger(__name__)

class KafkaDemoConsumer:
    """
    Demo UI용 Kafka Consumer
    raw-news, nli-in, absa-out 토픽을 실시간으로 구독합니다.
    """
    
    def __init__(
        self, 
        bootstrap_servers: Optional[str] = None, 
        group_id: str = "anomaly-sentinel",
        topics: list[str] = None
    ):
        self.bootstrap_servers = bootstrap_servers or os.getenv("KAFKA_BOOTSTRAP", "localhost:20000")
        self.group_id = group_id
        self.topics = topics or ["raw-news", "nli-in", "absa-out"]
        
        self.consumer = None
        self._is_running = False
        self._thread = None
        self._callbacks = []

    def register_callback(self, callback: Callable[[str, Dict[str, Any]], None]):
        """
        메시지 수신 시 호출될 콜백 등록.
        콜백 함수는 (topic_name, message_payload_dict) 형태를 받아야 합니다.
        """
        self._callbacks.append(callback)

    def start(self):
        """백그라운드 스레드에서 Consumer 시작"""
        if self._is_running:
            return
            
        try:
            from confluent_kafka import Consumer, KafkaError
        except ImportError:
            logger.warning("confluent_kafka 모듈이 없습니다. 리얼 Consumer를 시작할 수 없습니다.")
            return

        conf = {
            'bootstrap.servers': self.bootstrap_servers,
            'group.id': self.group_id,
            'auto.offset.reset': 'latest',
            'session.timeout.ms': 6000
        }

        try:
            self.consumer = Consumer(conf)
            self.consumer.subscribe(self.topics)
        except Exception as e:
            logger.error(f"Kafka Consumer 초기화 실패: {e}")
            return

        self._is_running = True
        self._thread = threading.Thread(target=self._consume_loop, daemon=True)
        self._thread.start()
        logger.info(f"Kafka Demo Consumer started for topics: {self.topics}")

    def _consume_loop(self):
        while self._is_running:
            try:
                # 1초 타임아웃
                msg = self.consumer.poll(1.0)
                
                if msg is None:
                    continue
                if msg.error():
                    logger.error(f"Consumer error: {msg.error()}")
                    continue

                topic = msg.topic()
                val_bytes = msg.value()
                
                if val_bytes:
                    payload = json.loads(val_bytes.decode('utf-8'))
                    
                    # 콜백 실행
                    for cb in self._callbacks:
                        try:
                            cb(topic, payload)
                        except Exception as e:
                            logger.error(f"Error in Consumer Callback: {e}")

            except Exception as e:
                logger.error(f"Consume loop exception: {e}")

    def stop(self):
        """Consumer 중지 및 리소스 정리"""
        self._is_running = False
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
            
        if self.consumer:
            try:
                self.consumer.close()
            except:
                pass
            self.consumer = None
        logger.info("Kafka Demo Consumer stopped.")
