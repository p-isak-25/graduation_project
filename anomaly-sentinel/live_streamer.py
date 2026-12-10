import time
import uuid
import logging
import pytz
import requests
from datetime import datetime, timezone
import pandas as pd
import yfinance as yf

from anomaly_detector import AnomalyDetector
from kafka_producer import create_producer

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger("LiveStreamer")

US_TICKERS = [
    "NVDA", "AAPL", "MSFT", "AMZN", "GOOGL", 
    "AVGO", "META", "TSLA", "BRK-B", "WMT", 
    "LLY", "JPM", "XOM", "JNJ", "V", 
    "COST", "MA", "ORCL", "MU"
]

KR_TICKERS = [
    # "005930.KS", # 삼성전자
    # "000660.KS", # SK하이닉스
]

CRYPTO_TICKERS = ["BTC-USD"]

TICKERS = US_TICKERS + KR_TICKERS + CRYPTO_TICKERS

class LiveStreamer:
    def __init__(self):
        self.detectors = {
            t: AnomalyDetector(
                z_score_threshold=3.0,
                ma_window=20,
                ma_threshold_percent=3.0,
                volatility_window=20,
                volatility_multiplier=2.5
            ) for t in TICKERS
        }
        self.last_processed = {t: None for t in TICKERS}
        self.last_price = {t: None for t in TICKERS}  # 워밍업 후 강제 발행용
        self.last_volume = {t: 0 for t in TICKERS}
        self.last_change_pct = {t: 0.0 for t in TICKERS}
        self.last_ts_str = {t: None for t in TICKERS}
        
        self.kafka_producer = create_producer(use_mock=False)
        self.session_id = str(uuid.uuid4())
        self.eastern = pytz.timezone('US/Eastern')
        
        # Yahoo Finance 봇 차단 우회를 위한 브라우저 세션
        self.yf_session = requests.Session()
        self.yf_session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
        })
        
        # 카프카 연결 상태 명시적 로깅
        producer_type = type(self.kafka_producer).__name__
        if producer_type == "MockKafkaProducer":
            logger.warning(f"Kafka 연결 실패 -> MockProducer 사용 중 (데이터가 실제로 발행되지 않습니다!)")
        else:
            logger.info(f"Kafka 연결 성공: Real Producer ({producer_type})")

    def is_market_open(self, ticker: str) -> bool:
        now_utc = datetime.now(timezone.utc)
        
        if ticker in CRYPTO_TICKERS:
            return True
            
        if ticker in KR_TICKERS:
            kst = pytz.timezone('Asia/Seoul')
            now_kst = now_utc.astimezone(kst)
            if now_kst.weekday() >= 5:
                return False
            market_start = now_kst.replace(hour=9, minute=0, second=0, microsecond=0)
            market_end = now_kst.replace(hour=15, minute=30, second=0, microsecond=0)
            return market_start <= now_kst <= market_end
        else:
            now_est = now_utc.astimezone(self.eastern)
            if now_est.weekday() >= 5:
                return False
            market_start = now_est.replace(hour=9, minute=30, second=0, microsecond=0)
            market_end = now_est.replace(hour=16, minute=0, second=0, microsecond=0)
            return market_start <= now_est <= market_end

    def _build_anomaly_id(self, ticker, tick_time, price, previous_price, change_percent, anomaly_type):
        seed = "|".join([
            "LIVE",
            ticker,
            tick_time.isoformat(),
            str(anomaly_type),
            f"{price:.6f}",
            f"{previous_price:.6f}",
            f"{change_percent:.6f}",
        ])
        return str(uuid.uuid5(uuid.NAMESPACE_URL, seed))

    def fetch_and_process(self, period="1d", is_warmup=False):
        if not is_warmup:
            active_tickers = []
            skipped_tickers = []
            for t in TICKERS:
                if not self.is_market_open(t):
                    skipped_tickers.append(t)
                else:
                    active_tickers.append(t)
            
            if skipped_tickers:
                logger.info(f"[SKIP] 장 마감으로 {len(skipped_tickers)}개 주식 스킵 ({len(active_tickers)}개 활성)")
        
        for ticker in TICKERS:
            try:
                is_crypto = ticker in CRYPTO_TICKERS
                
                # 워밍업이든 라이브든, 장 닫혔으면 주식은 스킵
                if not self.is_market_open(ticker):
                    continue

                # yfinance API를 통한 1분 단위 데이터 수집
                # 야후파이낸스는 주말에 암호화폐 period="1d" 조회 시 빈 값을 반환하므로 5d로 강제 조회
                fetch_period = "5d" if is_crypto else period
                
                # 재시도 로직 (Yahoo 일시 차단 대비)
                hist = None
                for attempt in range(3):
                    try:
                        hist = yf.Ticker(ticker, session=self.yf_session).history(period=fetch_period, interval="1m", auto_adjust=False)
                        if not hist.empty:
                            break
                        logger.warning(f"[{ticker}] yfinance 빈 응답 (attempt {attempt+1}/3, period={fetch_period})")
                    except Exception as fetch_err:
                        logger.warning(f"[{ticker}] yfinance fetch 실패 (attempt {attempt+1}/3): {fetch_err}")
                    if attempt < 2:
                        time.sleep(2 * (attempt + 1))  # 2초, 4초 대기 후 재시도
                
                if hist is None or hist.empty:
                    logger.warning(f"[{ticker}] yfinance 데이터 최종 실패 (3회 시도 후 포기)")
                    continue
                
                prev_price = None
                total_rows = len(hist)
                new_count = 0
                skip_count = 0
                
                for ts, row in hist.iterrows():
                    ts_utc = ts.astimezone(timezone.utc)
                    
                    # 이미 처리한 타임스탬프는 스킵 (이전 가격만 갱신)
                    if self.last_processed[ticker] and ts_utc <= self.last_processed[ticker]:
                        prev_price = float(row['Close'])
                        skip_count += 1
                        continue
                        
                    price = float(row['Close'])
                    
                    # Volume이 NaN일 경우를 대비한 안전한 형변환
                    vol_val = row.get('Volume', 0)
                    volume = int(vol_val) if pd.notna(vol_val) else 0
                    
                    if prev_price is None:
                        prev_price = float(row['Open'])
                        
                    change_pct = ((price - prev_price) / prev_price * 100.0) if prev_price > 0 else 0.0
                    change_amount = price - prev_price

                    # 이상 탐지기 (AnomalyDetector) 사용
                    detector = self.detectors[ticker]
                    result = detector.detect_all(
                        ticker=ticker,
                        price=price,
                        change_percent=change_pct,
                        is_warmup=is_warmup
                    )
                    
                    self.last_processed[ticker] = ts_utc
                    prev_price = price
                    new_count += 1
                    
                    # 워밍업 시에는 마지막 가격 정보만 저장하고 카프카 발행 안 함
                    if is_warmup:
                        ts_str = ts_utc.isoformat().replace("+00:00", "Z")
                        self.last_price[ticker] = price
                        self.last_volume[ticker] = volume
                        self.last_change_pct[ticker] = change_pct
                        self.last_ts_str[ticker] = ts_str
                        continue
                        
                    # Kafka Publish
                    metadata = {"stream_session_id": self.session_id}
                    ts_str = ts_utc.isoformat().replace("+00:00", "Z")
                    
                    # 매 분마다 stock-prices 토픽으로 실시간 데이터 전송
                    self.kafka_producer.send_price_tick(
                        ticker=ticker,
                        price=price,
                        change_percent=change_pct,
                        timestamp=ts_str,
                        previous_price=price - change_amount,
                        volume=volume,
                        metadata=metadata
                    )
                    logger.info(f"[{ticker}] 가격 발행: ${price:,.2f} ({change_pct:+.4f}%) @ {ts_str}")
                    
                    # 이상 탐지 시 anomaly-event 토픽으로 신호 발생
                    if result.is_anomaly:
                        anomaly_id = self._build_anomaly_id(
                            ticker, ts_utc, price, price - change_amount, change_pct, result.anomaly_type.value
                        )
                        self.kafka_producer.send_anomaly_event(
                            anomaly_id=anomaly_id,
                            ticker=ticker,
                            price=price,
                            previous_price=price - change_amount,
                            change_amount=change_amount,
                            change_percent=change_pct,
                            anomaly_type=result.anomaly_type.value,
                            anomaly_score=result.score,
                            anomaly_message=result.message,
                            details=result.details,
                            timestamp=ts_str,
                            metadata=metadata
                        )
                        logger.info(f"[{ticker}] ANOMALY: {result.message} (score={result.score:.2f})")
                
                # 루프 종료 후 요약 로그
                if is_warmup:
                    logger.info(f"[{ticker}] 워밍업 완료: {total_rows}건 학습, 신규 {new_count}건")
                else:
                    if new_count > 0:
                        logger.info(f"[{ticker}] 처리 완료: 신규 {new_count}건 발행, {skip_count}건 스킵")
                    else:
                        logger.debug(f"[{ticker}] 신규 데이터 없음 ({skip_count}건 스킵)")
                        
            except Exception as e:
                logger.error(f"[{ticker}] 처리 에러: {e}", exc_info=True)

    def _force_publish_latest(self):
        """워밍업 직후 각 티커의 최신 가격 1건을 카프카로 강제 발행"""
        metadata = {"stream_session_id": self.session_id, "force_publish": True}
        published = 0
        
        for ticker in TICKERS:
            price = self.last_price[ticker]
            if price is None:
                continue
                
            ts_str = self.last_ts_str[ticker]
            change_pct = self.last_change_pct[ticker]
            volume = self.last_volume[ticker]
            
            self.kafka_producer.send_price_tick(
                ticker=ticker,
                price=price,
                change_percent=change_pct,
                timestamp=ts_str,
                previous_price=None,
                volume=volume,
                metadata=metadata
            )
            published += 1
            logger.info(f"[{ticker}] 초기 가격 강제 발행: ${price:,.2f} ({change_pct:+.4f}%) @ {ts_str}")
        
        logger.info(f"초기 강제 발행 완료: {published}/{len(TICKERS)}개 티커")

    def warmup(self):
        logger.info(f"워밍업 시작 (5d 데이터로 탐지기 학습, 티커 {len(TICKERS)}개)...")
        self.fetch_and_process(period="5d", is_warmup=True)
        logger.info("워밍업 학습 완료. 최신 가격 강제 발행 시작...")
        self._force_publish_latest()
        logger.info("워밍업 및 초기 발행 모두 완료.")

    def run(self):
        logger.info(f"LiveStreamer 시작 (session={self.session_id})")
        self.warmup()
        logger.info("실시간 스트리밍 루프 진입...")
        
        loop_count = 0
        while True:
            try:
                loop_count += 1
                logger.info(f"--- 루프 #{loop_count} 시작 ---")
                
                self.fetch_and_process(period="1d", is_warmup=False)
                
                # Sleep until next minute boundary
                now = time.time()
                next_minute = ((int(now) // 60) + 1) * 60
                sleep_time = next_minute - now
                logger.info(f"--- 루프 #{loop_count} 완료, {sleep_time:.0f}초 대기 ---")
                time.sleep(sleep_time)
                
            except KeyboardInterrupt:
                logger.info("LiveStreamer 종료 요청 수신...")
                self.kafka_producer.close()
                break
            except Exception as e:
                logger.error(f"메인 루프 에러: {e}", exc_info=True)
                time.sleep(60)

if __name__ == "__main__":
    streamer = LiveStreamer()
    streamer.run()
