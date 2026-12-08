"""Start ZooKeeper and Kafka with the API, and publish each agent's hand-off.

The LangGraph pipeline still runs inside this process. Kafka carries a copy of each
finished stage so another process can read the queue. The full payload is also written
to sqlite_store, which is what the Advisor retrieves from. If Docker or the broker is
down, the analysis still finishes and the SQLite copy is kept.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import threading
import time
from pathlib import Path

log = logging.getLogger("logpulse.kafka")
ROOT = Path(__file__).resolve().parents[2]
COMPOSE = ROOT / "infra" / "kafka-compose.yml"
BROKER = os.getenv("KAFKA_BOOTSTRAP", "127.0.0.1:9092")
TOPIC_AGENTS = "logpulse.agents"
TOPIC_PARSED = "logpulse.parsed"

_ready = False
_starting = False
_producer = None
_consumer_stop = threading.Event()
_consumer: threading.Thread | None = None
_guard = threading.Lock()


def _autostart() -> bool:
    if os.getenv("PYTEST_CURRENT_TEST"):
        return False
    return os.getenv("KAFKA_AUTOSTART", "true").strip().lower() in ("1", "true", "yes", "on")


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=0.4):
            return True
    except OSError:
        return False


def _mark_ready() -> None:
    global _ready, _consumer
    with _guard:
        _ready = True
        if _consumer is not None and _consumer.is_alive():
            return
        _consumer_stop.clear()
        _consumer = threading.Thread(target=_consume, name="logpulse-kafka", daemon=True)
        _consumer.start()
    log.info("Kafka is ready at %s", BROKER)


def _bring_up() -> None:
    """Download and start the containers without holding up the website."""
    global _starting
    log.info("ZooKeeper and Kafka are starting in the background. The site does not wait for them.")
    try:
        subprocess.run(
            ["docker", "compose", "-f", str(COMPOSE), "-p", "logpulse-kafka", "up", "-d"],
            check=True, cwd=ROOT, timeout=600,
        )
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("Kafka did not start (%s). Analyses still run; hand-offs stay in SQLite.", error)
        with _guard:
            _starting = False
        return
    deadline = time.time() + 120
    while time.time() < deadline:
        if _port_open("127.0.0.1", 9092):
            _mark_ready()
            with _guard:
                _starting = False
            return
        time.sleep(1)
    log.warning("Kafka is not accepting connections on 9092 yet. Analyses still run.")
    with _guard:
        _starting = False


def ensure_started() -> str:
    """Use a broker that is already up, or start one without blocking the API."""
    global _starting
    if not _autostart():
        return "skipped"
    if _ready or _port_open("127.0.0.1", 9092):
        _mark_ready()
        return "ready"
    with _guard:
        if _starting:
            return "starting"
        _starting = True
    threading.Thread(target=_bring_up, name="logpulse-kafka-up", daemon=True).start()
    return "starting"


def shutdown() -> None:
    global _producer
    _consumer_stop.set()
    if _producer is not None:
        try:
            _producer.close(timeout=2)
        except Exception:
            pass
        _producer = None


def _client():
    global _producer
    if not _ready:
        return None
    if _producer is None:
        from kafka import KafkaProducer

        _producer = KafkaProducer(
            bootstrap_servers=BROKER,
            value_serializer=lambda value: json.dumps(value).encode(),
            key_serializer=lambda key: key.encode(),
            retries=1,
            request_timeout_ms=4000,
            max_block_ms=4000,
        )
    return _producer


def publish(topic: str, run_id: str, payload: dict) -> None:
    """Queue one hand-off. Never raises: a broker problem must not fail the run."""
    if not _ready:
        return
    try:
        producer = _client()
        if producer is None:
            return
        producer.send(topic, key=run_id, value=payload)
        producer.flush(timeout=4)
    except Exception:
        log.warning("could not publish %s for run %s", topic, run_id, exc_info=True)


def _consume() -> None:
    from kafka import KafkaConsumer

    from app.config import get_settings
    from sqlite_store.db import save_inbox

    while not _consumer_stop.is_set():
        try:
            consumer = KafkaConsumer(
                TOPIC_AGENTS, TOPIC_PARSED,
                bootstrap_servers=BROKER,
                group_id="logpulse-sqlite",
                auto_offset_reset="latest",
                consumer_timeout_ms=1000,
                value_deserializer=lambda raw: json.loads(raw.decode()),
            )
            break
        except Exception:
            log.info("Kafka is not ready for clients yet; the site keeps running")
            if _consumer_stop.wait(3):
                return
    else:
        return
    data_dir = get_settings().data_dir
    while not _consumer_stop.is_set():
        try:
            batch = consumer.poll(timeout_ms=1000)
        except Exception:
            log.warning("Kafka poll failed", exc_info=True)
            continue
        for records in batch.values():
            for record in records:
                body = record.value if isinstance(record.value, dict) else {"raw": record.value}
                key = record.key.decode() if record.key else ""
                run_id = str(body.get("run_id") or key)
                try:
                    save_inbox(data_dir, record.topic, run_id, json.dumps(body)[:20000])
                except Exception:
                    log.warning("could not store a Kafka message", exc_info=True)
    consumer.close()
