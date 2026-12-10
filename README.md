<div align="center">

# [Epoch Pulse.](https://epoch-pulse.wzero.dev)

<p align="center">
  <img src="./front-end/public/logo.png" width="200"/>
</p>

</div>

<br>
<br>

## [Epoch Pulse.](https://epoch-pulse.wzero.dev) 란?

**Epoch Pulse.** 는 이벤트 기반 실시간 금융 이상 탐지 및 뉴스 감정 분석 투자 보조 플랫폼입니다.

주식 시장의 데이터 피드를 모니터링하여 갑작스러운 가격의 변화를 감지하고, 분석 파이프라인을 통해 관련 뉴스를 실시간으로 처리하여 적시에 시장 인사이트를 제공합니다.

<br>
<br>

## 프로젝트 소개

**Epoch Pulse.** 는 Choreography-based Microservices Architecture를 기반으로, 실시간 이상 탐지 및 분석 기능을 핵심 목표로 합니다.

중앙 오케스트레이터에 의존하는 대신, Apache Kafka를 골격으로 하는 이벤트 기반 파이프라인으로 구성되어 있습니다.

이러한 구조를 통해 뉴스 크롤러, 요약, 자연어 추론(NLI), 속성 기반 감성 분석(ABSA)을 포함한 다수의 특화된 **Processors** 들로 분석 단계들을 분리함으로써 시스템은 수평적 확장성과 내결함성을 달성하며, 원시 시계열 데이터를 실시간으로 가공하여 적시에 실행 가능한 인사이트로 효과적으로 제공합니다.

또한, **Storage Writer** 를 통한 영구 저장 체계와 **Realtime Gateway** 를 통한 REST/Socket.IO 통합 인터페이스를 구축하여 데이터의 무결성과 실시간성을 동시에 확보합니다.

<br>
<br>

## Architecture

```mermaid
graph LR
    %% Anomaly Sentinel
    AS["anomaly-sentinel<br>(데이터 스트림 및 이상 탐지)"] -->|"Produce<br>(stock-prices,<br>anomaly-event)"| Kafka(("Apache Kafka"))

    %% News Processing Pipeline
    Kafka -->|Consume| NC["news-crawler-summarizer<br>(관련 뉴스 수집 및 요약)"]
    NC -->|"Produce<br>(raw-news, nli-in)"| Kafka
    
    Kafka -->|Consume| NLI["nli-processor<br>(문맥 분석 및 필터링)"]
    NLI -->|"Produce<br>(nli-out-absa-in, absa-out)"| Kafka
    
    Kafka -->|Consume| ABSA["absa-processor<br>(속성 기반 감성 분석)"]
    ABSA -->|"Produce<br>(absa-out)"| Kafka
    
    %% Storage
    Kafka -->|"Consume"| SW["storage-writer<br>(DB Upsert)"]
    SW --> DB[(TimescaleDB)]

    %% Serving
    Kafka -.->|"Consume"| GW["realtime-gateway<br>(FastAPI + Socket.IO)"]
    DB <-->|"Query"| GW
    GW <--> FE["front-end<br>(React Dashboard)"]

    classDef processor fill:#e1f5fe,stroke:#03a9f4,stroke-width:2px;
    classDef kafka fill:#fff3e0,stroke:#ff9800,stroke-width:3px;
    classDef db fill:#e8f5e9,stroke:#4caf50,stroke-width:2px;
    classDef gateway fill:#f3e5f5,stroke:#9c27b0,stroke-width:2px;
    
    class AS,NC,NLI,ABSA,SW processor;
    class Kafka kafka;
    class DB db;
    class GW gateway;
```

<br>
<br>

## Sequence Diagram

