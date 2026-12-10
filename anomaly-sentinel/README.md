# Anomaly Sentinel

**Anomaly Sentinel** 은 실시간 주가 이상 탐지와 데이터 스트림 관리를 담당합니다. 

<br>
<br>

## 주요 기능

### 1. 이상 탐지
- 티커별 실시간 가격 모니터링
- 통계적 이상 탐지 알고리즘 실행
  - Z-score 분석 (기본 활성)
  - 이동평균 기반 탐지 (기본 활성)
  - 변동성 분석 (기본 비활성)
- 이상 감지 시 Kafka로 이벤트 발행

### 2. 데이터 공급
- 실제 시장 데이터 연결
- 시연용 데이터 시뮬레이션
- 모든 가격 틱을 Kafka `stock-prices` 토픽으로 실시간 발행

### 3. 관리 대시보드
- 티커 등록 및 관리
- 탐지 알고리즘 임계값 설정
- 시연 시나리오 제어

<br>
<br>


## 구조

```mermaid
graph TB
    subgraph data_source["Data Source Layer"]
        real_feed["Real Data<br/>(실제 시장 데이터)"]
        mock_data["Mock Data<br/>(시연용 시뮬레이션)"]
    end
    
    subgraph detection["Anomaly Detection Engine"]
        z_score["Z-score 분석"]
        moving_avg["이동평균 탐지"]
        volatility["변동성 분석"]
    end
    
    subgraph control["Control Dashboard"]
        ticker_mgmt["티커 관리"]
        threshold["탐지 임계값 설정"]
        monitoring["실시간 모니터링"]
        scenario["시연 시나리오 제어"]
    end
    
    subgraph output["Output"]
        kafka_prices["Apache Kafka<br/>(stock-prices)"]
        kafka_anomaly["Apache Kafka<br/>(anomaly-event)"]
    end
    
    data_source -->|"every tick"| kafka_prices
    data_source --> detection
    detection --> control
    control -->|"anomaly only"| kafka_anomaly
    
    classDef dataSource fill:#e3f2fd,stroke:#2196f3,stroke-width:2px
    classDef detection fill:#e8f5e9,stroke:#4caf50,stroke-width:2px
    classDef control fill:#fff3e0,stroke:#ff9800,stroke-width:2px
    classDef kafka fill:#f3e5f5,stroke:#9c27b0,stroke-width:2px
    
    class real_feed,mock_data dataSource
    class z_score,moving_avg,volatility detection
    class ticker_mgmt,threshold,monitoring,scenario control
    class kafka_prices,kafka_anomaly kafka
```

<br>
<br>

## Data Contract

### Overview
- **Input**: 실시간 주가 데이터 스트림
- **Process**: 통계 기반 이상 탐지 알고리즘 분석 (Z-score, EMA, 변동성(기본 비활성))
- **Output**: 
  - Kafka `stock-prices` 토픽: 실시간 주가 틱 스트림 지속 발행
  - Kafka `anomaly-event` 토픽: 이상 탐지 이벤트 발행

### Event Condition
- **`stock-prices`**: 주가 틱 데이터가 수집될 때마다 지속적으로 발행됩니다.
- **`anomaly-event`**: 이상 탐지 엔진이 설정된 임계치를 초과하는 유의미한 수치를 탐지할 경우 발행됩니다.

### Schema Specification

#### 1. `stock-prices`

```json
{
  "symbol": "string",
  "event_time": "string (ISO8601 UTC)",
  "detected_at": "string (ISO8601 UTC)",
  "source": "string",
  "data": {
    "price": "float",
    "previous_price": "float",
    "change_percent": "float",
    "volume": "int | null"
  },
  "metadata": {
    "stream_session_id": "string"
  },
  "message": "string"
}
```

**필드 상세 설명**
* **`symbol`**: 대상 종목의 티커 심볼 (예: "AAPL").
* **`event_time`**: 시장 데이터 기준 발생 시간 (ISO8601 UTC 포맷).
* **`detected_at`**: 시스템이 이벤트를 생성한 시점의 서버 시간 (ISO8601 UTC 포맷).
* **`source`**: 이벤트 발행 소스 식별자 (예: "anomaly-sentinel").
* **`data`**: 원천 시장 데이터 스냅샷 객체입니다.
  * **`price`**: 현재 가격 (float).
  * **`previous_price`**: 기준이 된 이전 가격 (float).
  * **`change_percent`**: 가격 변동률 (float).
  * **`volume`**: 거래량 (int). 과거 데이터에서는 값을 제공하며, 없을 시 `null`.
* **`metadata`**: 메타데이터 객체입니다.
  * **`stream_session_id`**: 시뮬레이션 세션 재시작 식별자 및 중복 방지용 UUID 생성에 쓰이는 Salt 값 (string).
* **`message`**: 대시보드나 로그에 즉시 표시할 수 있는 가독성 높은 요약 메시지 (string).

#### 2. `anomaly-event`

```json
{
  "anomaly_id": "string (UUID)",
  "symbol": "string",
  "event_time": "string (ISO8601 UTC)",
  "detected_at": "string (ISO8601 UTC)",
  "source": "string",
  "data": {
    "price": "float",
    "previous_price": "float",
    "change_percent": "float"
  },
  "analysis": {
    "algorithm": "string",
    "score": "float",
    "details": "dict"
  },
  "metadata": {
    "stream_session_id": "string"
  },
  "message": "string"
}
```

**필드 상세 설명**
* **`anomaly_id`**: 이상 탐지 이벤트의 고유 식별자 (UUID). 후속 뉴스 파이프라인 전체에서 추적 키로 사용됩니다.
* **`symbol`**: 대상 종목의 티커 심볼 (예: "AAPL").
* **`event_time`**: 이상 변동이 실제로 발생한 시장 데이터 기준 시간 (ISO8601 UTC 포맷).
* **`detected_at`**: 시스템이 해당 이상을 탐지하고 이벤트를 생성한 시점의 서버 시간 (ISO8601 UTC 포맷). 시스템 성능 및 파이프라인 지연 측정에 사용됩니다.
* **`source`**: 이벤트 발행 소스 식별자 (예: "anomaly-sentinel"). DB 기록 및 감사용으로 사용됩니다.
* **`data`**: 원천 시장 데이터 스냅샷 객체입니다.
  * **`price`**: 현재 가격 (float).
  * **`previous_price`**: 기준이 된 이전 가격 (float).
  * **`change_percent`**: 가격 변동률 (float).
* **`analysis`**: 탐지 알고리즘 분석 결과 객체입니다.
  * **`algorithm`**: 사용된 알고리즘 이름 (string, 예: "Z-SCORE").
  * **`score`**: 알고리즘이 도출한 이상 점수 (float).
  * **`details`**: 기타 알고리즘 내부 지표 등 부가 정보 (dict).
* **`metadata`**: 메타데이터 객체입니다.
  * **`stream_session_id`**: 시뮬레이션 세션 재시작 식별자 및 중복 방지용 UUID 생성에 쓰이는 Salt 값 (string).
* **`message`**: 대시보드나 로그에 즉시 표시할 수 있는 가독성 높은 요약 메시지 (string).