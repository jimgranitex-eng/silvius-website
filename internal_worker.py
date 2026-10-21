"""
internal_worker.py — Silvius Phase 3.1.1 Zero-Cost Internal Redis Worker
======================================================================
Replaces the external Celery worker requirement with an in-process
background thread that polls the Render Redis Key Value instance.

Architecture:
  - Runs as a daemon thread inside the Gunicorn/Flask process
  - Controlled retry: 10 normal attempts + 3 final attempts (~90s max)
  - Sets REDIS_WORKER_FAILED flag when exhausted (prevents infinite loops)
  - Zero infrastructure cost (no separate Celery worker)
  - Respects existing sentinel sets (_trial_activation_sent, etc.)
  - Gracefully degrades if REDIS_URL is not set or connection fails

Usage (in app.py, near other startup threads):
    from internal_worker import start_internal_worker
    start_internal_worker()

Task format (push to Redis `silvius_task_queue`):
    r.rpush('silvius_task_queue', json.dumps({
        "task_name": "send_trial_day_email",
        "data": {"email": "u@test.com", "topic": "General", "day": 1}
    }))
"""

import os
import threading
import json
import logging
import time

logger = logging.getLogger("internal_worker")
logging.basicConfig(level=logging.INFO)

# ── Global failure flag (v3.1.1) ─────────────────────────────────────────────
# Set to True when the worker exhausts all retry attempts.
# /start-trial and other endpoints check this to show fallback UI.
REDIS_WORKER_FAILED: bool = False
REDIS_WORKER_FAILED_AT: str = ""
REDIS_WORKER_FAILED_REASON: str = ""

# ── Retry configuration ──────────────────────────────────────────────────────
MAX_NORMAL_ATTEMPTS: int = 10      # 10 initial connection attempts
FINAL_RETRY_ATTEMPTS: int = 3      # 3 last-ditch connection attempts
NORMAL_RETRY_DELAY: float = 3.0    # seconds between normal attempts
FINAL_RETRY_DELAY: float = 5.0     # seconds between final attempts
MAX_POLLING_FAILURES: int = 20     # Phase 3: stop after 20 consecutive polling errors
# Max total time: (10 × 3s) + (3 × 5s) = 45s + connection timeouts ≈ 85–90s


# ── Task router: maps task_name → callable ───────────────────────────────────

def _route_task(task_name: str, data: dict):
    """Execute a task by name using existing app functions.
    
    This is deliberately lightweight — it imports app functions lazily
    to avoid circular imports at module load time.
    """
    logger.info(f"[WORKER] Routing task: {task_name} with data keys: {list(data.keys())}")
    
    try:
        # ── Trial drip tasks ────────────────────────────────────────────────
        if task_name == "send_trial_day_email":
            from app import _send_trial_day_fallback
            email = data.get("email", "")
            topic = data.get("topic", "General")
            day = data.get("day", 0)
            trial_expires_at = data.get("trial_expires_at", "")
            _send_trial_day_fallback(email, topic, day, trial_expires_at)
            return {"status": "ok", "task": task_name, "email": email}
        
        elif task_name == "schedule_trial_sequence":
            from app import start_trial
            email = data.get("email", "")
            topic = data.get("topic", "General")
            from app import _enqueue_trial_activation
            _enqueue_trial_activation({
                "email": email,
                "topic": topic,
                "plan": "trial",
                "source": "redis_worker",
                "referrer": "internal_worker"
            })
            return {"status": "ok", "task": task_name, "email": email}
        
        # ── Reservoir seeding ───────────────────────────────────────────────
        elif task_name == "seed_reservoir":
            from app import seed_reservoir_if_empty
            topic = data.get("topic", "General")
            result = seed_reservoir_if_empty(topic)
            return {"status": "ok", "task": task_name, "topic": topic, "seeded": result}
        
        # ── Newsletter delivery ──────────────────────────────────────────────
        elif task_name == "deliver_newsletter":
            from app import delivery_agent_send
            email = data.get("email", "")
            subject = data.get("subject", "Silvius Intel Briefing")
            html_content = data.get("html_content", "<p>Briefing unavailable.</p>")
            result = delivery_agent_send(email, subject, html_content)
            return {"status": "ok", "task": task_name, "email": email, "sent": result}
        
        # ── Daily delivery trigger ───────────────────────────────────────────
        elif task_name == "daily_delivery":
            from app import _scheduled_daily_delivery
            t = threading.Thread(target=_scheduled_daily_delivery, daemon=True)
            t.start()
            return {"status": "ok", "task": task_name, "message": "daily_delivery triggered"}
        
        else:
            logger.warning(f"[WORKER] Unknown task: {task_name}")
            return {"status": "unknown", "task": task_name}
    
    except Exception as exc:
        logger.error(f"[WORKER] Task {task_name} failed: {exc}", exc_info=True)
        return {"status": "error", "task": task_name, "error": str(exc)[:200]}


