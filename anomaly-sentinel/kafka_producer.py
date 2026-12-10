"""
Kafka Producer
이상 탐지 이벤트를 Kafka로 발행합니다.
"""

import os
import json
import logging
import uuid
from typing import Dict, Optional
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class KafkaEventProducer:
    """Kafka 이벤트 발행기"""

    def __init__(self, bootstrap_servers: Optional[str] = None, topic: str = "anomaly-event"):
        """
        Args:
            bootstrap_servers: Kafka 서버 주소 (환경변수 KAFKA_BOOTSTRAP에서 가져오거나 직접 지정)
            topic: 이벤트 토픽명
        """
        self.bootstrap_servers = bootstrap_servers or os.getenv("KAFKA_BOOTSTRAP", "localhost:20000")
        self.topic = topic
        self.producer = None
        self._connected = False

    def connect(self) -> bool:
        """Kafka Producer 연결"""
        try:
            from confluent_kafka import Producer

            self.producer = Producer({
                "bootstrap.servers": self.bootstrap_servers,
                "log_level": 0,
                "socket.timeout.ms": 5000,
                "message.timeout.ms": 5000
            })
            self._connected = True
            logger.info(f"Kafka producer connected to {self.bootstrap_servers}")
            return True
        except Exception as e:
            logger.warning(f"Kafka connection failed: {e}")
            self._connected = False
            return False

    def _delivery_report(self, err, msg):
        """메시지 전달 결과 콜백"""
        if err is not None:
            logger.error(f"Kafka 메시지 전달 실패: {err}")
        else:
            logger.debug(f"Kafka 메시지 전달 성공: {msg.topic()} [{msg.partition()}]")

    def _now_iso_utc(self) -> str:
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    def send_price_tick(
        self,
        ticker: str,
        price: float,
        change_percent: float,
        timestamp: Optional[str] = None,
        previous_price: Optional[float] = None,
        volume: Optional[int] = None,
        metadata: Optional[Dict] = None,
        topic: str = "stock-prices"
    ) -> bool:
        """
        실시간 가격 틱 발행

        Args:
            ticker: 티커 심볼
            price: 현재 가격
            change_percent: 직전 대비 변동률
            timestamp: 이벤트 시각 (없으면 현재 UTC)
            previous_price: 직전 가격
            volume: 거래량
            metadata: 추가 추적 정보
            topic: 발행 토픽명
        """
        if not self._connected or self.producer is None:
            logger.warning("Kafka producer가 연결되지 않음 - 가격 틱 발행 건너뜀")
            return False

        if not timestamp:
            timestamp = self._now_iso_utc()

        event = {
            "symbol": ticker,
            "event_time": timestamp,
            "detected_at": self._now_iso_utc(),
            "source": "anomaly-sentinel",
            "data": {
                "price": price,
                "previous_price": previous_price,
                "change_percent": round(change_percent, 4),
                "volume": volume
            },
            "metadata": metadata or {},
            "message": f"[PRICE] {ticker} {price:.2f} ({change_percent:+.2f}%)"
        }

        try:
            self.producer.produce(
                topic,
                value=json.dumps(event, ensure_ascii=False).encode("utf-8"),
                callback=self._delivery_report
            )
            self.producer.flush(timeout=5.0)
            logger.info(f"[{timestamp}] 가격 틱 발행 성공: {ticker} {price:.2f} ({change_percent:+.2f}%)")
            return True
        except Exception as e:
            logger.error(f"가격 틱 발행 실패: {e}")
            return False

    def send_anomaly_event(
        self,
        ticker: str,
        price: float,
        previous_price: float,
        change_amount: float,
        change_percent: float,
        anomaly_type: str,
        anomaly_score: float,
        anomaly_message: str,
        details: Optional[Dict] = None,
        timestamp: Optional[str] = None,
        anomaly_id: Optional[str] = None,
        metadata: Optional[Dict] = None
    ) -> bool:
        """
        이상 탐지 이벤트 발행

        Args:
            ticker: 티커 심볼
            price: 현재 가격
            previous_price: 이전 가격
            change_amount: 변동 금액 ($)
            change_percent: 변동 퍼센트 (%)
            anomaly_type: 이상 탐지 알고리즘 유형
            anomaly_score: 이상 탐지 점수
            anomaly_message: 이상 탐지 메시지
            details: 추가 상세 정보

        Returns:
            전달 성공 여부
        """
        if not self._connected or self.producer is None:
            logger.warning("Kafka producer가 연결되지 않음 - 이벤트 발행 건너뜀")
            return False

        # 변동 방향 결정
        direction = "급등" if change_amount > 0 else "급락"

        # 메시지 생성
        message = f"[{str(anomaly_type).upper()}] {ticker} {direction}: {change_percent:+.2f}% 변동 | 사유: {anomaly_message}"

        # 타임스탬프 결정 (전달받은 것이 없으면 현재 시간 사용)
        if not timestamp:
            timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            
        # 이벤트 ID 결정
        if not anomaly_id:
            anomaly_id = str(uuid.uuid4())

        event = {
            "anomaly_id": anomaly_id,
            "symbol": ticker,
            "event_time": timestamp,
            "detected_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "source": "anomaly-sentinel",
            "data": {
                "price": price,
                "previous_price": previous_price,
                "change_percent": round(change_percent, 4)
            },
            "analysis": {
                "algorithm": anomaly_type,
                "score": round(anomaly_score, 4),
                "details": details or {}
            },
            "metadata": metadata or {},
            "message": message
        }

        try:
            self.producer.produce(
                self.topic,
                value=json.dumps(event, ensure_ascii=False).encode("utf-8"),
                callback=self._delivery_report
            )
            self.producer.flush(timeout=5.0)
            logger.info(f"[{timestamp}] 이벤트 발행 성공: {message}")
            return True
        except Exception as e:
            logger.error(f"이벤트 발행 실패: {e}")
            return False

    def is_connected(self) -> bool:
        """연결 상태 확인"""
        return self._connected

    def close(self):
        """연결 종료"""
        if self.producer is not None:
            self.producer.flush()
            self.producer = None
            self._connected = False
            logger.info("Kafka producer 연결 종료")


