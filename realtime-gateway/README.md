# Realtime Gateway

**Realtime Gateway** 는 **Epoch Pulse.** 의 데이터 서빙을 담당하는 통합 인터페이스 서버입니다.

FastAPI 기반의 REST API를 통해 데이터베이스의 히스토리 데이터를 제공하고, Socket.IO 브릿지를 통해 Kafka의 실시간 이벤트를 **Front-end** 로 브로드캐스트합니다.

<br>
<br>

## 주요 기능

### 1. REST API (Historical Data)
- 데이터베이스(TimescaleDB)에 저장된 과거 주가, 이상 탐지 내역, 뉴스 분석 결과를 조회합니다.
- 대시보드 초기화 및 통계 데이터를 위한 엔드포인트를 제공합니다.

### 2. Socket.IO Bridge (Live Stream)
- Kafka 토픽을 실시간으로 모니터링하여 **Front-end** 로 즉시 전파합니다.
- 특정 종목(Symbol)에 대한 구독/해제 기능을 제공하여 불필요한 트래픽을 방지합니다.

<br>
<br>

## API 명세

### REST API
- `GET /api/health`: 서버 상태 확인 및 헬스 체크
- `GET /api/symbols`: 전체 종목 목록 조회
- `GET /api/symbols/{symbol}/prices`: 특정 종목의 가격 히스토리
- `GET /api/symbols/{symbol}/anomalies`: 이상 탐지 이력 조회
- `GET /api/symbols/{symbol}/news`: 완료된 뉴스 분석 조회
- `GET /api/dashboard/summary`: 대시보드 요약 정보 및 최근 이상 탐지 내역 포함
- `DELETE /api/symbols/{symbol}/clear`: 특정 종목의 전체 데이터(가격, 이상 탐지, 뉴스) 강제 삭제 및 리셋 신호 발송

### Socket.IO Events
| Event Name | Kafka Source | Payload Description |
| :--- | :--- | :--- |
| `price:tick` | `stock-prices` | 실시간 주가 변동 데이터 |
| `anomaly:detected` | `anomaly-event` | 주가 이상 탐지 이벤트 |
| `news:progress` | `raw-news` | 뉴스 수집 및 요약 진행 상태 |
| `news:final` | `absa-out` | 뉴스 분석(NLI/ABSA) 완료 데이터 |
| `symbol:clear` | (Internal REST API) | 특정 종목 데이터 초기화(리셋) 신호 |

<br>
<br>

## 설정

- `KAFKA_BOOTSTRAP`: Kafka 브로커 주소
- `DB_HOST`, `DB_NAME`, `DB_USER`, `DB_PASS`: TimescaleDB 접속 정보
