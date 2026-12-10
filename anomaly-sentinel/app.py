"""
Anomaly Sentinel - Streamlit 데모 대시보드
1차 데모 (과거 데이터 스트리밍)
"""

import streamlit as st
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import datetime, timedelta, timezone
import threading
import time
import os
import uuid
import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)
from bs4 import BeautifulSoup

from historical_streamer import HistoricalDataStreamer
from anomaly_detector import AnomalyDetector
from kafka_producer import create_producer
from kafka_demo_consumer import KafkaDemoConsumer

# 페이지 설정
st.set_page_config(
    page_title="Anomaly Sentinel",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# 스크롤 위치 유지 로직
st.components.v1.html(
    """
    <script>
    const parentWindow = window.parent;
    parentWindow.addEventListener('scroll', () => {
        parentWindow.localStorage.setItem('st_scroll_pos', parentWindow.scrollY);
    }, { passive: true });

    function restoreScroll() {
        const savedPos = parentWindow.localStorage.getItem('st_scroll_pos');
        if (savedPos) {
            parentWindow.scrollTo(0, parseInt(savedPos));
        }
    }
    restoreScroll();
    const observer = new MutationObserver(restoreScroll);
    observer.observe(parentWindow.document.body, { childList: true, subtree: true });
    </script>
    """,
    height=0,
)


DEMO_SYMBOL = "MOCK"

SCENARIOS = {
    "GOOGL (Bard AI Error Plunge)": {
        "file_path": "data/GOOGL_1min_2023-02-08.csv",
        "emit_symbol": DEMO_SYMBOL,
    }
}

# ==========================================
# 백그라운드 스레드용 전역 상태 관리
# ==========================================
class BackgroundDemoStore:
    def __init__(self):
        self._lock = threading.Lock()
        self._ticker = ""
        self._scenario_name = ""
        self._stream_session_id = ""
        self._streamer = None
        self._detector = None
        self._kafka_producer = None
        
        self._is_streaming = False
        self._tick_delay = 0.5  # 초 단위
        self._is_finished = False
        
        self._price_data = {
            "timestamps": [],
            "prices": [],
            "change_percents": [],
            "anomalies": []
        }
        self._anomaly_log = []
        self._news_data = pd.DataFrame()
        self._live_news = {}  # { news_id: { ...news_data... } }
        self._last_update = None
        self._thread = None
        
        # Real Kafka 강제 연결
        self._kafka_producer = create_producer(use_mock=False)
        
        # Demo Kafka Consumer
        self._kafka_consumer = KafkaDemoConsumer()
        self._kafka_consumer.register_callback(self._on_kafka_message)
        self._kafka_consumer.start()

    def _on_kafka_message(self, topic: str, payload: dict):
        """Kafka Demo Consumer Callback"""
        news_id = payload.get("news_id")
        if not news_id:
            return
            
        with self._lock:
            if news_id not in self._live_news:
                self._live_news[news_id] = {}
                
            entry = self._live_news[news_id]
            
            # 토픽에 따른 점진적 업데이트
            if topic == "raw-news":
                entry.update({
                    "id": news_id,
                    "anomaly_id": payload.get("anomaly_id"),
                    "created_at": payload.get("metadata", {}).get("timestamp"),
                    "headline": payload.get("title", "No Title"),
                    "content": payload.get("content", ""),
                    "source": payload.get("metadata", {}).get("source", "Unknown"),
                    "url": payload.get("metadata", {}).get("url", "#"),
                    "status": payload.get("status", "COLLECTED"),
                    "summary_model": payload.get("metadata", {}).get("summary_model")
                })
            elif topic == "nli-in":
                entry.update({
                    "summary": payload.get("content", ""),
                    "status": payload.get("status", "SUMMARIZED")
                })
                summary_model = payload.get("metadata", {}).get("summary_model")
                if summary_model:
                    entry["summary_model"] = summary_model
            elif topic == "absa-out":
                # Worker가 이전 단계를 복사하며 구식 상태(SUMMARIZED 등)를 유지할 수 있으므로, 
                # absa-out 토픽에서 명시적 DROPPED가 아니면 DONE으로 강제함
                status = payload.get("status")
                if status != "DROPPED" and status != "NLI_DROPPED":
                    status = "DONE"
                    
                entry.update({
                    "status": status
                })
                
                if status == "DONE":
                    entry.update({
                        "absa_label": payload.get("absa_result", {}).get("label"),
                        "absa_all_scores": payload.get("absa_result", {}).get("all_scores", {}),
                        "nli_score": payload.get("nli_result", {}).get("score", 0.0)
                    })
                elif status == "DROPPED" or status == "NLI_DROPPED":
                    entry.update({
                        "nli_score": payload.get("nli_result", {}).get("score", 0.0)
                    })
            
            self._last_update = datetime.now()

    def _now_iso_utc(self) -> str:
        return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

    def _build_event_metadata(self, tick: dict, is_warmup: bool, tick_time: datetime) -> Dict[str, object]:
        return {
            "stream_session_id": self._stream_session_id
        }

    def _build_anomaly_id(
        self,
        display_symbol: str,
        tick_time: datetime,
        price: float,
        previous_price: float,
        change_percent: float,
        anomaly_type: str,
    ) -> str:
        seed = "|".join([
            self._scenario_name or "",
            display_symbol or "",
            tick_time.isoformat(),
            str(anomaly_type),
            f"{price:.6f}",
            f"{previous_price:.6f}",
            f"{change_percent:.6f}",
        ])
        return str(uuid.uuid5(uuid.NAMESPACE_URL, seed))

    def load_scenario(
        self,
        file_path: str,
        scenario_name: Optional[str] = None,
        emit_symbol: Optional[str] = None,
    ):
        """시나리오 로드 및 웜업 데이터 처리"""
        with self._lock:
            self._streamer = HistoricalDataStreamer(file_path)
            self._ticker = emit_symbol or self._streamer.ticker or "UNKNOWN"
            self._scenario_name = scenario_name or self._ticker
            self._stream_session_id = str(uuid.uuid4())
            
            # DB 및 프론트엔드 상태 리셋 API 호출 (Synchronous)
            try:
                import requests
                # Docker 내부 네트워크 주소 사용 (Port 8000)
                resp = requests.delete(f"http://epoch-pulse-realtime-gateway:8000/api/symbols/{self._ticker}/clear", timeout=5.0)
                if resp.status_code == 200:
                    logger.info(f"Successfully cleared DB data for {self._ticker} via API")
                else:
                    logger.warning(f"Failed to clear data for {self._ticker}: HTTP {resp.status_code}")
            except Exception as e:
                logger.error(f"Error calling clear API: {e}")
            
            self._detector = AnomalyDetector(
                z_score_threshold=3.0,
                ma_window=20,
                ma_threshold_percent=3.0,
                volatility_window=20,
                volatility_multiplier=2.5
            )
            
            # 데이터 초기화
            self._price_data = {
                "timestamps": [],
                "prices": [],
                "change_percents": [],
                "anomalies": []
            }
            self._anomaly_log = []
            self._is_streaming = False
            self._is_finished = False
            self._live_news = {}
            self._last_update = datetime.now()
            
            # 뉴스 데이터 로드 비활성화 (순수 Kafka 기반으로 변경)
            self._news_data = pd.DataFrame()
                
            # Warm-up (초기 260캔들 - 약 2/3일치)
            warmup_ticks = self._streamer.get_warmup_data(window=260)
            for tick in warmup_ticks:
                self._process_tick(tick, is_warmup=True)
                
            self._last_update = datetime.now()

    def set_speed(self, ticks_per_sec: float):
        self._tick_delay = 1.0 / ticks_per_sec if ticks_per_sec > 0 else 1.0

    def start_stream(self):
        with self._lock:
            if not self._streamer or self._streamer.is_finished():
                return
            self._is_streaming = True

    def pause_stream(self):
        with self._lock:
            self._is_streaming = False

    def is_streaming(self):
        return self._is_streaming

    def start_thread(self):
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._worker_loop, daemon=True)
        self._thread.start()

    def _worker_loop(self):
        while True:
            # 락을 짧게 잡기 위해 로컬 변수로 복사
            with self._lock:
                streaming = self._is_streaming
                streamer = self._streamer
                delay = self._tick_delay

            if streaming and streamer:
                tick = None
                with self._lock:
                    tick = streamer.get_next_tick()
                    if tick is None:
                        self._is_streaming = False
                        self._is_finished = True
                
                if tick:
                    with self._lock:
                        self._process_tick(tick, is_warmup=False)
                    time.sleep(delay)
                else:
                    time.sleep(0.5)
            else:
                time.sleep(0.5)

    def _process_tick(self, data: dict, is_warmup: bool):
        tick_time = datetime.fromisoformat(data["timestamp"])
        price = data["price"]
        change_pct = data["change_percent"]
        ticker = self._ticker or data["ticker"]
        
        result = self._detector.detect_all(
            ticker=ticker,
            price=price,
            change_percent=change_pct,
            is_warmup=is_warmup
        )
        
        pd = self._price_data
        pd["timestamps"].append(tick_time)
        pd["prices"].append(price)
        pd["change_percents"].append(change_pct)
        metadata = self._build_event_metadata(data, is_warmup, tick_time)

        # Keep the price history complete in Kafka so DB replay stays idempotent.
        self._kafka_producer.send_price_tick(
            ticker=ticker,
            price=price,
            change_percent=change_pct,
            timestamp=data.get("timestamp"),
            previous_price=data.get("previous_price", price),
            volume=data.get("volume"),
            metadata=metadata,
        )
        
        # 웜업이 아니며 이상 탐지가 발생했을 때만 Alert / Kafka
        if result.is_anomaly and not is_warmup:
            anomaly_id = self._build_anomaly_id(
                display_symbol=ticker,
                tick_time=tick_time,
                price=price,
                previous_price=data.get("previous_price", price),
                change_percent=change_pct,
                anomaly_type=result.anomaly_type.value,
            )
            pd["anomalies"].append({
                "id": anomaly_id,
                "timestamp": tick_time,
                "price": price,
                "change_percent": change_pct,
                "type": result.anomaly_type.value,
                "score": result.score,
                "message": result.message
            })
            
            # Kafka 이벤트 송출
            self._kafka_producer.send_anomaly_event(
                anomaly_id=anomaly_id,
                ticker=ticker,
                price=price,
                previous_price=data.get("previous_price", price),
                change_amount=data.get("change_amount", 0.0),
                change_percent=change_pct,
                anomaly_type=result.anomaly_type.value,
                anomaly_score=result.score,
                anomaly_message=result.message,
                details=result.details,
                timestamp=data.get("timestamp"),
                metadata=metadata,
            )
            
            self._anomaly_log.insert(0, {
                "timestamp": tick_time.strftime("%Y-%m-%d %H:%M:%S"),
                "ticker": ticker,
                "price": price,
                "change_percent": change_pct,
                "anomaly_type": result.anomaly_type.value,
                "message": result.message
            })
            
            
        # 최대 975개 유지 (약 2.5일치 분봉)
        if len(pd["timestamps"]) > 975:
            pd["timestamps"] = pd["timestamps"][-975:]
            pd["prices"] = pd["prices"][-975:]
            pd["change_percents"] = pd["change_percents"][-975:]
            
            # 차트 범위를 벗어난 이상치(Anomaly) 데이터 제거
            cutoff_time = pd["timestamps"][0]
            pd["anomalies"] = [a for a in pd["anomalies"] if a["timestamp"] >= cutoff_time]
            
        self._last_update = datetime.now()

    def update_thresholds(self, z_score: float, ma_pct: float, vol_mult: float, 
                          enable_z_score: bool, enable_ma: bool, enable_volatility: bool):
        with self._lock:
            if self._detector:
                self._detector.z_score_threshold = z_score
                self._detector.ma_threshold_percent = ma_pct
                self._detector.volatility_multiplier = vol_mult
                self._detector.enable_z_score = enable_z_score
                self._detector.enable_ma = enable_ma
                self._detector.enable_volatility = enable_volatility
                
    def disconnect_kafka(self):
        """Kafka 연결 강제 해제 및 Mock 모드 전환"""
        with self._lock:
            if self._kafka_producer:
                self._kafka_producer.close()
            # Mock 모드로 전환
            self._kafka_producer = create_producer(use_mock=True)
            logger.info("Kafka connection manually disconnected. Switched to Mock mode.")

    def reconnect_kafka(self):
        """실제 Kafka 서버로 재연결 시도"""
        with self._lock:
            if self._kafka_producer:
                self._kafka_producer.close()
            # 실제 Kafka 연결 시도
            self._kafka_producer = create_producer(use_mock=False)
            logger.info("Attempting to reconnect to real Kafka server.")
                
    def get_data(self):
        with self._lock:
            # Mock 여부 확인 (KafkaEventProducer가 아님을 확인)
            is_mock = False
            if self._kafka_producer:
                from kafka_producer import MockKafkaProducer
                if isinstance(self._kafka_producer, MockKafkaProducer):
                    is_mock = True
            
            return {
                "ticker": self._ticker,
                "scenario_name": self._scenario_name,
                "stream_session_id": self._stream_session_id,
                "streaming": self._is_streaming,
                "finished": self._is_finished,
                "price_data": self._price_data.copy(),
                "anomaly_log": self._anomaly_log.copy(),
                "news": self.get_news_for_anomalies(),
                "progress": self._streamer.get_progress() if self._streamer else 0.0,
                "kafka_connected": self._kafka_producer.is_connected() if self._kafka_producer else False,
                "is_mock": is_mock
            }

    def get_news_for_anomalies(self, start_time: datetime = None, end_time: datetime = None):
        """이상치 시점 기준 ±20분 범위의 뉴스 필터링 (순수 라이브 뉴스)"""
        # 1. 범위 설정
        merged_ranges = []
        if start_time and end_time:
            merged_ranges = [(start_time - timedelta(minutes=20), end_time + timedelta(minutes=20))]
        elif self._price_data["anomalies"]:
            ranges = []
            for a in self._price_data["anomalies"]:
                t = a["timestamp"]
                ranges.append((t - timedelta(minutes=20), t + timedelta(minutes=20)))
                
            ranges.sort()
            if ranges:
                curr_start, curr_end = ranges[0]
                for next_start, next_end in ranges[1:]:
                    if next_start <= curr_end:
                        curr_end = max(curr_end, next_end)
                    else:
                        merged_ranges.append((curr_start, curr_end))
                        curr_start, curr_end = next_start, next_end
                merged_ranges.append((curr_start, curr_end))
        
        if not merged_ranges: return []
        
        # 2. 라이브 뉴스 필터링
        filtered_news = []
        seen_ids = set()
        
        for start, end in merged_ranges:
            start_ts = pd.Timestamp(start).tz_localize(None)
            end_ts = pd.Timestamp(end).tz_localize(None)
            
            for news_id, lnews in self._live_news.items():
                if news_id in seen_ids:
                    continue
                
                l_time_str = lnews.get("created_at")
                if not l_time_str: continue
                
                try:
                    l_time = pd.Timestamp(l_time_str).tz_localize(None)
                    if start_ts <= l_time <= end_ts:
                        filtered_news.append({
                            "id": news_id,
                            "created_at": l_time.strftime("%Y-%m-%d %H:%M:%S"),
                            "headline": lnews.get("headline", "No Title"),
                            "content": lnews.get("content", ""),
                            "summary": lnews.get("summary", ""),
                            "source": lnews.get("source", "Unknown"),
                            "url": lnews.get("url", "#"),
                            "status": lnews.get("status", "COLLECTED"),
                            "absa_label": lnews.get("absa_label"),
                            "absa_all_scores": lnews.get("absa_all_scores", {}),
                            "nli_score": lnews.get("nli_score", 0.0),

                            "summary_model": lnews.get("summary_model")
                        })
                        seen_ids.add(news_id)
                except:
                    continue
        
        filtered_news.sort(key=lambda x: x['created_at'], reverse=False)
        return filtered_news

    def get_clustered_anomalies(self, price_data, window_minutes=15):
        """이상치를 15분 단위로 그룹화하고 뉴스가 있는 그룹을 식별"""
        anomalies = price_data.get("anomalies", [])
        if not anomalies:
            return []
            
        # 시간순 정렬
        sorted_anoms = sorted(anomalies, key=lambda x: x["timestamp"])
        
        clusters = []
        if not sorted_anoms:
            return []
            
        current_cluster = [sorted_anoms[0]]
        for next_anom in sorted_anoms[1:]:
            if (next_anom["timestamp"] - current_cluster[0]["timestamp"]).total_seconds() <= window_minutes * 60:
                current_cluster.append(next_anom)
            else:
                clusters.append(current_cluster)
                current_cluster = [next_anom]
        clusters.append(current_cluster)
        
        results = []
        for cluster in clusters:
            # 가장 높은 스코어를 가진 이상치를 대표로 선정
            rep = max(cluster, key=lambda x: x.get("score", 0))
            
            # 클러스터 범위 (첫 이상치 ~ 마지막 이상치의 ±20분)
            start_time = cluster[0]["timestamp"] - timedelta(minutes=20)
            end_time = cluster[-1]["timestamp"] + timedelta(minutes=20)
            
            # 해당 범위에 뉴스가 있는지 확인 (순수 라이브 뉴스)
            has_news = False
            for lnews in self._live_news.values():
                l_time_str = lnews.get("created_at")
                if l_time_str:
                    try:
                        l_time = pd.Timestamp(l_time_str).tz_localize(None)
                        if pd.Timestamp(start_time).tz_localize(None) <= l_time <= pd.Timestamp(end_time).tz_localize(None):
                            has_news = True
                            break
                    except:
                        pass
            
            results.append({
                "representative": rep,
                "all_anomalies": cluster,
                "has_news": has_news,
                "start_time": cluster[0]["timestamp"],
                "end_time": cluster[-1]["timestamp"]
            })
            
        return results