class MockKafkaProducer:
    """
    Kafka 연결 불가 시 사용하는 Mock Producer
    이벤트를 로깅만 하고 실제로는 발행하지 않음
    """

    def __init__(self, topic: str = "anomaly-event"):
        self.topic = topic
        self._connected = True  # Mock은 항상 연결 상태로 초기화
        self.event_log = []

    def connect(self) -> bool:
        logger.info("Mock Kafka producer 사용 중 (실제 Kafka 연결 없음)")
        self._connected = True
        return True

    def send_anomaly_event(self, timestamp: Optional[str] = None, anomaly_id: Optional[str] = None, **kwargs) -> bool:
        """이벤트를 로그에 저장"""
        # 타임스탬프 결정
        if not timestamp:
            timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
            
        if not anomaly_id:
            anomaly_id = str(uuid.uuid4())

        ticker = kwargs.get("ticker", "UNKNOWN")
        change_amount = kwargs.get("change_amount", 0)
        change_percent = kwargs.get("change_percent", 0)
        anomaly_type = kwargs.get("anomaly_type", "UNKNOWN")
        anomaly_message = kwargs.get("anomaly_message", "N/A")
        direction = "급등" if change_amount > 0 else "급락"
        message = f"[{str(anomaly_type).upper()}] {ticker} {direction}: {change_percent:+.2f}% 변동 | 사유: {anomaly_message}"

        anomaly_score = kwargs.get("anomaly_score")
        event = {
            "anomaly_id": anomaly_id,
            "symbol": ticker,
            "event_time": timestamp,
            "detected_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "source": "anomaly-sentinel",
            "data": {
                "price": kwargs.get("price"),
                "previous_price": kwargs.get("previous_price"),
                "change_percent": round(change_percent, 4) if change_percent is not None else None
            },
            "analysis": {
                "algorithm": anomaly_type,
                "score": round(anomaly_score, 4) if anomaly_score is not None else None,
                "details": kwargs.get("details", {})
            },
            "metadata": kwargs.get("metadata", {}),
            "message": message
        }
        self.event_log.append(event)

        logger.info(f"[Mock] [{timestamp}] 이벤트 발행: {message}")
        print(f"[Kafka Mock] [{timestamp}] {message}")
        return True

    def send_price_tick(
        self,
        ticker: str,
        price: float,
        change_percent: float,
        timestamp: Optional[str] = None,
        previous_price: Optional[float] = None,
        volume: Optional[int] = None,
        metadata: Optional[Dict] = None,
        topic: str = "stock-prices"
    ) -> bool:
        if not timestamp:
            timestamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

        event = {
            "symbol": ticker,
            "event_time": timestamp,
            "detected_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "source": "anomaly-sentinel",
            "data": {
                "price": price,
                "previous_price": previous_price,
                "change_percent": round(change_percent, 4),
                "volume": volume
            },
            "metadata": metadata or {},
            "message": f"[PRICE] {ticker} {price:.2f} ({change_percent:+.2f}%)"
        }
        self.event_log.append(event)

        logger.info(f"[Mock] [{timestamp}] 가격 틱 발행: {ticker} {price:.2f} ({change_percent:+.2f}%)")
        print(f"[Kafka Mock] [{timestamp}] [PRICE] {ticker} {price:.2f} ({change_percent:+.2f}%)")
        return True

    def is_connected(self) -> bool:
        return self._connected

    def close(self):
        self._connected = False

    def get_recent_events(self, count: int = 10):
        """최근 이벤트 반환"""
        return self.event_log[-count:]


def create_producer(use_mock: bool = False) -> KafkaEventProducer | MockKafkaProducer:
    """
    Producer 팩토리 함수

    Args:
        use_mock: Mock producer 사용 여부

    Returns:
        Producer 인스턴스
    """
    if use_mock:
        producer = MockKafkaProducer()
        producer.connect()
        return producer

    producer = KafkaEventProducer()
    if not producer.connect():
        logger.warning("Kafka 연결 실패 - Mock producer로 대체")
        mock = MockKafkaProducer()
        mock.connect()
        return mock

    return producer
