# Storage Writer

**Storage Writer** 는 **Epoch Pulse.** 의 이벤트 파이프라인에서 발생하는 데이터를 **Database** 에 영구 저장하는 역할을 담당하는 서비스입니다.

Kafka의 주요 토픽들을 구독하여 실시간으로 유입되는 주가 틱, 이상 탐지 이벤트, 그리고 최종 분석된 뉴스 데이터를 정제하여 **Database** 에 Upsert합니다.

<br>
<br>

## 주요 기능

### 1. Real-time Ingestion
- **주가 데이터**: `stock-prices` 토픽의 모든 틱 데이터를 `stock_prices` 테이블에 저장합니다.
- **이상 탐지 이벤트**: `anomaly-event` 토픽의 이벤트를 `anomalies` 테이블에 저장합니다.
- **분석 결과**: `absa-out` 토픽의 데이터를 `news_analysis` 테이블에 저장합니다.

### 2. 상태 관리 및 필터링
- **Terminal State 저장**: 뉴스 분석 데이터의 경우, 중간 과정이 아닌 최종 상태(`DONE`, `DROPPED`)의 메시지만 선별하여 DB에 기록함으로써 데이터의 무결성을 유지합니다.
- **중복 방지 (Upsert)**: PostgreSQL의 `ON CONFLICT` 구문을 활용하여 중복된 ID를 가진 데이터 유입 시 최신 정보로 업데이트합니다.

<br>
<br>

## 데이터 적재 규칙

| 데이터 유형 | Kafka Topic | Target Table | 저장 조건 |
| :--- | :--- | :--- | :--- |
| **주가 틱** | `stock-prices` | `stock_prices` | 모든 메시지 |
| **이상 이벤트** | `anomaly-event` | `anomalies` | 모든 메시지 |
| **뉴스 분석** | `absa-out` | `news_analysis` | `status` ∈ {DONE, DROPPED} |

<br>
<br>

## 설정

- `KAFKA_BOOTSTRAP`: Kafka 브로커 주소 (기본값: `kafka:9092`)
- `DB_HOST`: TimescaleDB 호스트 주소
- `DB_NAME`, `DB_USER`, `DB_PASS`: 데이터베이스 접속 정보
- `TOPIC_*`: 각 데이터 유형별 Kafka 토픽 명칭