@st.cache_resource
def get_store():
    store = BackgroundDemoStore()
    store.start_thread()
    # 앱 시작 시 기본 시나리오 로드 안 함 (사용자 대기)
    return store

store = get_store()

# 세션 상태 초기화
if "expanded_news" not in st.session_state:
    st.session_state.expanded_news = set()

if "selected_anomaly_time" not in st.session_state:
    st.session_state.selected_anomaly_time = None


def render_chart(ticker: str, price_data: dict, progress: float):
    """라이브 스타일 차트 렌더링"""
    if not ticker or len(price_data["timestamps"]) < 2:
        return go.Figure()
        
    fig = make_subplots(
        rows=2, cols=1,
        row_heights=[0.75, 0.25],
        vertical_spacing=0.08,
        shared_xaxes=True
    )
    
    # 시간축의 야간/주말 공백을 제거하기 위해 datetime을 문자열로 포맷팅
    # 문자열 리스트를 x축에 매핑하면 Plotly가 이를 Category 타입으로 간주하여 간격을 촘촘히 렌더링함
    x_labels = [t.strftime("%m-%d %H:%M") for t in price_data["timestamps"]]

    # Price Line
    fig.add_trace(
        go.Scatter(
            x=x_labels,
            y=price_data["prices"],
            mode="lines",
            name="Price",
            line=dict(color="#87CEEB", width=3)
        ),
        row=1, col=1
    )

    # Anomalies
    if price_data["anomalies"]:
        # 1. 기본 이상치 마커 (작은 원)
        ax = [a["timestamp"].strftime("%m-%d %H:%M") for a in price_data["anomalies"]]
        ay = [a["price"] for a in price_data["anomalies"]]
        atypes = [a["type"] for a in price_data["anomalies"]]
        
        color_map = {
            "z-score": "#ff1744",
            "moving-average": "#ff9800",
            "volatility": "#ffeb3b"
        }
        colors = [color_map.get(t, "#ffffff") for t in atypes]
        
        fig.add_trace(
            go.Scatter(
                x=ax, y=ay,
                mode="markers",
                name="Anomaly Detected",
                marker=dict(color=colors, size=10, symbol="circle-open", line=dict(width=2)),
                text=atypes,
                hoverinfo="skip" # 별 아이콘 클릭을 방해하지 않도록 상호작용 비활성화 (skip)
            ),
            row=1, col=1
        )

        # 2. 뉴스 연동 클러스터 대표 마커 (노란색 별)
        clustered = store.get_clustered_anomalies(price_data)
        news_clusters = [c for c in clustered if c["has_news"]]
        
        if news_clusters:
            snx = [c["representative"]["timestamp"].strftime("%m-%d %H:%M") for c in news_clusters]
            sny = [c["representative"]["price"] for c in news_clusters]
            sids = [c["representative"]["timestamp"].isoformat() for c in news_clusters]
            
            fig.add_trace(
                go.Scatter(
                    x=snx, y=sny,
                    mode="markers",
                    name="News Insight Available",
                    marker=dict(color="#FFD700", size=26, symbol="star"),
                    text="Click for News Insight",
                    ids=sids, # 클릭 시 식별을 위한 ID
                    hoverinfo="text"
                ),
                row=1, col=1
            )
        # 3. 시각적으로 선택된 지점 강조 (하이라이트 레이어: 차트-드롭다운 동기화용)
        selected_time = st.session_state.get("selected_anomaly_time")
        if selected_time:
            # 필터링하여 선택된 지점의 데이터 찾기
            selected_match = [c for c in clustered if c["representative"]["timestamp"].isoformat() == selected_time]
            if selected_match:
                target = selected_match[0]["representative"]
                fig.add_trace(
                    go.Scatter(
                        x=[target["timestamp"].strftime("%m-%d %H:%M")],
                        y=[target["price"]],
                        mode="markers",
                        name="Selected Highlight",
                        marker=dict(
                            color="rgba(0, 255, 255, 0.2)", 
                            size=50, 
                            symbol="circle", 
                            line=dict(color="#00ffff", width=3)
                        ),
                        hoverinfo="skip"
                    ),
                    row=1, col=1
                )


    # % Change

    # % Change
    colors = ["#00e676" if c >= 0 else "#ff1744" for c in price_data["change_percents"]]
    fig.add_trace(
        go.Bar(
            x=x_labels,
            y=price_data["change_percents"],
            name="1m Change %",
            marker_color=colors
        ),
        row=2, col=1
    )

    fig.update_layout(
         uirevision=ticker, # 스트리밍 중 UI 상태(줌, 선택 등) 보존
         height=550,
         margin=dict(l=20, r=20, t=30, b=20),
         template="plotly_dark",
         showlegend=False,
         title=f"<b>{ticker}</b> Live Session"
    )
    
    # x축 강제 카테고리 지정 및 라벨 기울기 조정
    fig.update_xaxes(type='category', showgrid=False, tickangle=-45, nticks=10)
    fig.update_yaxes(showgrid=True, gridcolor='rgba(255,255,255,0.1)')
    
    return fig


