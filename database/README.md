# Database

**Database** 는 **Epoch Pulse.** 의 DB 계층입니다.

<br>
<br>

## Features

- **Time-series**: TimescaleDB의 time-series extension으로 시계열 데이터 저장
- **Event sourcing**: Kafka 이벤트를 영속 저장소로 활용
- **Read model**: 최종 결과 조회를 위한 read model

<br>
<br>

## Schema

### `stock_prices`
- `symbol`: 티커
- `timestamp`: 시계열 기준 시간
- `price`: 현재 기준 가격
- `open`, `high`, `low`, `close`: 캔들 데이터가 있을 때만 채워지는 선택 컬럼
- `volume`: 거래량
- `change_percent`: 직전 기준 대비 변동률
- `source`: 데이터 원천
- `payload`: 원본 Kafka payload 보관용 JSONB
- `created_at`, `updated_at`: 적재/갱신 시각

### `anomalies`
- `anomaly_id`: UUID primary key
- `symbol`: 티커
- `event_time`: 실제 시장 이벤트 시각
- `detected_at`: 시스템 탐지 시각
- `price`, `previous_price`, `change_percent`: 이상 탐지 원본 값
- `algorithm`, `score`, `message`: 탐지 결과
- `details`: 알고리즘 상세 JSONB
- `source`: 원천 서비스
- `payload`: 원본 Kafka payload 보관용 JSONB
- `created_at`, `updated_at`: 적재/갱신 시각

### `news_analysis`
- `news_id`: UUID primary key
- `anomaly_id`: 이상 이벤트 FK
- `symbol`: 티커
- `title`: 기사 제목
- `content`: 최종 저장용 본문 또는 요약문
- `status`: `DONE` 또는 `DROPPED`
- `published_at`: 기사 발행 시각
- `source`: 기사 출처
- `url`: 기사 링크
- `summary_model`: 요약 모델명
- `nli_result`: NLI 결과 JSONB
- `absa_result`: ABSA 결과 JSONB
- `metadata`: trace, processing stats, drop reason 등의 JSONB
- `created_at`, `updated_at`: 적재/갱신 시각

<br>
<br>

## Write Rules

### `stock_prices`
- Kafka `stock-prices` 수신 즉시 `ON CONFLICT (symbol, timestamp) DO UPDATE`
  - warmup 히스토리와 live tick을 모두 저장
- live tick은 `price`와 `close`를 같은 값으로 저장할 수 있음
- historical candle은 `open/high/low/close`를 모두 채워 저장 가능

### `anomalies`
- Kafka `anomaly-event` 수신 즉시 `ON CONFLICT (anomaly_id) DO UPDATE`
- 동일 이벤트 재전송은 중복 저장하지 않음

### `news_analysis`
- Kafka `absa-out`에서 최종 상태가 나왔을 때만 `ON CONFLICT (news_id) DO UPDATE`
- DB에는 terminal state만 저장
- streaming progress(`COLLECTED`, `SUMMARIZED`, `NLI_PASSED`, `NLI_DROPPED`)는 저장하지 않음
- `NLI_DROPPED`는 DB 저장 시 `DROPPED`로 정규화

<br>
<br>

## Indexes

- `stock_prices`: `(symbol, timestamp DESC)`
- `anomalies`: `(symbol, event_time DESC)`, `(detected_at DESC)`
- `news_analysis`: `(symbol, status, published_at DESC)`, `(anomaly_id)`, `metadata` GIN

<br>
<br>

## Notes

- TimescaleDB는 `stock_prices`에만 hypertable을 적용합니다.
- `anomalies`와 `news_analysis`는 upsert와 FK가 단순한 일반 테이블로 둡니다.
- 모든 테이블은 UPDATE 시 `updated_at`이 자동 갱신되도록 트리거가 설정되어 있습니다.
- 이후 단계에서 `storage-writer`가 이 스키마를 기준으로 Kafka 메시지를 적재합니다.
- 중간 상태는 저장하지 않습니다. `raw-news`, `nli-in`, `nli-out-absa-in`의 진행 상황은 Kafka에만 전달하고, `DONE` 또는 `DROPPED` 같은 종결 상태만 적재됩니다.