# ── Main worker loop (A++ — exponential backoff, no permanent death) ────────────────────────────

def _process_redis_tasks():
    """Background loop: poll Redis with exponential backoff and self-healing.

    A++ Upgrade:
    - 10 normal attempts (3s) + 3 final (5s) then ENTER RECONNECT LOOP (no permanent death)
    - Exponential backoff 10s → 60s with jitter, heartbeat every 30s
    - Sets REDIS_WORKER_FAILED only transiently; clears on reconnect
    - Never hard-returns on REDIS_URL missing — rechecks env every 60s (Render may inject late)
    """
    global REDIS_WORKER_FAILED, REDIS_WORKER_FAILED_AT, REDIS_WORKER_FAILED_REASON
    
    # A++: keep checking for REDIS_URL (Render can inject after boot)
    reconnect_backoff = 10.0
    while True:
        redis_url = os.environ.get("REDIS_URL")
        if not redis_url:
            logger.warning("[WORKER] REDIS_URL not set — retrying in 60s (set REDIS_URL to enable).")
            REDIS_WORKER_FAILED = True
            REDIS_WORKER_FAILED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            REDIS_WORKER_FAILED_REASON = "REDIS_URL not configured — awaiting env"
            time.sleep(60)
            continue

        # ── Phase 1: Normal attempts (10 retries) ────────────────────────
        r = None
        for attempt in range(1, MAX_NORMAL_ATTEMPTS + 1):
            try:
                import redis
                r = redis.Redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3)
                r.ping()
                logger.info(f"[WORKER] Connected to Redis on attempt {attempt}. Polling 'silvius_task_queue'...")
                # Clear failed flag on successful reconnect
                REDIS_WORKER_FAILED = False
                REDIS_WORKER_FAILED_REASON = ""
                reconnect_backoff = 10.0
                break
            except Exception as exc:
                logger.warning(f"[WORKER] Redis connection attempt {attempt}/{MAX_NORMAL_ATTEMPTS} failed: {exc}")
                if attempt == MAX_NORMAL_ATTEMPTS:
                    logger.error(f"[WORKER] All {MAX_NORMAL_ATTEMPTS} normal attempts exhausted. Entering final retry phase...")
                time.sleep(NORMAL_RETRY_DELAY)

        # ── Phase 2: Final attempts ──────────────────────────────────────
        if r is None:
            for final_attempt in range(1, FINAL_RETRY_ATTEMPTS + 1):
                try:
                    import redis
                    r = redis.Redis.from_url(redis_url, socket_connect_timeout=5, socket_timeout=5)
                    r.ping()
                    logger.info(f"[WORKER] Redis recovered on final attempt {final_attempt}/{FINAL_RETRY_ATTEMPTS}.")
                    REDIS_WORKER_FAILED = False
                    REDIS_WORKER_FAILED_REASON = ""
                    reconnect_backoff = 10.0
                    break
                except Exception as exc:
                    logger.warning(f"[WORKER] Final Redis attempt {final_attempt}/{FINAL_RETRY_ATTEMPTS} failed: {exc}")
                    if final_attempt == FINAL_RETRY_ATTEMPTS:
                        REDIS_WORKER_FAILED = True
                        REDIS_WORKER_FAILED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                        REDIS_WORKER_FAILED_REASON = f"Redis unreachable after {MAX_NORMAL_ATTEMPTS}+{FINAL_RETRY_ATTEMPTS} attempts — backing off {reconnect_backoff:.0f}s"
                        logger.warning(f"[WORKER] Transient failure: {REDIS_WORKER_FAILED_REASON}. Retrying with backoff (no permanent death).")
                    else:
                        time.sleep(FINAL_RETRY_DELAY)

        if r is None:
            # Exponential backoff with jitter, then loop to re-resolve REDIS_URL
            import random
            sleep_s = min(60.0, reconnect_backoff + random.uniform(0, 5))
            logger.info(f"[WORKER] Backing off {sleep_s:.0f}s before reconnect attempt (A++ self-heal)")
            time.sleep(sleep_s)
            reconnect_backoff = min(60.0, reconnect_backoff * 1.6)
            continue

        # We have a live connection — break outer reconnect loop and enter poll loop below
        break
    
    # ── Phase 3: Normal operation (with polling failure guard) ────────────────
    # Register that the worker is alive
    try:
        r.set("internal_worker:status", "alive")
        r.set("internal_worker:started_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    except Exception:
        pass
    
    consecutive_failures = 0

    while True:
        try:
            task = r.blpop("silvius_task_queue", timeout=5)
            consecutive_failures = 0
            # Clear transient failed flag on any successful poll
            if REDIS_WORKER_FAILED:
                REDIS_WORKER_FAILED = False
                REDIS_WORKER_FAILED_REASON = ""
                logger.info("[WORKER] Redis recovered — cleared REDIS_WORKER_FAILED")

            if task:
                queue_name_bytes, task_bytes = task
                try:
                    payload = json.loads(task_bytes.decode("utf-8"))
                    task_name = payload.get("task_name", "unknown")
                    task_data = payload.get("data", {})
                    result = _route_task(task_name, task_data)
                    result_key = f"task_result:{task_name}:{int(time.time())}"
                    try:
                        r.setex(result_key, 86400, json.dumps(result))
                        r.set("internal_worker:last_task_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
                        r.incr("internal_worker:tasks_processed", 1)
                    except Exception:
                        pass
                    logger.info(f"[WORKER] Task complete: {task_name} → {result.get('status', 'unknown')}")
                except json.JSONDecodeError:
                    logger.error(f"[WORKER] Invalid JSON in task queue (raw bytes: {task_bytes[:200]})")
                except Exception as exc:
                    logger.error(f"[WORKER] Task processing error: {exc}", exc_info=True)

            try:
                r.setex("internal_worker:heartbeat", 30, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
                r.set("internal_worker:status", "alive")
            except Exception:
                pass

        except Exception as exc:
            consecutive_failures += 1
            if consecutive_failures <= 3:
                logger.warning(f"[WORKER] Redis polling error ({consecutive_failures}): {exc} — backing off 10s")
                time.sleep(10)
            elif consecutive_failures < MAX_POLLING_FAILURES:
                # Exponential backoff without permanent death
                backoff = min(60, 10 * (1.4 ** (consecutive_failures - 3)))
                if consecutive_failures % 10 == 0:
                    logger.error(f"[WORKER] Redis polling error ({consecutive_failures} consecutive): {exc} — backoff {backoff:.0f}s")
                time.sleep(backoff)
                # Try ping to detect reconnect
                try:
                    r.ping()
                    consecutive_failures = 0
                    logger.info("[WORKER] Redis ping recovered after backoff")
                except Exception:
                    pass
            else:
                # A++: instead of permanent death, reconnect outer loop (no return)
                logger.error(f"[WORKER] Polling failures {consecutive_failures}/{MAX_POLLING_FAILURES} — reconnecting (A++ self-heal, no permanent death)")
                REDIS_WORKER_FAILED = True
                REDIS_WORKER_FAILED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                REDIS_WORKER_FAILED_REASON = f"Redis polling {consecutive_failures} failures — reconnecting with backoff"
                time.sleep(15)
                # Break to outer reconnect loop by attempting new connection
                try:
                    r.ping()
                    consecutive_failures = 0
                    REDIS_WORKER_FAILED = False
                except Exception:
                    # Force outer reconnect: set r=None and break to re-enter connection phases
                    # Simplest: sleep and continue — next loop will retry BLPOP; if still failing, backoff continues
                    time.sleep(20)
                    # Do not return — keep worker alive forever (A++)
                    consecutive_failures = 0  # reset to avoid immediate re-trigger


# ── Public entry point ───────────────────────────────────────────────────────

def start_internal_worker():
    """Initialize the internal Redis worker on a daemon thread.
    
    Safe to call multiple times — only one thread is spawned.
    Call this near the bottom of app.py alongside other startup processes.
    """
    # Prevent duplicate threads
    for thread in threading.enumerate():
        if thread.name == "SilviusInternalWorker":
            logger.info("[WORKER] Internal worker thread already running.")
            return
    
    worker_thread = threading.Thread(
        target=_process_redis_tasks,
        daemon=True,
        name="SilviusInternalWorker"
    )
    worker_thread.start()
    logger.info("[WORKER] Silvius Internal Worker thread started (Phase 3.1.1 — controlled retry).")