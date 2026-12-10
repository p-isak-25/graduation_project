import pandas as pd
import numpy as np
from datetime import datetime
import time
import os

class HistoricalDataStreamer:
    """미리 저장된 과거 주가 CSV 데이터를 순차적으로 스트리밍하는 클래스"""
    
    def __init__(self, data_path: str):
        self.data_path = data_path
        self._df = None
        self._current_index = 0
        self._total_rows = 0
        self._is_ready = False
        self.ticker = ""
        
        self.load_data()
        
    def load_data(self):
        """CSV 데이터를 pandas DataFrame으로 로드 및 전처리"""
        if not os.path.exists(self.data_path):
            raise FileNotFoundError(f"Data file not found: {self.data_path}")
            
        self._df = pd.read_csv(self.data_path)
        
        # timestamp 형식 변환 및 정렬
        if 'timestamp' in self._df.columns:
            self._df['timestamp'] = pd.to_datetime(self._df['timestamp'])
            self._df.sort_values('timestamp', inplace=True)
            self._df.reset_index(drop=True, inplace=True)
            
        self._total_rows = len(self._df)
        self._current_index = 0
        
        if self._total_rows > 0 and 'symbol' in self._df.columns:
            self.ticker = self._df.iloc[0]['symbol']
        else:
            self.ticker = "UNKNOWN"
            
        self._is_ready = True
        
    def reset(self):
        """스트리밍 인덱스 초기화"""
        self._current_index = 0
        
    def get_warmup_data(self, window: int = 50):
        """
        알고리즘을 준비 완료 상태로 만들기 위해
        초기 N개의 캔들을 한꺼번에 반환 (스트리밍 인덱스는 증가함)
        """
        if not self._is_ready or self._total_rows == 0:
            return []
            
        end_idx = min(window, self._total_rows)
        warmup_df = self._df.iloc[0:end_idx]
        self._current_index = end_idx
        
        results = []
        
        for i in range(len(warmup_df)):
            row = warmup_df.iloc[i]
            current_price = row['close']
            
            if i == 0:
                prev_price = current_price
            else:
                prev_price = warmup_df.iloc[i-1]['close']
                
            change_amount = current_price - prev_price
            change_percent = (change_amount / prev_price * 100) if prev_price > 0 else 0
            
            # timezone 처리를 위해 isoformat 사용
            ts_str = row['timestamp'].isoformat() if hasattr(row['timestamp'], 'isoformat') else str(row['timestamp'])
            volume = int(row['volume']) if 'volume' in row and pd.notna(row['volume']) else None
            
            results.append({
                "ticker": self.ticker,
                "timestamp": ts_str,
                "price": round(current_price, 2),
                "previous_price": round(prev_price, 2),
                "change_amount": round(change_amount, 2),
                "change_percent": round(change_percent, 4),
                "volume": volume,
                "is_warmup": True
            })
            
        return results

    def get_next_tick(self):
        """다음 캔들 1개를 반환"""
        if not self._is_ready or self._current_index >= self._total_rows:
            return None
            
        row = self._df.iloc[self._current_index]
        current_price = row['close']
        
        if self._current_index == 0:
            prev_price = current_price
        else:
            prev_price = self._df.iloc[self._current_index - 1]['close']
            
        change_amount = current_price - prev_price
        change_percent = (change_amount / prev_price * 100) if prev_price > 0 else 0
        
        ts_str = row['timestamp'].isoformat() if hasattr(row['timestamp'], 'isoformat') else str(row['timestamp'])
        volume = int(row['volume']) if 'volume' in row and pd.notna(row['volume']) else None
        
        result = {
            "ticker": self.ticker,
            "timestamp": ts_str,
            "price": round(current_price, 2),
            "previous_price": round(prev_price, 2),
            "change_amount": round(change_amount, 2),
            "change_percent": round(change_percent, 4),
            "volume": volume,
            "is_warmup": False
        }
        
        self._current_index += 1
        return result
        
    def get_progress(self):
        """스트리밍 진행률 반환 (0.0 ~ 1.0)"""
        if self._total_rows == 0:
            return 0.0
        return self._current_index / self._total_rows
    
    def is_finished(self):
        """스트리밍 종료 여부"""
        return self._current_index >= self._total_rows