def render_anomaly_insights(ticker, price_data, selected_time_iso):
    """선택된 이상치 클러스터에 대한 상세 뉴스 인사이트 패널 (뉴스 탭 기능 통합)"""
    if not selected_time_iso:
        return
        
    try:
        target_time = datetime.fromisoformat(selected_time_iso)
    except:
        return

    # 클러스터 찾기
    clustered = store.get_clustered_anomalies(price_data)
    target_cluster = None
    for c in clustered:
        # 멤버 중 하나라도 클릭된 타임스탬프와 일치하는지 확인 (대표자가 바뀌어도 유지되도록)
        if any(a["timestamp"] == target_time for a in c["all_anomalies"]):
            target_cluster = c
            break
    
    if not target_cluster:
        return

    st.markdown(f"### 💡 Anomaly Insight: {target_time.strftime('%H:%M')}")
    
    col_info, col_news = st.columns([1, 2])
    
    with col_info:
        with st.container(border=True):
            st.markdown("#### **Information**")
            st.write(f"**Ticker:** {ticker}")
            st.write(f"**Anomaly Type:** {target_cluster['representative']['type']}")
            st.write(f"**Cluster Period:** {target_cluster['start_time'].strftime('%H:%M')} ~ {target_cluster['end_time'].strftime('%H:%M')}")
            st.write(f"**Max Score:** {target_cluster['representative'].get('score', 0):.2f}")
            st.divider()
            
            # 클러스터 내 종합 진행 상태 (Live 뉴스 기준)
            news_subset = store.get_news_for_anomalies(
                target_cluster["start_time"], 
                target_cluster["end_time"]
            )
            
            if not news_subset:
                st.info("No News associated.")
            else:
                total = len(news_subset)
                collected = sum(1 for n in news_subset if n.get("status") == "COLLECTED")
                summarized = sum(1 for n in news_subset if n.get("status") == "SUMMARIZED")
                absa_done = sum(1 for n in news_subset if n.get("status") == "DONE")
                
                st.write(f"**Live News Pipeline**")
                st.markdown(f"📥 수집됨: {collected}건\n\n📝 요약됨: {summarized}건\n\n🤖 분석완료: {absa_done}건")

    with col_news:
        # 해당 클러스터 범위(±20분)의 뉴스 전체 필터링
        news_subset = store.get_news_for_anomalies(
            target_cluster["start_time"], 
            target_cluster["end_time"]
        )
        
        if news_subset:
            # 1. 정렬 로직 구현
            # 이상치의 방향 결정 (급등: POSITIVE, 급락: NEGATIVE)
            rep_change = target_cluster['representative'].get('change_percent', 0)
            target_label = "POSITIVE" if rep_change >= 0 else "NEGATIVE"
            
            # 1. 가중치 기반 정렬 로직 구현
            W_NLI = 0.4
            W_SENT = 0.6
            
            processed_news = []
            for n in news_subset:
                status = n.get("status", "COLLECTED")
                nli_score = n.get("nli_score", 0.0)
                
                # 방향성에 맞는 감성 점수 추출
                scores = n.get("absa_all_scores", {})
                if target_label == "POSITIVE":
                    sent_score = scores.get("Positive", scores.get("positive", 0.0))
                else:
                    sent_score = scores.get("Negative", scores.get("negative", 0.0))
                
                # 가중 합산 점수 계산
                combined_score = (nli_score * W_NLI) + (sent_score * W_SENT)
                
                # 정렬 키: (상태 우선순위, 점수 desc)
                # DONE(0) > Others(1) > DROPPED(2)
                status_priority = 0 if status == "DONE" else 2 if status == "DROPPED" else 1
                
                processed_news.append({
                    **n,
                    "combined_score": combined_score,
                    "sort_key": (status_priority, -combined_score)
                })
            
            processed_news.sort(key=lambda x: x["sort_key"])
            
            # 2. UI 렌더링
            # 상단 핵심 인사이트 (1순위 뉴스)
            primary = processed_news[0]
            st.markdown("#### 🎯 **Primary Analysis Result**")
            
            with st.container(border=True):
                st.write(f"**{primary['created_at']}** | {primary['source']}")
                st.markdown(f"#### {primary['headline']}")
                
                # 감성 및 관련성 요약
                p_col1, p_col2 = st.columns([1, 1])
                with p_col1:
                    status = primary.get("status", "COLLECTED")
                    if status == "DONE":
                        label = primary.get("absa_label") or "UNKNOWN"
                        score = primary.get("nli_score", 0.0)
                        
                        color = "#00e676" if str(label).upper() == "POSITIVE" else "#ff1744" if str(label).upper() == "NEGATIVE" else "#757575"
                        st.markdown(f"**Sentiment:** <span style='color:{color}; font-weight:bold;'>{label}</span>", unsafe_allow_html=True)
                        st.markdown(f"**Relevance:** `{score:.2%}`")
                    elif status == "DROPPED":
                        st.markdown(f"**Status:** <span style='color:#757575; font-weight:bold;'>분석 제외</span>", unsafe_allow_html=True)
                        st.markdown(f"**Relevance:** `{primary.get('nli_score', 0.0):.2%}`")
                    else:
                        st.info("분석 진행 중...")

                with p_col2:
                    if primary.get("absa_all_scores"):
                        scores = primary["absa_all_scores"]
                        pos = scores.get("Positive", scores.get("positive", 0))
                        neu = scores.get("Neutral", scores.get("neutral", 0))
                        neg = scores.get("Negative", scores.get("negative", 0))
                        st.progress(pos, text=f"Positive {pos:.1%}")
                        st.progress(neu, text=f"Neutral {neu:.1%}")
                        st.progress(neg, text=f"Negative {neg:.1%}")

                if primary.get("status") == "DROPPED":
                    nli_score = primary.get("nli_score", 0.0)
                    st.warning(f"⚠️ **분석 제외:** 연관성 점수 미달 (NLI Score: {nli_score:.2%})")
                elif primary.get("summary"):
                    st.info(f"**AI 요약:** {primary['summary']}")
                    if primary.get("summary_model"):
                        st.caption(f"Summary Model: `{primary['summary_model']}`")
                
                if st.button("Read Full Story", key=f"primary_btn_{primary['id']}", use_container_width=True):
                    st.session_state.expanded_news.add(primary['id'])
                    st.rerun()

            # 나머지 뉴스 리스트
            if len(processed_news) > 1:
                st.divider()
                st.markdown("#### 📰 **Related News**")
                
                for i, n in enumerate(processed_news[1:]):
                    news_id = n['id']
                    is_expanded = news_id in st.session_state.expanded_news

                    # 🚫 이모지 추가 및 글자 수 제한 확대 (너비의 약 80% 수준인 100자로 상향)
                    status_emoji = "🚫 " if n.get("status") == "DROPPED" else ""
                    headline_truncated = n['headline'][:100] + "..." if len(n['headline']) > 100 else n['headline']
                    expander_label = f"{status_emoji}{n['created_at']} | {headline_truncated}"

                    with st.expander(expander_label, expanded=is_expanded):
                        source_text = n.get('source', 'Unknown')
                        rel_score = n.get('nli_score', 0.0)
                        
                        meta_info = f"**Source:** {source_text} &nbsp;|&nbsp; **Relevance:** `{rel_score:.2%}`"
                        
                        if n.get("status") == "DROPPED":
                            st.markdown(meta_info, unsafe_allow_html=True)
                            nli_score = n.get("nli_score", 0.0)
                            st.markdown(f"🚫 **분석 제외:** 연관성 점수 미달 (NLI Score: {nli_score:.2%})")
                        elif n.get("absa_label") and n.get("absa_all_scores"):
                            scores = n.get("absa_all_scores")
                            pos = scores.get("Positive", scores.get("positive", 0))
                            neu = scores.get("Neutral", scores.get("neutral", 0))
                            neg = scores.get("Negative", scores.get("negative", 0))
                            
                            meta_info += f" &nbsp;|&nbsp; **Pos:** `{pos:.1%}` &nbsp;|&nbsp; **Neu:** `{neu:.1%}` &nbsp;|&nbsp; **Neg:** `{neg:.1%}`"
                            st.markdown(meta_info, unsafe_allow_html=True)
                            
                            if is_expanded:
                                st.progress(pos, text=f"Positive {pos:.1%}")
                                st.progress(neu, text=f"Neutral {neu:.1%}")
                                st.progress(neg, text=f"Negative {neg:.1%}")
                        else:
                            st.markdown(meta_info, unsafe_allow_html=True)
                        
                        if n.get("summary"):
                            st.info(f"**AI 요약:** {n['summary']}")
                            if n.get("summary_model"):
                                st.caption(f"Summary Model: `{n['summary_model']}`")
                        else:
                            st.write(n['content'][:300] + "...")
                        
                        if n['url'] != '#':
                            st.link_button("View Original", n['url'])
        else:
            st.info("이 시점의 관련 뉴스가 없습니다.")


