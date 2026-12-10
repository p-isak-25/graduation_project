import feedparser
import glob
import os
import pandas as pd
import re
import uuid
import html
import time
import logging
import requests
from urllib.parse import quote_plus, urlparse, quote
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from dataclasses import dataclass, field
from typing import Optional, List

logger = logging.getLogger("news-crawler")

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) Safari/605.1.15",
]

DEMO_LOOKUP_SYMBOL = "GOOGL"

@dataclass
class Article:
    title: str
    timestamp: str
    url: str
    content: str
    source: str
    parsed_time: Optional[datetime] = field(default=None, compare=False)

class NewsCrawlerWorker:
    def __init__(self, data_dir: str = "data", time_window_minutes=60, per_source_limit=30, max_retries=2, recent_threshold_minutes=60):
        self.data_dir = data_dir
        self.time_window = timedelta(minutes=time_window_minutes)
        self.per_source_limit = per_source_limit
        self.max_retries = max_retries
        self.recent_threshold = timedelta(minutes=recent_threshold_minutes)
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": USER_AGENTS[0]})

    def load_local_news(self, symbol: str, event_timestamp: str = None) -> list:
        file_pattern = os.path.join(self.data_dir, f"{symbol}_news_*.csv")
        files = glob.glob(file_pattern)
        
        if not files:
            return []
            
        file_path = files[0]
        try:
            df = pd.read_csv(file_path)
            articles = []
            
            if 'created_at' in df.columns:
                df['created_at_dt'] = pd.to_datetime(df['created_at'])
                if event_timestamp:
                    try:
                        event_dt = pd.to_datetime(event_timestamp, utc=True)
                        if df['created_at_dt'].dt.tz is None:
                            df['created_at_dt'] = df['created_at_dt'].dt.tz_localize('UTC')
                        else:
                            df['created_at_dt'] = df['created_at_dt'].dt.tz_convert('UTC')
                            
                        start_time = event_dt - timedelta(minutes=20)
                        end_time = event_dt + timedelta(minutes=20)
                        mask = (df['created_at_dt'] >= start_time) & (df['created_at_dt'] <= end_time)
                        df = df.loc[mask]
                    except Exception as e:
                        logger.error(f"Timestamp filter error: {e}")
            
            for _, row in df.head(20).iterrows():
                articles.append({
                    "id": str(row.get("id", "")),
                    "title": str(row.get("headline", "")),
                    "link": str(row.get("url", "")),
                    "published": str(row.get("created_at", "")),
                    "summary": str(row.get("summary", "")),
                    "keyword": symbol,
                    "source": str(row.get("source", "local_csv"))
                })
            return articles
        except Exception as e:
            logger.error(f"Error loading local news for {symbol}: {e}")
            return []

    # --- Live Crawling Methods ---
    def _get_company_name(self, ticker: str) -> str:
        try:
            url = f"https://query1.finance.yahoo.com/v1/finance/search?q={quote_plus(ticker)}"
            res = self.session.get(url, timeout=10)
            data = res.json()
            for item in data.get("quotes", []):
                if item.get("symbol", "").upper() == ticker:
                    return item.get("longname") or item.get("shortname") or item.get("name") or ticker
        except Exception as e:
            logger.warning(f"Failed to get company name for {ticker}: {e}")
        return ticker

    def _build_queries(self, ticker: str, company_name: str) -> List[str]:
        queries = [ticker]
        if company_name and company_name.upper() != ticker:
            queries.append(f'"{company_name}"')
        return list(dict.fromkeys(queries))

    def _crawl_gdelt(self, query: str, event_time: datetime) -> List[Article]:
        start = event_time - self.time_window
        end = event_time + self.time_window
        start_str = start.strftime("%Y%m%d%H%M%S")
        end_str = end.strftime("%Y%m%d%H%M%S")
        url = (f"https://api.gdeltproject.org/api/v2/doc/doc?query={quote_plus(query)}"
               f"&mode=artlist&format=json&startdatetime={start_str}&enddatetime={end_str}"
               f"&maxrecords={self.per_source_limit}&sort=datedesc")
        items: List[Article] = []
        for attempt in range(self.max_retries):
            try:
                res = self.session.get(url, timeout=15)
                res.raise_for_status()
                data = res.json()
                for article in data.get("articles", []):
                    article_url = article.get("url", "")
                    domain = urlparse(article_url).netloc or "GDELT"
                    seendate = article.get("seendate", "") or ""
                    dt = self._parse_news_time(seendate) if seendate else None
                    if not dt: continue
                    items.append(Article(
                        title=article.get("title", ""), timestamp=seendate, url=article_url,
                        content=article.get("snippet", "") or article.get("title", ""),
                        source=f"GDELT:{domain}", parsed_time=dt))
                break
            except Exception as e:
                if attempt < self.max_retries - 1:
                    time.sleep(1.0 * (attempt + 1))
        return items

    def _crawl_google_news(self, query: str) -> List[Article]:
        url = f"https://news.google.com/rss/search?q={quote_plus(query)}&hl=en-US&gl=US&ceid=US:en"
        return self._parse_rss(url, "Google News")

    def _crawl_bing_news(self, query: str) -> List[Article]:
        url = f"https://www.bing.com/news/search?q={quote_plus(query)}&format=rss"
        return self._parse_rss(url, "Bing News")

    def _crawl_yahoo_finance(self, ticker: str) -> List[Article]:
        url = f"https://finance.yahoo.com/rss/headline?s={quote_plus(ticker)}"
        return self._parse_rss(url, "Yahoo Finance")

    def _parse_rss(self, url: str, source_name: str) -> List[Article]:
        items: List[Article] = []
        for attempt in range(self.max_retries):
            try:
                feed = feedparser.parse(url)
                for entry in feed.entries[:self.per_source_limit]:
                    timestamp_val = entry.get("published", "") or entry.get("updated", "") or entry.get("created", "")
                    items.append(Article(
                        title=entry.get("title", ""), timestamp=timestamp_val, url=entry.get("link", ""),
                        content=entry.get("summary", "") or entry.get("description", ""), source=source_name))
                break
            except Exception as e:
                if attempt < self.max_retries - 1:
                    time.sleep(0.3 * (attempt + 1))
        return items

    def _parse_iso_time(self, value: str) -> datetime:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def _parse_news_time(self, value: str):
        if not value: return None
        dt = None
        try:
            if isinstance(value, str) and len(value) >= 14 and value[:14].isdigit():
                dt = datetime.strptime(value[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc)
        except: pass
        try:
            dt = parsedate_to_datetime(value)
        except:
            try:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except:
                try:
                    digits = re.sub(r"[^0-9]", "", value)
                    if len(digits) >= 14:
                        dt = datetime.strptime(digits[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
                except: pass
        if not dt: return None
        if dt.tzinfo is None: dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    def _clean_text(self, value: str) -> str:
        value = html.unescape(value or "")
        value = re.sub(r"<[^>]+>", " ", value)
        return re.sub(r"\s+", " ", value).strip()

    def load_live_news(self, ticker: str, event_time_str: str) -> list:
        event_time = self._parse_iso_time(event_time_str)
        company_name = self._get_company_name(ticker)
        queries = self._build_queries(ticker, company_name)
        raw_items: List[Article] = []

        now = datetime.now(timezone.utc)
        is_recent = abs(now - event_time) <= self.recent_threshold

        if is_recent:
            primary_query = queries[0] if queries else ticker
            raw_items.extend(self._crawl_google_news(primary_query))
            raw_items.extend(self._crawl_bing_news(primary_query))
            raw_items.extend(self._crawl_yahoo_finance(ticker))
        else:
            for query in queries:
                raw_items.extend(self._crawl_gdelt(query, event_time))

        result = []
        seen_urls = set()
        for item in raw_items:
            url = (item.url or "").strip()
            if not url or url in seen_urls: continue
            news_time = item.parsed_time if item.parsed_time else self._parse_news_time(item.timestamp)
            if news_time is None: continue
            
            if not (event_time - self.time_window <= news_time <= event_time + self.time_window):
                continue
            
            seen_urls.add(url)
            # 매핑: Live 데이터를 기존 main.py가 기대하는 딕셔너리로 변환
            result.append({
                "id": str(uuid.uuid5(uuid.NAMESPACE_URL, url)),
                "title": self._clean_text(item.title),
                "link": url,
                "published": news_time.isoformat().replace("+00:00", "Z"),
                "summary": self._clean_text(item.content),
                "keyword": ticker,
                "source": item.source or "Live Crawler"
            })
            
        result.sort(key=lambda x: datetime.fromisoformat(x["published"].replace("Z", "+00:00")))
        return result

    def process_event(self, event: dict):
        display_symbol = event.get("symbol", event.get("ticker", ""))
        timestamp = event.get("event_time", event.get("timestamp"))
        
        # MOCK 플래그 기반 하이브리드 분기
        if display_symbol == "MOCK":
            logger.info(f"MOCK mode detected. Falling back to local CSV for {DEMO_LOOKUP_SYMBOL}")
            articles = self.load_local_news(DEMO_LOOKUP_SYMBOL, timestamp)
            lookup_symbol = DEMO_LOOKUP_SYMBOL
        else:
            logger.info(f"LIVE mode detected. Crawling real-time news for {display_symbol}")
            articles = self.load_live_news(display_symbol, timestamp)
            lookup_symbol = display_symbol
            
        logger.info(f"Loaded {len(articles)} articles for {lookup_symbol} around {timestamp}")
        
        return {
            "event": event,
            "keywords_used": [lookup_symbol],
            "display_symbol": display_symbol,
            "articles": articles
        }
