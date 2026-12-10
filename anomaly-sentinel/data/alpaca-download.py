import os
import time
import requests
import pandas as pd
from datetime import datetime, timedelta
from alpaca.data.historical import StockHistoricalDataClient
from alpaca.data.requests import StockBarsRequest
from alpaca.data.timeframe import TimeFrame
from tenacity import (
    retry,
    wait_exponential,
    stop_after_attempt,
    retry_if_exception_type
)
from alpaca.common.exceptions import APIError

# ── API 설정 ────────────────────────────────────────────────
API_KEY = os.environ["APCA_API_KEY_ID"]
SECRET_KEY = os.environ["APCA_API_SECRET_KEY"]

client = StockHistoricalDataClient(API_KEY, SECRET_KEY)

# ── Rate Limit 설정 ─────────────────────────────────────────
REQUESTS_PER_MINUTE = 200
BURST_LIMIT_PER_SEC = 3
MIN_INTERVAL = 1.0 / BURST_LIMIT_PER_SEC  # 최소 0.33초 간격 (안전 마진 확보)

_last_call_time = 0.0

def throttle():
    """초당 10 요청 초과 방지 (버스트 제한)"""
    global _last_call_time
    elapsed = time.monotonic() - _last_call_time
    wait = MIN_INTERVAL - elapsed
    if wait > 0:
        time.sleep(wait)
    _last_call_time = time.monotonic()


# ── 핵심 함수: 429 자동 재시도 + throttle ──────────────────
@retry(
    retry=retry_if_exception_type(APIError),
    wait=wait_exponential(multiplier=2, min=4, max=60),  # 4s → 8s → 16s...
    stop=stop_after_attempt(5),
    reraise=True
)
def fetch_bars(ticker: str, start: str, end: str, timeframe=TimeFrame.Minute) -> pd.DataFrame:
    """분봉 데이터 다운로드 (rate limit + 자동 재시도 포함)"""
    throttle()

    request = StockBarsRequest(
        symbol_or_symbols=ticker,
        timeframe=timeframe,
        start=datetime.fromisoformat(start),
        end=datetime.fromisoformat(end),
        limit=None,          # 전체 데이터 자동 페이지네이션
        feed="iex"           # 무료 계정: iex / 유료: sip
    )
    df = client.get_stock_bars(request).df
    df = df.reset_index()
    df.columns = [c.lower() for c in df.columns]
    return df


def fetch_news(ticker: str, start_date: str, end_date: str) -> pd.DataFrame:
    """뉴스 데이터 다운로드 (Alpaca News API)"""
    url = "https://data.alpaca.markets/v1beta1/news"
    headers = {
        "APCA-API-KEY-ID": API_KEY,
        "APCA-API-SECRET-KEY": SECRET_KEY
    }
    
    start_time = f"{start_date}T00:00:00Z"
    end_time = f"{end_date}T23:59:59Z"
    
    all_news = []
    page_token = None
    
    while True:
        params = {
            "symbols": ticker,
            "start": start_time,
            "end": end_time,
            "limit": 50,
            "include_content": True
        }
        if page_token:
            params["page_token"] = page_token
            
        throttle()
        resp = requests.get(url, headers=headers, params=params)
        
        if resp.status_code == 429:
            print(f"  ⚠️ 뉴스 API Rate Limit(429) 발생. 61초 대기 후 재시도...")
            time.sleep(61)
            continue

        if resp.status_code != 200:
            print(f"  ❌ 뉴스 API 오류 ({ticker}): {resp.status_code} - {resp.text}")
            break
            
        data = resp.json()
        news_list = data.get("news", [])
        
        for item in news_list:
            all_news.append(item)
            
        page_token = data.get("next_page_token")
        if not page_token:
            break
            
    return pd.DataFrame(all_news)


# ── 이벤트 정의 ─────────────────────────────────────────────
events = {
    "NVDA": {
        "label": "ChatGPT 이후 첫 AI 폭등 실적",
        "start": "2023-05-24",
        "end":   "2023-05-26",
    },
    "META": {
        "label": "Q3 2022 실적 쇼크",
        "start": "2022-10-26",
        "end":   "2022-10-28",
    },
    "TSLA": {
        "label": "S&P500 편입 발표",
        "start": "2020-11-16",
        "end":   "2020-11-18",
    },
    "GOOGL": {
        "label": "Bard AI 답변 오류 발각 장중 급락",
        "start": "2023-02-08",
        "end":   "2023-02-10",
    },
    "CRWD": {
        "label": "델타항공 대규모 손해배상 소송 예고 보도 장중 급락",
        "start": "2024-07-30",
        "end":   "2024-08-01",
    },
}

# ── 실행 ────────────────────────────────────────────────────
results = {}

for ticker, info in events.items():
    print(f"\n[{ticker}] {info['label']} 처리 중...")
    try:
        download_start = (datetime.fromisoformat(info["start"]) - timedelta(days=1)).strftime("%Y-%m-%d")
        
        # 1. 분봉 다운로드
        fname = f"{ticker}_1min_{info['start']}.csv"
        if not os.path.exists(fname):
            df = fetch_bars(ticker, download_start, info["end"])
            results[ticker] = df
            df.to_csv(fname, index=False)
            print(f"  ✅ 분봉 저장 완료: {fname}  ({len(df):,}행)")
        else:
            print(f"  ✅ 분봉 통과 (이미 존재: {fname})")
        
        # 2. 뉴스 다운로드
        news_fname = f"{ticker}_news_{info['start']}.csv"
        if not os.path.exists(news_fname):
            df_news = fetch_news(ticker, download_start, info["end"])
            if not df_news.empty:
                df_news.to_csv(news_fname, index=False)
                print(f"  ✅ 뉴스 저장 완료: {news_fname}  ({len(df_news):,}건)")
            else:
                print(f"  ⚠️ 뉴스 데이터 없음: {ticker}")
        else:
            print(f"  ✅ 뉴스 통과 (이미 존재: {news_fname})")

    except APIError as e:
        print(f"  ❌ API 오류 ({ticker}): {e}")
    except Exception as e:
        print(f"  ❌ 오류 ({ticker}): {e}")

    # 요청 간 여유 간격 (분당 200 제한 안전 마진)
    time.sleep(0.4)

print("\n✅ 전체 완료")