# News Crawler Summarizer

**News Crawler Summarizer**는 **Epoch Pulse.** 에서 뉴스 수집 및 정제를 담당합니다.

주가 이상 탐지 이벤트(`anomaly-event`)가 발생하면, 해당 종목과 관련된 최신 뉴스 데이터를 크롤링하고, LLM API를 호출하여 원문 기사를 핵심적인 인사이트로 요약합니다. 

요약된 데이터는 이후 NLI(자연어 추론) 및 ABSA(속성 기반 감성 분석) **Processors** 로 전달되어 더욱 정밀한 분석을 거치게 됩니다.

<br>
<br>

## 주요 기능

### 1. 실시간 뉴스 수집
- **이벤트 기반 동작**: Kafka의 `anomaly-event`를 구독하여 이상 징후가 포착된 종목에 대해 분석을 시작합니다.
- **데이터 소스 (현재)**: 시연을 위한 사전 수집된 데이터셋에서 관련 뉴스를 필터링하여 사용합니다.
- **실시간 소스 (구현 예정)**: Google News RSS, Alpaca News API 등을 통한 실시간 크롤링 기능이 통합될 예정입니다.

### 2. LLM을 활용한 뉴스 요약
- **노이즈 제거**: 기사 내 광고나 불필요한 정보를 걷어내고, 주가에 영향을 준 실제 사건 위주로 요약합니다.
- **분석 최적화**: 후속 절차에서 오판하지 않도록 명확하고 정형화된 뉴스 컨텍스트를 생성합니다.
- **핵심 요약**: 잘 정의된 고성능 LLM 모델을 사용하여, 방대한 뉴스 텍스트 속에서 주가 변동과 관련된 핵심 인사이트를 추출합니다.

### 3. 파이프라인 게이트웨이
- **결과 전파**: 원본 뉴스를 `raw-news` 토픽으로 즉시 발행하여 대시보드에 선반영하고, 요약 완료 후 `raw-news` 업데이트 및 `nli-in` 토픽으로 후속 분석 파이프라인에 전파합니다.
- **회복 탄력성**: 크롤링 실패나 요약 오류 시에도 파이프라인이 멈추지 않도록 예외 처리와 로깅을 수행합니다.

<br>
<br>

## 시스템 구조

```mermaid
graph LR
    %% Kafka Streams
    kafka_in["Apache Kafka<br/>(anomaly-event)"]
    kafka_raw["Apache Kafka<br/>(raw-news)"]
    kafka_nli["Apache Kafka<br/>(nli-in)"]

    %% External Resources
    subgraph external["External Resources"]
        news_source["News Sources"]
        llm_api["LLM API"]
    end

    %% Core Service
    subgraph ncs["News Crawler Summarizer"]
        direction TB
        crawler["News Crawler"]
        summarizer["News Summarizer"]
        
        crawler --> summarizer
    end

    %% Connections
    kafka_in --> crawler
    crawler -.- news_source
    crawler -->|"Phase 1<br/>(COLLECTED)"| kafka_raw
    summarizer -.- llm_api
    summarizer -->|"Phase 2<br/>(SUMMARIZED)"| kafka_raw
    summarizer --> kafka_nli

    classDef trigger fill:#e1f5fe,stroke:#03a9f4,stroke-width:2px;
    classDef output fill:#f3e5f5,stroke:#9c27b0,stroke-width:2px;
    classDef internal fill:#fff3e0,stroke:#ff9800,stroke-width:2px;
    classDef external fill:#e8f5e9,stroke:#4caf50,stroke-width:2px;
    
    class kafka_in trigger;
    class kafka_raw,kafka_nli output;
    class crawler,summarizer internal;
    class news_source,llm_api external;

    style ncs fill:none,stroke:#03a9f4,stroke-width:2px,stroke-dasharray: 5 5;
    style external fill:none,stroke:#4caf50,stroke-width:2px,stroke-dasharray: 5 5;
```

<br>
<br>

## 데이터 흐름

1. **Subscribe**: `anomaly-event` 토픽에서 타겟 종목과 탐지 시점 정보 수신
2. **Scrape**: 해당 종목의 최신 기사 검색 및 본문 데이터 확보
3. **Publish (Phase 1)**: 원본 뉴스를 `raw-news` 토픽으로 즉시 발행 (대시보드 선반영)
4. **Refine**: 백그라운드 스레드에서 LLM을 통해 핵심 맥락 요약
5. **Publish (Phase 2)**: 요약본을 `raw-news`에 업데이트 발행 및 `nli-in`으로 후속 분석 전파

<br>
<br>

## Data Sources

### 1. 시연 데이터
- **Local CSV Archive**: `data/` 디렉토리의 사전 수집된 뉴스 데이터셋입니다. 이상 탐지 시점을 기준으로 ±20분 범위의 관련 뉴스를 필터링하여 파이프라인에 공급합니다.

