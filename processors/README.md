# Processors

NLI와 ABSA 분석 처리를 담당하는 분산 메시지 처리 프로세서입니다.  

Kafka를 통해 실시간으로 뉴스 데이터를 소비하고, NLP 모델을 사용하여 분석한 뒤, 결과를 다시 Kafka에 발행합니다.

<br>
<br>

## 기능

### 1. NLI Processor
- **기본 역할**: 뉴스 본문에서 특정 기업(Aspect)과 관련된 실제 의미적 관계를 분석합니다.
- **주요 파라미터**: `nli-in` 토픽에서 뉴스 데이터를 읽어 분석 후 `nli-out-absa-in`으로 결과를 발행합니다.
- **모델**: DeBERTa-V3 기반 NLI 모델로 뉴스 본문과 분석 대상(Aspect) 간의 논리적 관계(함의, 중립, 모순)를 추론하여 유의미한 정보를 필터링합니다.
  - **사용 모델**: `cross-encoder/nli-deberta-v3-base` (0.2B params)
  <!--
  - **후보 모델**:
    - `MoritzLaurer/DeBERTa-v3-large-mnli-fever-anli-ling-wanli` (0.4B params)
    - `MoritzLaurer/mDeBERTa-v3-base-mnli-xnli` (0.3B params, 다국어 지원)
  -->

### 2. ABSA Processor
- **기본 역할**: 특정 기업(Aspect)에 대한 뉴스 본문의 감성(긍정, 부정, 중립)을 분석합니다.
- **모델**: DeBERTa-V3 기반으로 직접 fine-tuning한 모델을 사용하여 특정 대상(Aspect)에 대한 뉴스 본문의 감성(긍정, 부정, 중립)을 분석합니다.
  - **기초 모델**: `yangheng/deberta-v3-base-absa-v1.1` (0.2B params)
  <!--
  - **후보 모델**:
    - `yangheng/deberta-v3-large-absa-v1.1` (0.4B params)
  -->

<br>
<br>

## 설정

각 프로세서는 다음 환경 변수를 통해 설정할 수 있습니다:

- `KAFKA_BOOTSTRAP`: Kafka 브로커 주소
- `KAFKA_IN_TOPIC`: 입력 토픽 이름
- `KAFKA_OUT_TOPIC`: 출력 토픽 이름
- `KAFKA_GROUP_ID`: Kafka 컨슈머 그룹 ID

<br>
<br>
