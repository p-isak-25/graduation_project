# Front-end

이벤트 기반 실시간 금융 이상 탐지 및 뉴스 감정 분석 투자 보조 플랫폼 **Epoch Pulse.** 의 **Front-end** 입니다.  

사용자에게 실시간 주가 차트, 뉴스 분석 결과, 그리고 상태 대시보드(활성 심볼, 이상 탐지 수, 분석된 뉴스 수, 실시간 알림 카드)를 시각적으로 제공합니다.

<br>
<br>

## 🚀 주요 기능

- **실시간 주가 차트**: 종목별 주가 변동을 시각화합니다.
- **이상치 클러스터링**: 직전 이상치와의 간격이 15분 이내이고 상승/하락 방향이 같은 이상치를 하나의 흐름으로 묶습니다.
- **뉴스 분석 제공**: 뉴스별 감성 점수와 요약·분석 결과, 출처 및 메타데이터를 확인할 수 있습니다.
- **Impact Score 정렬**: NLI 점수, ABSA 감성 점수, 이상치 방향과 뉴스 감성의 일치 여부를 반영해 뉴스 영향도를 계산합니다.
- **이상 현상 알림**: 감지된 이상 현상들을 실시간으로 보여줍니다.

<br>
<br>

## 🛠 기술 스택

- **Framework**: React v18
- **Build Tool**: Vite
- **Charting**: Lightweight Charts
- **Routing**: React Router
- **Styling**: Modern CSS

<br>
<br>

## 📋 프로젝트 구조

```text
front-end/
├── src/
│   ├── components/
│   │   ├── Chart/      # 주가 차트 컴포넌트
│   │   └── News/       # 뉴스 리스트 및 분석 결과 컴포넌트
│   ├── api.js          # Realtime Gateway 연결
│   ├── App.jsx         # 메인 라우팅 및 대시보드 로직
│   ├── App.css         # 글로벌 및 주요 스타일
│   └── main.jsx        # 진입점
├── public/             # 정적 에셋
├── index.html          # HTML 템플릿
└── vite.config.js      # Vite 설정
```

<br>
<br>

## 📦 데이터베이스 연동

**Front-end** 는 **Realtime Gateway** 를 통해 다음의 기능을 수행합니다:
- REST API를 통한 과거 주가, 이상 탐지, 뉴스 히스토리 조회
- Socket.IO를 통한 실시간 주가 틱, 실시간 이상 탐지 이벤트, 뉴스 분석 진행 상태 수신
