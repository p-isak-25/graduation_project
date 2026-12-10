import os
import re
import logging
from typing import Optional, Tuple
from openai import OpenAI

logger = logging.getLogger(__name__)

class MultiAISummarizer:
    def __init__(self):
        # OmniRoute (OpenAI 호환) 클라이언트 초기화
        base_url = os.getenv("OMNIROUTE_BASE_URL", "")
        api_key = os.getenv("OMNIROUTE_API_KEY", "")
        
        self.client = None
        try:
            self.client = OpenAI(
                base_url=base_url,
                api_key=api_key,
                timeout=60.0,
                default_headers={
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
                }
            )
            logger.info(f"OmniRoute Summarizer initialized with base_url: {base_url}")
        except Exception as e:
            logger.error(f"Failed to init OmniRoute client: {e}")

    def summarize_article(self, title: str, content: str, symbol: str) -> Optional[Tuple[str, str]]:
        if not self.client:
            logger.error("OmniRoute client is not initialized.")
            return None

        # MOCK 심볼은 내부 프롬프트에서만 Google로 치환
        target_symbol = "Google" if symbol == "MOCK" else symbol

        prompt = f"""
        You are an objective financial journalist.
        Summarize the core facts and context regarding {target_symbol} directly in 1-2 fluent English sentences, without referring to the article itself.

        Headline: {title}
        Content: {content}

        Output ONLY the final summary text in English.
        """

        model_name = "auto"
        try:
            logger.info(f"Attempting summary with OmniRoute Model[{model_name}]")
            response = self.client.chat.completions.create(
                model=model_name,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=1500,
                temperature=0.5
            )
            
            summary_text = response.choices[0].message.content if response.choices else ""
            
            # 응답 객체에 사용된 실제 모델명이 포함되어 있을 수 있으므로 처리
            actual_model = getattr(response, 'model', model_name)

            if summary_text:
                clean_text = self._clean_summary(summary_text)
                logger.info(f"Summary success with OmniRoute Model[{actual_model}]")
                return clean_text, actual_model

        except Exception as e:
            # 상세 에러 정보 추출 시도
            error_msg = str(e)
            if hasattr(e, 'response') and hasattr(e.response, 'text'):
                try:
                    error_msg += f" | Body: {e.response.text}"
                except:
                    pass
            logger.error(f"OmniRoute Model[{model_name}] failed: {error_msg}", exc_info=True)

        return None

    def _clean_summary(self, text: str) -> str:
        """불필요한 서론 및 모델 추론(think) 블록 제거"""
        # <think>...</think> 블록 제거 (열린 태그만 있는 경우도 끝까지 제거)
        text = re.sub(r"<think>.*?(?:</think>|$)\s*", "", text, flags=re.DOTALL)
        return re.sub(r"^(?i)(here is|here's|summary|analysis|as a financial analyst|this is|concise summary).*?:\s*", "", text.strip()).strip()