```mermaid
sequenceDiagram
    autonumber
    participant AS as anomaly-sentinel
    participant K as Apache Kafka
    participant NC as news-crawler-summarizer
    participant NLI as nli-processor
    participant ABSA as absa-processor
    participant SW as storage-writer
    participant DB as TimescaleDB
    participant GW as realtime-gateway
    participant FE as front-end

    AS->>K: 가격 및 이상 탐지 이벤트 발행
    K->>NC: 이벤트 컨슘 및 뉴스 수집/요약 시작
    NC->>K: 수집된 뉴스 원문 발행 (Topic: raw-news)
    K->>GW: 실시간 원문 이벤트 감지
    GW-->>FE: Socket.IO 실시간 업데이트 (news:progress)
    NC->>K: 요약 뉴스 결과 발행 (Topic: nli-in)

    par 뉴스 1 처리 (연관성 높음)
        K->>NLI: 뉴스 1 데이터 컨슘
        NLI->>K: 뉴스 1 필터링 결과 발행 (nli-out-absa-in)
        K->>ABSA: 뉴스 1 데이터 컨슘
        ABSA->>K: 뉴스 1 최종 감성 분석 발행 (absa-out)
        K->>SW: 분석 완료 이벤트 컨슘
        SW->>DB: news_analysis 테이블에 저장 (DONE)
        Note over GW, FE: 실시간 브로드캐스트
        K->>GW: 실시간 이벤트 감지
        GW-->>FE: Socket.IO 실시간 업데이트
    and 뉴스 2 처리 (연관성 낮음)
        K->>NLI: 뉴스 2 데이터 컨슘
        Note over NLI: 연관성 낮음 (Score < 0.5)
        NLI->>K: 필터링 결과 발행 (absa-out: DROPPED)
        K->>SW: 드롭 이벤트 컨슘
        SW->>DB: news_analysis 테이블에 저장 (DROPPED)
        Note over GW, FE: 실시간 브로드캐스트
        K->>GW: 실시간 이벤트 감지
        GW-->>FE: Socket.IO 실시간 업데이트
    end

    Note over FE, DB: [페이지 초기화 시]
    FE->>GW: 히스토리 데이터 요청 (REST API)
    GW->>DB: 과거 데이터 조회 (Prices, Anomalies, News)
    DB-->>FE: 데이터 공급
```

<br>
<br>

##  State Diagram

```mermaid
stateDiagram
    direction LR
    
    [*] --> AnomalyDetected : 주가 급변 탐지
    AnomalyDetected --> NewsCollected : 관련 뉴스 수집 및 요약
    
    state "분석 파이프라인" as Pipeline {
        NewsCollected --> NLIProcessing : NLI 문맥 검증
        NLIProcessing --> SentimentAnalyzed : 검증 통과 (Entailment)
        NLIProcessing --> Dropped : 연관성 낮음 (Neutral/Contradiction)
        SentimentAnalyzed --> FinalResult : ABSA 감성 점수 산출
    }
    
    FinalResult --> DBSaved : DONE 상태로 저장
    Dropped --> DBSaved : DROPPED 상태로 저장
    DBSaved --> [*]
```

<br>
<br>

## ER Diagram

```mermaid
---
config:
  theme: neutral
---
erDiagram
	direction LR
	STOCK_PRICES {
		text symbol PK ""  
		timestamptz timestamp PK ""  
		float price  ""  
		float open  ""  
		float high  ""  
		float low  ""  
		float close  ""  
		bigint volume  ""  
		float change_percent  ""  
		text source  ""  
		jsonb payload  ""  
		timestamptz created_at  ""  
		timestamptz updated_at  ""  
	}

	ANOMALIES {
		uuid anomaly_id PK ""  
		text symbol  ""  
		timestamptz event_time  ""  
		timestamptz detected_at  ""  
		float price  ""  
		float previous_price  ""  
		float change_percent  ""  
		text algorithm  ""  
		float score  ""  
		text message  ""  
		jsonb details  ""  
		text source  ""  
		jsonb payload  ""  
		timestamptz created_at  ""  
		timestamptz updated_at  ""  
	}

	NEWS_ANALYSIS {
		uuid news_id PK ""  
		uuid anomaly_id FK ""  
		text symbol  ""  
		text title  ""  
		text content  ""  
		text status  ""  
		timestamptz published_at  ""  
		text source  ""  
		text url  ""  
		text summary_model  ""  
		jsonb nli_result  ""  
		jsonb absa_result  ""  
		jsonb metadata  ""  
		timestamptz created_at  ""  
		timestamptz updated_at  ""  
	}

	STOCK_PRICES||--o{ANOMALIES:"detects"
	ANOMALIES||--o{NEWS_ANALYSIS:"analyzed by"
```

<br>
<br>

## Deployment Overview

