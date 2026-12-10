import os
import json
import logging
import torch
import sys
import multiprocessing
import socket
import time
from datetime import datetime, timezone
from confluent_kafka import Consumer, Producer
from transformers import AutoTokenizer, AutoModelForSequenceClassification, logging as transformers_logging

# Suppress Transformers warnings
transformers_logging.set_verbosity_error()

# Kafka configuration
BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "tailscale-proxy:20001,192.168.0.100:20000")
IN_TOPIC = os.getenv("KAFKA_IN_TOPIC", "nli-in")
OUT_TOPIC = os.getenv("KAFKA_OUT_TOPIC", "nli-out-absa-in")
REPORT_TOPIC = os.getenv("KAFKA_REPORT_TOPIC", "absa-out")
GROUP_ID = os.getenv("KAFKA_GROUP_ID", "nli-processor")

# Logging configuration
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s'
)

# Global variables
device = None
tokenizer = None
model = None
id2label = None

TICKER_TO_NAME = {
    "MOCK": "Google",
    "NVDA": "Nvidia",
    "AAPL": "Apple",
    "MSFT": "Microsoft",
    "AMZN": "Amazon",
    "GOOGL": "Google",
    "AVGO": "Broadcom",
    "META": "Meta",
    "TSLA": "Tesla",
    "BRK-B": "Berkshire Hathaway",
    "WMT": "Walmart",
    "LLY": "Eli Lilly",
    "JPM": "JPMorgan Chase",
    "XOM": "ExxonMobil",
    "JNJ": "Johnson & Johnson",
    "V": "Visa",
    "COST": "Costco",
    "MA": "Mastercard",
    "ORCL": "Oracle",
    "MU": "Micron Technology",
    "BTC-USD": "Bitcoin"
}

# Robust decoding utility
def decode_payload(raw_value):
    if not raw_value:
        return None
    if isinstance(raw_value, str):
        return raw_value
    for enc in ["utf-8", "cp949"]:
        try:
            return raw_value.decode(enc)
        except (UnicodeDecodeError, AttributeError):
            continue
    return raw_value.decode("utf-8", errors="replace")

# NLI inference function
def infer(sentence1, sentence2):
    inputs = tokenizer(
        sentence1, 
        sentence2,
        return_tensors="pt", 
        truncation=True, 
        max_length=512,
        padding='max_length'
    ).to(device)
    
    with torch.no_grad():
        outputs = model(**inputs)
        probs = torch.softmax(outputs.logits, dim=-1)[0]
        pred_idx = torch.argmax(probs).item()
        
    all_scores = {id2label[i]: float(probs[i].item()) for i in range(len(probs))}
        
    return {
        "pred_label": id2label[pred_idx],
        "score": float(probs[pred_idx].item()),
        "all_scores": all_scores
    }

def delivery_report(err, msg):
    if err is not None:
        logging.error(f"Produce failed: {err}")

