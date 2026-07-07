# 📬 DELIVERY SYSTEM — Operational Log
> **System:** Silvius Newsletter Empire OS — Mailroom (Delivery Agent)  
> **Last Updated:** 2026-07-01 23:20 EST  
> **Current Version:** v10.0.0-A++ | 2026-07-01 | A++_DEEP_AUDIT_OVERHAUL  
> **Status:** 🟢 OPERATIONAL (Fail-Closed Security Model)

---

## 📋 System Overview

The delivery system is a **portal-link email model** that sends "unlock emails" to subscribers via the **Resend API**. Each email contains an HMAC-SHA256 signed token that grants 24-hour access to a VIP newsletter portal.

### Flow:
1. Subscriber signs up (or admin triggers resend)
2. Newsletter issue selected from `content_reservoir` DB table
3. "Unlock email" built with HMAC-signed token link
4. `delivery_agent_send()` dispatches via Resend API (or simulation mode)
5. Every send attempt recorded in `delivery_logs` table
6. Reader opens `/api/unlock-edition` to view newsletter + archive

---

## 🔧 Key Components

| Component | File | Purpose |
|-----------|------|---------|
| `delivery_agent_send()` | `app.py:1713-1816` | Main send function (SDK → HTTP → Sim fallback) |
| `delivery_agent_send()` | `agents/delivery_agent.py` | Lightweight wrapper (32 lines) |
| `_sign_token()` | `app.py:252-257` | HMAC-SHA256 token generation (24h expiry) |
| `_verify_token()` | `app.py:259-277` | Token verification + expiry check |
| `_enqueue_trial_activation()` | `app.py:1820-1936` | Trial signup → reservoir seed → email send |
| `delivery_logs` table | SQLite | Audit trail for all send attempts |

---

## 🛡️ Security Gates

```python
# Kill Switch Check (app.py:1722-1727)
if get_app_setting('system_killed') == '1':
    logger.warning(f"[HALT] Delivery to {target_email} blocked: System Kill Switch is ACTIVE.")
    return False
if get_app_setting('division_active_delivery', '1') == '0':
    logger.warning(f"[HALT] Delivery to {target_email} blocked: Delivery Division is INACTIVE.")
    return False
```

**Fail-Closed Model:** If no `RESEND_API_KEY` and `ALLOW_SIMULATE_DELIVERY != '1'`, delivery is **blocked**.

---

## 📊 Delivery Fallback Chain

```
1. Resend SDK (resend_client.emails.send)
   ↓ (if fails)
2. HTTP POST to https://api.resend.com/emails
   ↓ (if no API key)
3. Simulation Mode (only if ALLOW_SIMULATE_DELIVERY=1)
   ↓ (if not enabled)
4. BLOCKED — logged and returns False
```

---

## 🗄️ Database Schema

```sql
-- delivery_logs table (app.py:531-545)
CREATE TABLE IF NOT EXISTS delivery_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT,
    target_email TEXT,
    subject TEXT,
    topic TEXT,
    source TEXT,
    referrer TEXT,
    status TEXT,           -- 'pending', 'sent', 'failed', 'simulated'
    provider_response TEXT,
    article_id INTEGER,
    timestamp INTEGER,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
```

---

## 📅 Timeline & Version History

| Date | Version | Change |
|------|---------|--------|
| 2026-07-01 | v10.0.0-A++ | Deep audit overhaul, HMAC token security, kill switch gates |
| 2026-06-22 | v9.2.9 | Backup created, narrative fix applied |
| 2026-05-06 | v9.2.0 | FBI Forensic Audit sync, compliance scoring added |
| 2026-05-05 | v7.x | Initial delivery agent modularization |
| 2026-04-26 | v6.x | Repair and upgrade plan initiated |

---

## 🔑 Configuration (Environment Variables)

| Variable | Default | Purpose |
|----------|---------|---------|
| `RESEND_API_KEY` | — | Resend API authentication |
| `SENDER_EMAIL` | `admin@silvius.world` | From address |
| `SENDER_DISPLAY_NAME` | `Silvius Empire` | Display name |
| `ALLOW_SIMULATE_DELIVERY` | `0` | Enable simulation mode |
| `TOKEN_SECRET` | Flask secret key | HMAC signing secret |
| `RATE_LIMIT_PER_MIN` | `10` | Rate limit for /start-trial |

---

## 📝 Code Snippet — Core Delivery Function

```python
# app.py:1713-1816 (condensed)
def delivery_agent_send(target_email, subject, html_content):
    """Send email via Resend SDK if available, otherwise fall back to HTTP."""
    sender = os.environ.get('SENDER_EMAIL', 'onboarding@resend.dev')
    api_key = os.environ.get('RESEND_API_KEY', '')

    # Security Gates
    if get_app_setting('system_killed') == '1':
        return False
    if get_app_setting('division_active_delivery', '1') == '0':
        return False

    # Log initial attempt
    log_id = execute_sql("INSERT INTO delivery_logs ...", commit=True, fetch_lastrowid=True)

    # Try Resend SDK first
    if resend_client:
        resp = resend_client.emails.send({...})
        return True

    # Fallback to HTTP POST
    if api_key and api_key.lower() != 'change-me':
        r = requests.post('https://api.resend.com/emails', ...)
        return r.ok

    # Simulation (only if explicitly enabled)
    if os.environ.get('ALLOW_SIMULATE_DELIVERY', '0') == '1':
        return True

    # BLOCKED
    return False
```

---

## 📈 Grade: A-

| Criteria | Score | Notes |
|----------|-------|-------|
| Security | ✅ A+ | Fail-closed, HMAC tokens, kill switch, rate limiting |
| Reliability | ✅ A | Multi-tier fallback (SDK → HTTP → Sim) |
| Audit Trail | ✅ A | Every attempt logged to delivery_logs |
| Error Handling | ✅ A- | Graceful fallbacks, exception logging |
| Documentation | ⚠️ B+ | Inline comments good, external docs sparse |
| Testing | ⚠️ B | No dedicated delivery unit tests found |

**Overall: A-** — Robust, secure delivery pipeline with excellent audit capabilities. Minor gaps in external documentation and dedicated test coverage.

---

## 🔄 Update Log

| Timestamp | Change |
|-----------|--------|
| 2026-07-01 23:20 | Initial log created — full system audit |

---

*This file is a living document. Update whenever delivery-related changes are made.*