```mermaid
graph LR
    subgraph Infrastructure ["Docker Compose"]
        AS[Anomaly Sentinel] -.-> K[Apache Kafka]
        K <-.-> NC[News Crawler Summarizer]
        
        %% Storage Flow
        K -.-> SW[Storage Writer]
        SW --> DB[(Database)]
        
        %% Serving Flow
        DB <--> GW[Realtime Gateway]
        GW --> FE[Front-end]
        K -.-> GW
    end

    subgraph External ["External Resources"]
        MD((Market Live Data))
        INT((News Source)) ~~~ OMNI((OmniRoute API))
    end

    subgraph Processors ["Processors"]
        NLI[NLI Processor 1]
        NLIn[NLI Processor ...n]
        ABSA[ABSA Processor 1]
        ABSAn[ABSA Processor ...n]
    end

    MD --> AS
    NC --> INT
    NC --> OMNI
    
    K <-. "Tailscale / LAN" .-> Processors
    
    OMNI ~~~ NLI
    OMNI ~~~ ABSA

    style Infrastructure fill:none,stroke:#333,stroke-width:2px
    style Processors fill:none,stroke:#1e88e5,stroke-dasharray: 5 5,stroke-width:2px
    style External fill:none,stroke:#4caf50,stroke-width:2px
```

<br>
<br>

## Stack for Architecture and Deployment

![Apache Kafka](https://img.shields.io/badge/Apache%20Kafka-231F20?style=for-the-badge&logo=apachekafka&logoColor=white) ![Docker Compose](https://img.shields.io/badge/docker_compose-%230db7ed.svg?style=for-the-badge&logo=docker&logoColor=white) ![Tailscale](https://img.shields.io/badge/tailscale-000000.svg?style=for-the-badge&logo=tailscale&logoColor=white) ![Cloudflare Tunnel](https://img.shields.io/badge/cloudflare_tunnel-F38F35.svg?style=for-the-badge&logo=cloudflare&logoColor=white)

<br>
<br>

## Stack for Anomaly Sentinel

![Streamlit](https://img.shields.io/badge/Streamlit-FF4B4B?style=for-the-badge&logo=Streamlit&logoColor=white) ![Pandas](https://img.shields.io/badge/pandas-%23150458.svg?style=for-the-badge&logo=pandas&logoColor=white) ![Plotly](https://img.shields.io/badge/Plotly-%233F4F75.svg?style=for-the-badge&logo=Plotly&logoColor=white)

<br>
<br>

## Stack for News Crawler Summarizer

![Python](https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54) ![Google Gemini](https://img.shields.io/badge/Google%20Gemini-4285F4?style=for-the-badge&logo=googlegemini&logoColor=white) ![Groq](https://img.shields.io/badge/Groq-f55036?style=for-the-badge&logo=lightning&logoColor=white) ![Cerebras](https://img.shields.io/badge/Cerebras-F15A29?style=for-the-badge&logo=clerk&logoColor=white) ![Cloudflare Workers AI](https://img.shields.io/badge/Cloudflare_Workers_AI-F38020?style=for-the-badge&logo=cloudflare&logoColor=white) ![OmniRoute](https://img.shields.io/badge/OmniRoute-F15A6C?style=for-the-badge&logo=ionic&logoColor=white)

<br>
<br>

## Stack for Processors

![PyTorch](https://img.shields.io/badge/PyTorch-%23EE4C2C.svg?style=for-the-badge&logo=PyTorch&logoColor=white) ![Hugging Face](https://img.shields.io/badge/Hugging%20Face-FFD21E?style=for-the-badge&logo=huggingface&logoColor=black)

<br>
<br>

## Stack for Storage Writer

![Python](https://img.shields.io/badge/python-3670A0?style=for-the-badge&logo=python&logoColor=ffdd54) ![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)

<br>
<br>

## Stack for Realtime Gateway

![FastAPI](https://img.shields.io/badge/FastAPI-005571?style=for-the-badge&logo=fastapi) ![Socket.io](https://img.shields.io/badge/Socket.io-010101?style=for-the-badge&logo=socket.io)

<br>
<br>

## Stack for Database

![TimescaleDB](https://img.shields.io/badge/Timescale_DB-F37021?style=for-the-badge&logo=Timescale&logoColor=white) ![pgweb](https://img.shields.io/badge/pgweb-336791?style=for-the-badge&logo=postgresql&logoColor=white)

<br>
<br>

## Stack for Front-end

![React](https://img.shields.io/badge/react-20232a.svg?style=for-the-badge&logo=react&logoColor=61DAFB) ![Vite](https://img.shields.io/badge/vite-%23646CFF.svg?style=for-the-badge&logo=vite&logoColor=FFDB00) ![Lightwight Charts](https://img.shields.io/badge/lightwight_charts-ffffff.svg?style=for-the-badge&logo=tradingview&logoColor=black)

<br>
<br>