# ==========================================
# UI Layout
# ==========================================

st.title("Epoch Pulse. - 1st Demo")

# 네비게이션 상태 초기화
if "main_nav" not in st.session_state:
    st.session_state.main_nav = "🚀 Demo Interface"

menu_options = ["🚀 Demo Interface", "⚙️ Admin Control"]
active_tab = st.segmented_control(
    "Navigation", 
    options=menu_options, 
    key="main_nav", 
    label_visibility="collapsed"
)

# 선택된 탭에 따른 화면 렌더링
if active_tab == "🚀 Demo Interface":
    data = store.get_data()
    
    if not data["ticker"]:
        st.info("💡 Admin Control에서 시나리오를 로드하고 Start를 눌러주세요.")
    else:
        @st.fragment
        def render_demo_ui():
            # 최신 데이터 및 자동 새로고침 설정
            data = store.get_data()

            # Demo Interface에 있을 때는 데이터 갱신을 위해 항상 새로고침 유지 (1초 주기)
            from streamlit_autorefresh import st_autorefresh
            st_autorefresh(interval=1000, key="demo_ui_refresh")

            col_chart, col_feed = st.columns([7, 3])
            
            with col_chart:
                # 1. 데이터 준비 및 차트 렌더링
                clustered = store.get_clustered_anomalies(data["price_data"])
                news_cluster_times = [None] + [c["representative"]["timestamp"].isoformat() for c in clustered if c["has_news"]]
                
                fig = render_chart(data["ticker"], data["price_data"], data["progress"])
                selection = st.plotly_chart(fig, use_container_width=True, on_select="rerun", key="main_chart")
                
                # 2. 차트 클릭 처리
                if selection and "selection" in selection and "points" in selection["selection"]:
                    points = selection["selection"]["points"]
                    valid_points = [p for p in points if p.get("id")]
                    if valid_points:
                        point_id = valid_points[0].get("id")
                        if point_id != st.session_state.get("selected_anomaly_time"):
                            st.session_state.selected_anomaly_time = point_id
                            st.session_state.anomaly_selector = point_id
                            st.rerun()

                # 3. 이상치 선택 드롭다운
                if len(news_cluster_times) > 1:
                    current_time = st.session_state.get("selected_anomaly_time")
                    try:
                        default_idx = news_cluster_times.index(current_time)
                    except (ValueError, IndexError):
                        default_idx = 0
                    
                    selected_from_dropdown = st.selectbox(
                        "🔍 Select Anomaly for News Insight",
                        options=news_cluster_times,
                        index=default_idx,
                        format_func=lambda x: datetime.fromisoformat(x).strftime("%H:%M:%S") if x else "Choose an anomaly point...",
                        key="anomaly_selector"
                    )
                    if selected_from_dropdown != st.session_state.selected_anomaly_time:
                        st.session_state.selected_anomaly_time = selected_from_dropdown
                        st.rerun()

                # 4. 인사이트 패널 (데이터와 실시간 동기화)
                if st.session_state.get("selected_anomaly_time"):
                    render_anomaly_insights(data["ticker"], data["price_data"], st.session_state.selected_anomaly_time)
                elif data["price_data"]["anomalies"]:
                    st.caption("💡 차트 위의 노란색 별 아이콘을 클릭하거나 상단 드롭다운에서 이상치를 선택하여 뉴스 분석을 확인하세요.")
            
            with col_feed:
                # 컴팩트 메트릭
                st.markdown("""
                    <style>
                    [data-testid="stMetricValue"] { font-size: 1.2rem !important; }
                    [data-testid="stMetricLabel"] { font-size: 0.8rem !important; }
                    </style>
                """, unsafe_allow_html=True)
                
                curr_price = data["price_data"]["prices"][-1] if data["price_data"]["prices"] else 0.0
                change = data["price_data"]["change_percents"][-1] if data["price_data"]["change_percents"] else 0.0
                anomalies_count = len(data["price_data"]["anomalies"])
                status_label = "🟢 Live" if data["streaming"] else "🛑 Off"

                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Ticker", data["ticker"])
                m2.metric("Price", f"${curr_price:,.1f}", f"{change:+.1f}%")
                m3.metric("Alerts", anomalies_count)
                m4.metric("Status", status_label)

                st.divider()
                st.markdown("### 🚨 Anomaly Feed")
                if data["anomaly_log"]:
                    for log in data["anomaly_log"][:4]:
                        with st.container(border=True):
                            st.markdown(f"**{log['timestamp']}** | {log['ticker']}")
                            st.markdown(f"**🔥 {log['message']}**")
                else:
                    st.info("No anomalies detected yet. Monitoring stream...")

        # 프래그먼트 실행
        render_demo_ui()
        