# Main loop execution
def main():
    global device, tokenizer, model, id2label

    if getattr(sys, 'frozen', False):
        base_path = sys._MEIPASS
    else:
        base_path = os.path.dirname(os.path.abspath(__file__))

    MODEL_PATH = os.path.join(base_path, "nli_model_weights")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    logging.info(f"Using device: {device}")

    try:
        logging.info(f"Loading model from: {MODEL_PATH}")
        tokenizer = AutoTokenizer.from_pretrained(MODEL_PATH)
        model = AutoModelForSequenceClassification.from_pretrained(
            MODEL_PATH,
            low_cpu_mem_usage=True,
            device_map=device
        )
        model.eval()
        id2label = model.config.id2label
        logging.info("Model loaded successfully.")
    except Exception as e:
        logging.error(f"Error loading model: {e}", exc_info=True)
        if getattr(sys, 'frozen', False):
            input("Press Enter to exit...")
        sys.exit(1)

    # Network dynamic check
    def check_socket(host, port, timeout=1.5):
        try:
            with socket.create_connection((host, int(port)), timeout=timeout):
                return True
        except Exception:
            return False

    try:
        servers = BOOTSTRAP.split(",")
        actual_bootstrap = None
        conn_type = "Unknown"

        # 1. Try Tailscale first
        ts_server = next((s for s in servers if "tailscale" in s.lower() or "100." in s), None)
        if ts_server:
            h, p = ts_server.split(":")
            if check_socket(h, p):
                actual_bootstrap = ts_server
                conn_type = "Tailscale"

        # 2. Try LAN if Tailscale failed
        if not actual_bootstrap:
            lan_server = next((s for s in servers if "tailscale" not in s.lower() and "100." not in s), None)
            if lan_server:
                h, p = lan_server.split(":")
                if check_socket(h, p):
                    actual_bootstrap = lan_server
                    conn_type = "Local LAN"

        if not actual_bootstrap:
            actual_bootstrap = BOOTSTRAP
            logging.warning("All network checks failed. Falling back to default list.")
        else:
            logging.info(f"Verified {conn_type} Connection, using broker: {actual_bootstrap}")
            
        kafka_logger = logging.getLogger('kafka')
        kafka_logger.setLevel(logging.CRITICAL)

        consumer = Consumer({
            "bootstrap.servers": actual_bootstrap,
            "group.id": GROUP_ID,
            "auto.offset.reset": "earliest",
            "enable.auto.commit": False,
            'socket.timeout.ms': 10000,
            'session.timeout.ms': 10000,
            'heartbeat.interval.ms': 3000,
            'log_level': 0
        })
        consumer.subscribe([IN_TOPIC])
        producer = Producer({
            "bootstrap.servers": actual_bootstrap,
            'log_level': 0
        })
        logging.info("Kafka connection initialized.")
    except Exception as e:
        logging.error(f"Kafka connection error: {e}")
        if getattr(sys, 'frozen', False):
            input("Press Enter to exit...")
        sys.exit(1)

    logging.info("NLI Processor is now polling for messages...")

    try:
        while True:
            try:
                msg = consumer.poll(1.0)
            except UnicodeDecodeError as poll_err:
                logging.error(f"Consumer poll UnicodeDecodeError (likely in key/headers): {poll_err}")
                continue
            except Exception as e:
                logging.error(f"Consumer poll error: {e}")
                continue
                
            if msg is None:
                continue
            if msg.error():
                logging.warning(f"Consumer error: {msg.error()}")
                continue

            try:
                payload_raw = msg.value()
                payload_str = decode_payload(payload_raw)
                if not payload_str:
                    continue
                
                payload = json.loads(payload_str)
                
                s = payload.get("content", "")
                a = payload.get("symbol", "")
                news_id = payload.get("news_id", "")
                
                # 심볼을 실제 회사명/자산명으로 치환하여 NLI 추론 성능 향상
                target_name = TICKER_TO_NAME.get(a, a)
                inference_target = f"This news is about {target_name}."
                
                start_time = time.time()
                res = infer(s, inference_target)
                nli_duration = round(time.time() - start_time, 4)

                entailment_score = res["all_scores"].get("entailment", 0.0)
                
                # NLI 통과 시 (Entailment 점수 0.5 이상)
                out = payload.copy()
                
                if "nli_result" not in out or out["nli_result"] is None:
                    out["nli_result"] = {}
                    
                out["nli_result"].update({
                    "label": res["pred_label"],
                    "score": res["score"],
                    "all_scores": res["all_scores"]
                })
                
                if "processing_stats" not in out["metadata"]:
                    out["metadata"]["processing_stats"] = {}
                out["metadata"]["processing_stats"]["nli_duration"] = nli_duration
                
                if "metadata" not in out:
                    out["metadata"] = {"trace_timestamps": {}}
                if "trace_timestamps" not in out["metadata"]:
                    out["metadata"]["trace_timestamps"] = {}
                    
                out["metadata"]["trace_timestamps"]["nli_processed_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

                if entailment_score >= 0.5:
                    out["status"] = "NLI_PASSED"

                    producer.produce(
                        OUT_TOPIC,
                        value=json.dumps(out, ensure_ascii=False).encode("utf-8"),
                        callback=delivery_report
                    )
                    producer.flush()
                    logging.info(f"Passed to ABSA: {a} -> {res['pred_label']} (Entailment: {entailment_score:.4f})")
                else:
                    drop_reason = f"Low relevance score: {entailment_score:.4f} (Threshold: 0.5)"
                    logging.info(f"Dropped: {a} -> {res['pred_label']} ({drop_reason})")
                    
                    out["status"] = "NLI_DROPPED"
                    
                    # Dashboard에 알림 전송 (absa-processor 우회)
                    producer.produce(
                        REPORT_TOPIC,
                        value=json.dumps(out, ensure_ascii=False).encode("utf-8"),
                        callback=delivery_report
                    )
                    producer.flush()

                consumer.commit(message=msg, asynchronous=False)

            except Exception as e:
                logging.error(f"Message processing error: {e}")
                try:
                    raw_msg = msg.value()
                    decoded_msg = decode_payload(raw_msg)
                    error_payload = {
                        "status": "error",
                        "error_message": str(e),
                        "original_message": decoded_msg,
                        "source_topic": msg.topic(),
                        "source_offset": msg.offset()
                    }
                    producer.produce(OUT_TOPIC, value=json.dumps(error_payload, ensure_ascii=False).encode("utf-8"))
                    producer.flush()
                except:
                    pass
                consumer.commit(message=msg, asynchronous=False)

    except KeyboardInterrupt:
        logging.info("Interrupted by user.")
    finally:
        consumer.close()
        logging.info("Processor shut down.")

if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