### 2. 실시간 뉴스 소스 (구현 예정)
- **Google News RSS**: 구글 뉴스 RSS를 통해 실시간 뉴스를 수집합니다.
- **Alpaca News API**: 전문 실시간 금융 뉴스 피드를 수집합니다.
- **GDELT Project**: 전 세계 뉴스를 실시간으로 인덱싱하는 오픈소스 데이터베이스로 추가적인 소스로 활용합니다.
- **Yahoo Finance / Investing.com (Scraping)**: 주요 금융 포털 기사를 직접 크롤링하여 수집합니다.

### 3. 커뮤니티 및 소셜 반응 (구현 예정)
- **Stocktwits API**: 특정 종목에 대한 투자자들의 실시간 반응을 수집합니다.
- **Reddit API (PRAW)**: `r/wallstreetbets` 등 주요 서브레딧의 데이터를 수집합니다.

<br>
<br>

## Data Contract

`news-crawler-summarizer` 서비스는 아래 두 가지 토픽을 발행하는 책임을 가집니다. 발행 시 최초 탐지된 `anomaly_id` 와 자체 생성한 `news_id`를 기준으로 데이터를 전송합니다. 파이프라인 전체에서 공유되는 통일된 뉴스 분석 객체 스키마를 사용합니다.

### 1. `raw-news` Topic

실시간성을 위해, 원시 뉴스 기사를 확보한 직후 즉시 발행(Phase 1)되며, 이후 백그라운드에서 AI 요약이 완료되면 요약된 내용을 담아 한 번 더 발행(Phase 2)됩니다.

#### Phase 1: 요약 전 (COLLECTED)
```json
{
  "news_id": "string (UUID)",
  "anomaly_id": "string (UUID)",
  "symbol": "string",
  "title": "string",
  "content": "string (raw news content)",
  "status": "COLLECTED",
  "nli_result": {
    "label": null,
    "score": null,
    "all_scores": null
  },
  "absa_result": {
    "label": null,
    "score": null,
    "all_scores": null
  },
  "metadata": {
    "summary_model": null,
    "timestamp": "string (ISO8601 UTC)",
    "source": "string",
    "url": "string",
    "processing_stats": {
      "news_duration": null,
      "nli_duration": null,
      "absa_duration": null
    },
    "trace_timestamps": {
      "collected_at": "string (ISO8601 UTC)",
      "summarized_at": null,
      "nli_processed_at": null,
      "absa_processed_at": null
    }
  }
}
```

#### Phase 2: 요약 후 (SUMMARIZED)
```json
{
  "news_id": "string (UUID)",
  "anomaly_id": "string (UUID)",
  "symbol": "string",
  "title": "string",
  "content": "string (AI Summarized text)",
  "status": "SUMMARIZED",
  "nli_result": {
    "label": null,
    "score": null,
    "all_scores": null
  },
  "absa_result": {
    "label": null,
    "score": null,
    "all_scores": null
  },
  "metadata": {
    "summary_model": "string",
    "timestamp": "string (ISO8601 UTC)",
    "source": "string",
    "url": "string",
    "processing_stats": {
      "news_duration": "float",
      "nli_duration": null,
      "absa_duration": null
    },
    "trace_timestamps": {
      "collected_at": "string (ISO8601 UTC)",
      "summarized_at": "string (ISO8601 UTC)",
      "nli_processed_at": null,
      "absa_processed_at": null
    }
  }
}
```

### 2. `nli-in` Topic

크롤링된 원문 데이터를 LLM을 통해 핵심 내용으로 요약한 직후, 후속 파이프라인(**NLI Processor**)을 위해 발행됩니다. `raw-news`와 동일한 스키마 구조를 유지하며, `content` 필드가 요약본으로 대체되고 상태가 업데이트됩니다.
```json
{
  "news_id": "string (UUID)",
  "anomaly_id": "string (UUID)",
  "symbol": "string",
  "title": "string",
  "content": "string (AI Summarized Text)",
  "status": "SUMMARIZED",
  "nli_result": {
    "label": null,
    "score": null,
    "all_scores": null
  },
  "absa_result": {
    "label": null,
    "score": null,
    "all_scores": null
  },
  "metadata": {
    "summary_model": "string",
    "timestamp": "string (ISO8601 UTC)",
    "source": "string",
    "url": "string",
    "processing_stats": {
      "news_duration": "float",
      "nli_duration": null,
      "absa_duration": null
    },
    "trace_timestamps": {
      "collected_at": "string (ISO8601 UTC)",
      "summarized_at": "string (ISO8601 UTC)",
      "nli_processed_at": null,
      "absa_processed_at": null
    }
  }
}
```