# --- Admin Control ---
elif active_tab == "⚙️ Admin Control":
    data = store.get_data()
    
    col_set, col_play, col_algo = st.columns(3)
    
    with col_set:
        st.subheader("1. 시나리오 준비")
        scenario_select = st.selectbox("Historical Event 선택", list(SCENARIOS.keys()), index=0)
        
        if st.button("Load Scenario (데이터 로드 & 웜업)", type="primary"):
            scenario_config = SCENARIOS[scenario_select]
            store.load_scenario(
                scenario_config["file_path"],
                scenario_name=scenario_select,
                emit_symbol=scenario_config.get("emit_symbol"),
            )
            st.session_state.selected_anomaly_time = None
            st.session_state.expanded_news = set()
            if "anomaly_selector" in st.session_state:
                del st.session_state["anomaly_selector"]
            st.success(f"{scenario_select} 데이터 로드 완료.")
            st.rerun()
            
        st.caption("Load 버튼을 누르면 이전에 스트리밍되던 차트가 리셋되고 초기 웜업 상태가 됩니다.")
        
    with col_play:
        st.subheader("2. 스트리밍 제어")
        # Kafka 연결 상태 및 수동 제어 버튼
        is_connected = data["kafka_connected"]
        is_mock = data.get("is_mock", False)
        
        # 상태별 가시성 확보
        if is_mock:
            st.metric("Kafka Mode", "🟡 Simulated (Mock)", help="사용자가 연결을 해제했거나 서버 불능으로 가상 모드 작동 중")
        elif is_connected:
            st.metric("Kafka Connection", "🟢 Real Kafka", help="실제 Kafka 서버에 정상 연결됨")
        else:
            st.metric("Kafka Connection", "❌ Disconnected", help="연결 실패")
        
        if not is_mock and is_connected:
            if st.button("🛑 Disconnect (Mock 전환)", use_container_width=True):
                store.disconnect_kafka()
                st.rerun()
        else:
            if st.button("🔌 Reconnect (실제 서버 연결)", use_container_width=True):
                store.reconnect_kafka()
                st.rerun()
        
        st.divider()
        speed = st.slider("속도 (TPS)", 1, 10, 10)
        store.set_speed(speed)
        
        st_colA, st_colB = st.columns(2)
        with st_colA:
            if not data["streaming"]:
                if st.button("▶️ Start", use_container_width=True):
                    store.start_stream()
                    st.rerun()
            else:
                if st.button("⏸️ Pause", use_container_width=True):
                    store.pause_stream()
                    st.rerun()
                    
    with col_algo:
        st.subheader("3. 이상 탐지 시스템 설정")
        enable_z_score = st.checkbox("Z-Score (기본: ON)", value=True)
        enable_ma = st.checkbox("Moving Average (기본: ON)", value=True)
        enable_volatility = st.checkbox("Volatility (기본: OFF)", value=False)
        
        z_score = st.slider("Z-score Threshold", 1.0, 5.0, 3.0, 0.1)
        ma_pct = st.slider("MA Deviation (%)", 1.0, 10.0, 3.0, 0.5)
        vol_mult = st.slider("Volatility Mult", 1.0, 5.0, 2.5, 0.1)
        store.update_thresholds(z_score, ma_pct, vol_mult, enable_z_score, enable_ma, enable_volatility)
                    
    st.divider()
    st.subheader("시스템 로깅")
    if data["anomaly_log"]:
        st.dataframe(pd.DataFrame(data["anomaly_log"]), use_container_width=True)
