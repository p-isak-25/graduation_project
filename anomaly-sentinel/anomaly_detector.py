"""
이상 탐지 엔진
Z-score, 이동평균, 변동성 기반 이상 탐지 알고리즘을 제공합니다.
"""

import numpy as np
from typing import Dict, List, Optional, Tuple
from collections import deque
from dataclasses import dataclass
from enum import Enum


class AnomalyType(str, Enum):
    """이상치 유형"""
    Z_SCORE = "z-score"
    MOVING_AVERAGE = "moving-average"
    VOLATILITY = "volatility"
    NONE = "none"


@dataclass
class AnomalyResult:
    """이상 탐지 결과"""
    is_anomaly: bool
    anomaly_type: AnomalyType
    score: float
    message: str
    details: Dict
    is_warmup: bool = False


class AnomalyDetector:
    """다중 알고리즘 이상 탐지기"""

    def __init__(
        self,
        z_score_threshold: float = 3.0,
        ma_window: int = 20,
        ma_threshold_percent: float = 3.0,
        volatility_window: int = 20,
        volatility_multiplier: float = 2.5
    ):
        """
        Args:
            z_score_threshold: Z-score 임계값 (기본 3.0σ)
            ma_window: 이동평균 윈도우 크기
            ma_threshold_percent: 이동평균 대비 임계 퍼센트
            volatility_window: 변동성 계산 윈도우
            volatility_multiplier: 변동성 배수 임계값
        """
        self.z_score_threshold = z_score_threshold
        self.ma_window = ma_window
        self.ma_threshold_percent = ma_threshold_percent
        self.volatility_window = volatility_window
        self.volatility_multiplier = volatility_multiplier

        self.enable_z_score = True
        self.enable_ma = True
        self.enable_volatility = False

        # 티커별 가격 히스토리 저장
        self._price_history: Dict[str, deque] = {}
        self._change_history: Dict[str, deque] = {}

    def _ensure_history(self, ticker: str):
        """티커의 히스토리 초기화"""
        if ticker not in self._price_history:
            self._price_history[ticker] = deque(maxlen=500)
            self._change_history[ticker] = deque(maxlen=500)

    def add_price(self, ticker: str, price: float, change_percent: float):
        """가격 데이터 추가"""
        self._ensure_history(ticker)
        self._price_history[ticker].append(price)
        self._change_history[ticker].append(change_percent)

    def detect_z_score(self, ticker: str, current_change_percent: float) -> AnomalyResult:
        """
        Z-score 기반 이상 탐지
        현재 변동률이 과거 변동률 분포에서 얼마나 벗어나는지 측정
        """
        self._ensure_history(ticker)
        changes = list(self._change_history[ticker])

        if len(changes) < 10:
            return AnomalyResult(
                is_anomaly=False,
                anomaly_type=AnomalyType.Z_SCORE,
                score=0.0,
                message="데이터 부족 (최소 10개 필요)",
                details={"data_points": len(changes)}
            )

        median = np.median(changes)
        # MAD (Median Absolute Deviation)
        mad = np.median(np.abs(changes - median))

        if mad < 0.0001:  # 분포가 너무 좁은 경우
            mad = 0.0001

        # 정규분포 기준으로 표준편차 근사 (1.4826 * MAD)
        std_approx = 1.4826 * mad
        z_score = abs((current_change_percent - median) / std_approx)
        is_anomaly = z_score > self.z_score_threshold

        message = f"Robust Z-score: {z_score:.2f}σ"

        return AnomalyResult(
            is_anomaly=is_anomaly,
            anomaly_type=AnomalyType.Z_SCORE,
            score=z_score,
            message=message,
            details={
                "z_score": round(z_score, 4),
                "median": round(median, 6),
                "mad": round(mad, 6),
                "threshold": self.z_score_threshold
            }
        )

    def detect_moving_average(self, ticker: str, current_price: float) -> AnomalyResult:
        """
        이동평균 기반 이상 탐지
        현재 가격이 이동평균에서 크게 벗어나는지 측정
        """
        self._ensure_history(ticker)
        prices = list(self._price_history[ticker])

        if len(prices) < self.ma_window:
            return AnomalyResult(
                is_anomaly=False,
                anomaly_type=AnomalyType.MOVING_AVERAGE,
                score=0.0,
                message=f"데이터 부족 (최소 {self.ma_window}개 필요)",
                details={"data_points": len(prices)}
            )

        recent_prices = prices[-self.ma_window:]
        
        # 지수이동평균(EMA) 계산
        alpha = 2 / (self.ma_window + 1)
        ema = recent_prices[0]
        for p in recent_prices[1:]:
            ema = alpha * p + (1 - alpha) * ema

        if ema < 0.0001:
            ema = 0.0001

        deviation_percent = ((current_price - ema) / ema) * 100
        is_anomaly = abs(deviation_percent) > self.ma_threshold_percent

        message = f"EMA({self.ma_window}) 대비 {deviation_percent:+.2f}%"

        return AnomalyResult(
            is_anomaly=is_anomaly,
            anomaly_type=AnomalyType.MOVING_AVERAGE,
            score=abs(deviation_percent),
            message=message,
            details={
                "ema": round(ema, 2),
                "deviation_percent": round(deviation_percent, 4),
                "threshold_percent": self.ma_threshold_percent
            }
        )

    def detect_volatility(self, ticker: str, current_change_percent: float) -> AnomalyResult:
        """
        변동성 기반 이상 탐지
        최근 변동성 대비 현재 변동이 큰지 측정
        """
        self._ensure_history(ticker)
        changes = list(self._change_history[ticker])

        if len(changes) < self.volatility_window:
            return AnomalyResult(
                is_anomaly=False,
                anomaly_type=AnomalyType.VOLATILITY,
                score=0.0,
                message=f"데이터 부족 (최소 {self.volatility_window}개 필요)",
                details={"data_points": len(changes)}
            )

        recent_changes = changes[-self.volatility_window:]
        recent_volatility = np.std(recent_changes)

        if recent_volatility < 0.0001:
            recent_volatility = 0.0001

        threshold = recent_volatility * self.volatility_multiplier
        is_anomaly = abs(current_change_percent) > threshold

        ratio = abs(current_change_percent) / recent_volatility if recent_volatility > 0 else 0
        message = f"변동성 비율: {ratio:.2f}x"

        return AnomalyResult(
            is_anomaly=is_anomaly,
            anomaly_type=AnomalyType.VOLATILITY,
            score=ratio,
            message=message,
            details={
                "recent_volatility": round(recent_volatility, 6),
                "current_change": round(current_change_percent, 4),
                "threshold": round(threshold, 6),
                "multiplier": self.volatility_multiplier
            }
        )

    def detect_all(self, ticker: str, price: float, change_percent: float, is_warmup: bool = False) -> AnomalyResult:
        """
        모든 알고리즘을 실행하고 가장 높은 이상 점수를 반환

        Returns:
            가장 심각한 이상 탐지 결과
        """
        # 먼저 가격 데이터 추가
        self.add_price(ticker, price, change_percent)

        # 각 알고리즘 실행
        results = []
        if self.enable_z_score:
            results.append(self.detect_z_score(ticker, change_percent))
        if self.enable_ma:
            results.append(self.detect_moving_average(ticker, price))
        if self.enable_volatility:
            results.append(self.detect_volatility(ticker, change_percent))

        anomaly_results = [r for r in results if r.is_anomaly]

        if not anomaly_results:
            return AnomalyResult(
                is_anomaly=False,
                anomaly_type=AnomalyType.NONE,
                score=0.0,
                message="정상 범위",
                details={},
                is_warmup=is_warmup
            )

        # 가장 높은 점수의 이상 탐지 결과 반환
        max_result = max(anomaly_results, key=lambda r: r.score)
        max_result.is_warmup = is_warmup
        return max_result

    def get_algorithm_status(self, ticker: str) -> Dict:
        """각 알고리즘의 현재 상태 반환"""
        self._ensure_history(ticker)
        return {
            "data_points": len(self._price_history[ticker]),
            "z_score_threshold": self.z_score_threshold,
            "ma_window": self.ma_window,
            "ma_threshold_percent": self.ma_threshold_percent,
            "volatility_window": self.volatility_window,
            "volatility_multiplier": self.volatility_multiplier
        }