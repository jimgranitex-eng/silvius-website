"""
internal_worker.py — Silvius Phase 3.1 Zero-Cost Internal Redis Worker
=====================================================================
Replaces the external Celery worker requirement with an in-process
background thread that polls the Render Redis Key Value instance.

Architecture:
  - Runs as a daemon thread inside the Gunicorn/Flask process
  - Blocks on Redis BLPOP → sleeps 5s between checks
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
            # Re-triggers the trial workflow for the given email
            email = data.get("email", "")
            topic = data.get("topic", "General")
            # Schedule via existing trial drip logic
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


# ── Main worker loop ─────────────────────────────────────────────────────────

def _process_redis_tasks():
    """Background loop: continuously poll Redis for new tasks.
    
    Uses BLPOP with 5-second timeout so the loop yields between checks.
    This keeps the background thread from consuming CPU when idle.
    """
    redis_url = os.environ.get("REDIS_URL")
    
    if not redis_url:
        logger.warning("[WORKER] REDIS_URL not set — internal worker is inactive. Set REDIS_URL env var to enable.")
        return
    
    try:
        import redis
        r = redis.Redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3)
        r.ping()
        logger.info(f"[WORKER] Connected to Redis. Polling 'silvius_task_queue'...")
    except Exception as exc:
        logger.warning(f"[WORKER] Redis connection failed ({exc}). Worker inactive — tasks will use sentinel fallbacks.")
        return
    
    # Register that the worker is alive
    try:
        r.set("internal_worker:status", "alive")
        r.set("internal_worker:started_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    except Exception:
        pass
    
    while True:
        try:
            # BLPOP blocks for up to 5 seconds, then returns None if no tasks
            task = r.blpop("silvius_task_queue", timeout=5)
            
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
            logger.error(f"[WORKER] Redis polling error (will retry): {exc}")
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
    logger.info("[WORKER] Silvius Internal Worker thread started (Phase 3.1).")