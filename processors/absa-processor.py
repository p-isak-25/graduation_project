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
from transformers import AutoTokenizer, AutoModelForSequenceClassification, DebertaV2Tokenizer, logging as transformers_logging

# Suppress Transformers warnings
transformers_logging.set_verbosity_error()

# Kafka configuration
BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP", "tailscale-proxy:20001,192.168.0.100:20000")
IN_TOPIC = os.getenv("KAFKA_IN_TOPIC", "nli-out-absa-in")
OUT_TOPIC = os.getenv("KAFKA_OUT_TOPIC", "absa-out")
GROUP_ID = os.getenv("KAFKA_GROUP_ID", "absa-processor")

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

# Inference function
def infer(sentence, aspect):
    input_text = f"[CLS] {sentence} [SEP] {aspect} [SEP]"
    inputs = tokenizer(
        input_text, 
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

    MODEL_PATH = os.path.join(base_path, "absa_model_weights")

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    logging.info(f"Using device: {device}")

    try:
        logging.info(f"Loading model from: {MODEL_PATH}")
        tokenizer = DebertaV2Tokenizer.from_pretrained(MODEL_PATH)
        logging.info("Tokenizer OK.")

        model = AutoModelForSequenceClassification.from_pretrained(
            MODEL_PATH,
            low_cpu_mem_usage=True,
            dtype=torch.float32,
            offload_folder="offload",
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

    logging.info("ABSA Processor is now polling for messages...")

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
                
                # 분석용 텍스트 선택
                s = payload.get("content", "")
                a = payload.get("symbol", "")
                
                # MOCK 심볼은 내부 추론 시 Google로 치환
                inference_target = "Google" if a == "MOCK" else a
                
                start_time = time.time()
                res = infer(s, inference_target)
                absa_duration = round(time.time() - start_time, 4)

                # Combined output
                out = payload.copy()
                
                if "absa_result" not in out or out["absa_result"] is None:
                    out["absa_result"] = {}
                    
                out["absa_result"].update({
                    "label": res["pred_label"],
                    "score": res["score"],
                    "all_scores": res["all_scores"]
                })
                
                if "processing_stats" not in out["metadata"]:
                    out["metadata"]["processing_stats"] = {}
                out["metadata"]["processing_stats"]["absa_duration"] = absa_duration
                
                out["status"] = "DONE"
                
                if "metadata" not in out:
                    out["metadata"] = {"trace_timestamps": {}}
                if "trace_timestamps" not in out["metadata"]:
                    out["metadata"]["trace_timestamps"] = {}
                    
                out["metadata"]["trace_timestamps"]["absa_processed_at"] = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")

                producer.produce(
                    OUT_TOPIC,
                    value=json.dumps(out, ensure_ascii=False).encode("utf-8"),
                    callback=delivery_report
                )
                producer.flush()
                consumer.commit(message=msg, asynchronous=False)
                logging.info(f"Processed ABSA: {a} -> {res['pred_label']} ({res['score']:.4f})")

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
                except Exception as produce_err:
                    logging.error(f"Failed to produce error message: {produce_err}")
                
                try:
                    consumer.commit(message=msg, asynchronous=False)
                except:
                    pass

    except KeyboardInterrupt:
        logging.info("Interrupted by user.")
    except Exception as fatal_err:
        logging.critical(f"FATAL: Processor loop crashed: {fatal_err}", exc_info=True)
    finally:
        consumer.close()
        logging.info("Processor shut down.")
        if getattr(sys, 'frozen', False):
            input("Press Enter to exit...")

if __name__ == '__main__':
    multiprocessing.freeze_support()
    main()
