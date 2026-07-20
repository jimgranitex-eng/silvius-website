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


# ── Main worker loop (v3.1.1 — controlled retry) ────────────────────────────

def _process_redis_tasks():
    """Background loop: poll Redis with controlled retry limits.
    
    Phase 3.1.1 Upgrade:
    - 10 normal attempts (3s apart)
    - 3 final attempts (5s apart)
    - Sets global REDIS_WORKER_FAILED flag on exhaustion
    - Total runtime capped at ~85–90 seconds
    
    This prevents infinite loops and log spam while giving the trial
    page a clear signal to display fallback mode.
    """
    global REDIS_WORKER_FAILED, REDIS_WORKER_FAILED_AT, REDIS_WORKER_FAILED_REASON
    
    redis_url = os.environ.get("REDIS_URL")
    
    if not redis_url:
        logger.warning("[WORKER] REDIS_URL not set — internal worker is inactive. Set REDIS_URL env var to enable.")
        REDIS_WORKER_FAILED = True
        REDIS_WORKER_FAILED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        REDIS_WORKER_FAILED_REASON = "REDIS_URL not configured"
        return
    
    # ── Phase 1: Normal attempts (10 retries) ────────────────────────────────
    r = None
    for attempt in range(1, MAX_NORMAL_ATTEMPTS + 1):
        try:
            import redis
            r = redis.Redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3)
            r.ping()
            logger.info(f"[WORKER] Connected to Redis on attempt {attempt}. Polling 'silvius_task_queue'...")
            break  # Success — exit retry loop
        except Exception as exc:
            logger.warning(f"[WORKER] Redis connection attempt {attempt}/{MAX_NORMAL_ATTEMPTS} failed: {exc}")
            if attempt == MAX_NORMAL_ATTEMPTS:
                logger.error(f"[WORKER] All {MAX_NORMAL_ATTEMPTS} normal attempts exhausted. Entering final retry phase...")
            time.sleep(NORMAL_RETRY_DELAY)
    
    # ── Phase 2: Final attempts ──────────────────────────────────────────────
    if r is None:
        for final_attempt in range(1, FINAL_RETRY_ATTEMPTS + 1):
            try:
                import redis
                r = redis.Redis.from_url(redis_url, socket_connect_timeout=5, socket_timeout=5)
                r.ping()
                logger.info(f"[WORKER] Redis recovered on final attempt {final_attempt}/{FINAL_RETRY_ATTEMPTS}.")
                break
            except Exception as exc:
                logger.warning(f"[WORKER] Final Redis attempt {final_attempt}/{FINAL_RETRY_ATTEMPTS} failed: {exc}")
                if final_attempt == FINAL_RETRY_ATTEMPTS:
                    # ── Permanent failure ────────────────────────────────────
                    REDIS_WORKER_FAILED = True
                    REDIS_WORKER_FAILED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                    REDIS_WORKER_FAILED_REASON = f"Redis unreachable after {MAX_NORMAL_ATTEMPTS}+{FINAL_RETRY_ATTEMPTS} attempts"
                    logger.critical(f"[WORKER] PERMANENT FAILURE: {REDIS_WORKER_FAILED_REASON}. Worker stopped. Fallback mode will be used.")
                    return
                time.sleep(FINAL_RETRY_DELAY)
    
    # If we got here with no connection, bail out
    if r is None:
        REDIS_WORKER_FAILED = True
        REDIS_WORKER_FAILED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        REDIS_WORKER_FAILED_REASON = "Failed to create Redis client after all retries"
        return
    
    # ── Phase 3: Normal operation (with polling failure guard) ────────────────
    # Register that the worker is alive
    try:
        r.set("internal_worker:status", "alive")
        r.set("internal_worker:started_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    except Exception:
        pass
    
    consecutive_failures = 0  # v3.1.1 hotfix: stop after MAX_POLLING_FAILURES
    
    while True:
        try:
            # BLPOP blocks for up to 5 seconds, then returns None if no tasks
            task = r.blpop("silvius_task_queue", timeout=5)
            consecutive_failures = 0  # Reset on any successful connection
            
            if task:
                queue_name_bytes, task_bytes = task
                try:
                    payload = json.loads(task_bytes.decode("utf-8"))
                    task_name = payload.get("task_name", "unknown")
                    task_data = payload.get("data", {})
                    
                    result = _route_task(task_name, task_data)
                    
                    # Store result in Redis for admin inspection (expires after 24h)
                    result_key = f"task_result:{task_name}:{int(time.time())}"
                    r.setex(result_key, 86400, json.dumps(result))
                    
                    # Update worker heartbeat
                    r.set("internal_worker:last_task_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
                    r.incr("internal_worker:tasks_processed", 1)
                    
                    logger.info(f"[WORKER] Task complete: {task_name} → {result.get('status', 'unknown')}")
                    
                except json.JSONDecodeError:
                    logger.error(f"[WORKER] Invalid JSON in task queue (raw bytes: {task_bytes[:200]})")
                except Exception as exc:
                    logger.error(f"[WORKER] Task processing error: {exc}", exc_info=True)
            
            # Update heartbeat periodically even when idle
            try:
                r.setex("internal_worker:heartbeat", 30, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
            except Exception:
                pass
                
        except Exception as exc:
            consecutive_failures += 1
            if consecutive_failures <= 3:
                logger.warning(f"[WORKER] Redis polling error ({consecutive_failures}/{MAX_POLLING_FAILURES}): {exc}")
            elif consecutive_failures == MAX_POLLING_FAILURES:
                logger.critical(f"[WORKER] Polling failures exceeded {MAX_POLLING_FAILURES}. Stopping worker permanently.")
                REDIS_WORKER_FAILED = True
                REDIS_WORKER_FAILED_AT = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                REDIS_WORKER_FAILED_REASON = f"Redis polling timeout after {MAX_POLLING_FAILURES} consecutive failures"
                return
            elif consecutive_failures % 10 == 0:
                logger.error(f"[WORKER] Redis polling error ({consecutive_failures}/{MAX_POLLING_FAILURES} consecutive): {exc}")
            time.sleep(10)  # Back off on connection errors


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