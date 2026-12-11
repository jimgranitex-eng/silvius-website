"""
Silvius Support Mini-Bot — handles 90% of tickets automatically.

Tier 1 (Bot-instant): FAQ, billing, password, delivery, unsubscribe
Tier 2 (Bot-drafts + human approves): technical, retention, custom
Tier 3 (Human): legal, complaints, fraud

Pattern inspired by irfanbob26/AI-Chatbot (intents.json) + ConvoStack widget,
but implemented as a single-file Flask-integrated module with 9Router LLM fallback.

Uses: 9Router → Ollama → rule-based fallback. No external deps beyond requests.
"""
import re
import json
import os
import logging
import sqlite3
from datetime import datetime
from typing import Dict, List, Tuple, Optional

logger = logging.getLogger("silvius.support")

# ---------------------------------------------------------------------------
# Knowledge base — Silvius-specific (covers sales/testing phase incoming)
# Structure mimics intents.json: {tag, patterns, responses, category}
# ---------------------------------------------------------------------------
SUPPORT_FAQS = [
    {
        "tag": "newsletter_not_received",
        "category": "delivery",
        "patterns": ["not received", "didn't get newsletter", "where is my newsletter", "missing issue", "no email", "inbox empty", "delivery"],
        "responses": ["Delivery follows your plan: **Starter arrives weekly; Standard and Premium arrive daily**, at your preferred time (check your timezone in Settings). Also check **Spam/Promotions** and add `hello@silvius.world` to contacts. Every issue email carries your personal unlock link — it opens that issue in full, and it is the way to re-read past issues. If an issue is missing, ask here in chat or open a ticket at https://silvius.world/support and the desk will re-send it — email replies can't reach us yet, so chat and the support page are the working doors."],
        "keywords": ["delivery", "email", "inbox", "missing"],
        "auto_resolve": True,
    },
    {
        "tag": "unsubscribe",
        "category": "subscription",
        "patterns": ["unsubscribe", "stop emails", "cancel subscription", "opt out", "remove me", "quit"],
        "responses": ["Instant unsubscribe: click **Unsubscribe** at the bottom of any newsletter, or reply here with your email + `UNSUBSCRIBE`. Unsubscribing stops your mail immediately. To have your data deleted as well, reply `GDPR DELETE <your email>` or open a ticket at https://silvius.world/support and the desk will process the deletion request."],
        "auto_resolve": True,
    },
    {
        "tag": "resubscribe",
        "category": "subscription",
        "patterns": ["resubscribe", "subscribe again", "re-join", "reactivate"],
        "responses": ["Welcome back! Re-subscribe at https://silvius.world/#subscribe — your previous preferences are restored. If your email was on a suppress list, reply with your email and we’ll clear it."],
        "auto_resolve": True,
    },
    {
        "tag": "payment_failed",
        "category": "billing",
        "patterns": ["payment failed", "card declined", "charge failed", "invoice", "billing", "payment", "charge", "stripe"],
        "responses": ["Billing help: Check `https://silvius.world/api/customer-service/payments` for your transaction. Most fails are: expired card or 3D Secure needed. Update your card on Square's own checkout page — for your security we never ask for card details, not even the last digits, by email or chat. The refund policy lives at `/terms`: ask for a refund and we refund in full, at once — any time within 3 months of the end of your last service, duplicates, charged-after-cancel, charged-but-not-delivered and unauthorized charges included. One condition: a customer who takes a refund is closed to further service."],
        "auto_resolve": True,
    },
    {
        "tag": "refund",
        "category": "billing",
        "patterns": ["refund", "money back", "return", "chargeback", "dispute"],
        "responses": ["Refund policy (full text at `/terms`): ask for a refund and we refund in full, at once — no argument. You can ask at any time within 3 months of the end of your last service, and refunds are paid from our refund reserve. That covers every charge, including a duplicate charge, a charge after you cancelled, briefings we didn't deliver, or a charge you say was unauthorized. One condition: a customer who takes a refund is closed to further service — we won't sell to you again. To ask, open a ticket here or at https://silvius.world/support — your request is given a #SIL-REF number and placed in the Owner's Refund Queue. Every refund is decided personally by the owner (James); no bot or AI issues refunds. You will be told the outcome on your ticket."],
        "auto_resolve": False,  # refunds are owner-decided, always human
    },
    {
        "tag": "trial_expired",
        "category": "sales",
        "patterns": ["trial expired", "trial ended", "free trial", "upgrade", "pro plan", "pricing", "how much", "cost"],
        "responses": ["The trial is **3 days, free, no card** — we run it ourselves; Square charges nothing during a trial. Then: **Starter $2.99/mo** (weekly briefing), **Standard $9.99/mo** (daily), **Premium $19.99/mo** (daily — two briefings in every letter: your topic plus a rotating second topic, the Sunday Deep Dive, first-in-line delivery, and priority support). Paid plans bill monthly through Square on the 1st of the month. Compare plans: https://silvius.world/#pricing"],
        "auto_resolve": True,
    },
    {
        "tag": "topic_preference",
        "category": "content",
        "patterns": ["change topic", "preference", "interest", "niche", "customize", "different content"],
        "responses": ["Update topic: `Settings → Topic Preference` in your welcome email, or reply `TOPIC: <niche>` (e.g., `TOPIC: AI startups`). Next issue adapts. Rate issues with 👍/👎 to auto-tune."],
        "auto_resolve": True,
    },
    {
        "tag": "vault_access",
        "category": "access",
        "patterns": ["vault", "archive", "past issues", "access vault", "old newsletter", "unlock"],
        "responses": ["There is no separate vault page to log into: every issue email carries your personal unlock link, and that link opens the full issue. Keep any issue email to re-read it any time. If you've lost them all, open a ticket at https://silvius.world/support with your subscriber email and the desk will re-send your latest issue with a fresh link."],
        "auto_resolve": True,
    },
    {
        "tag": "password_login",
        "category": "access",
        "patterns": ["password", "login", "can't log in", "reset", "forgot", "access denied", "admin"],
        "responses": ["No password needed — Silvius has no subscriber login at all. Your issues arrive by email, and each one carries your personal unlock link for reading it in full. If a link says it has expired, open a ticket at https://silvius.world/support with your subscriber email and the desk will re-send your latest issue with a fresh link."],
        "auto_resolve": True,
    },
    {
        "tag": "schedule_frequency",
        "category": "delivery",
        "patterns": ["frequency", "how often", "schedule", "daily", "weekly", "time", "timezone"],
        "responses": ["Delivery follows your plan: **Starter arrives weekly; Standard and Premium arrive daily**, at your preferred time in your timezone (set in `preferred_delivery_time`). Scheduler dashboard: `/api/admin/scheduler-board` (admin)."],
        "auto_resolve": True,
    },
    {
        "tag": "content_feedback",
        "category": "content",
        "patterns": ["content quality", "feedback", "bad content", "not relevant", "love it", "hate", "suggestion", "improve"],
        "responses": ["Thanks for feedback! Rate each issue: 👍/👎 at the bottom — auto-tunes your next issue. For deep feedback, reply here and our editor AI will log it (`issue_ratings` table) and adapt."],
        "auto_resolve": True,
    },
    {
        "tag": "sales_what_do_i_get",
        "category": "sales",
        "patterns": ["what do i get", "what's included", "features", "benefits", "why subscribe", "value"],
        "responses": ["You get an AI-curated briefing on the topic you chose at signup: **Starter** — one briefing a week ($2.99/mo); **Standard** — a briefing every day ($9.99/mo); **Premium** — a briefing every day plus a second briefing from a rotating second topic in the same letter, the Sunday Deep Dive, first-in-line delivery, and priority support ($19.99/mo), delivered at your preferred time. Every issue carries a star rating, and your ratings shape how your future issues are written. Start with the 3-day free trial (no card) at https://silvius.world/#pricing"],
        "auto_resolve": True,
    },
    {
        "tag": "legal_complaint",
        "category": "escalation",
        "patterns": ["legal", "sue", "lawyer", "complaint", "harassment", "fraud", "scam", "cease", "gdpr request", "data deletion"],
        "responses": ["Escalated — legal/complaint tickets are **Tier 3 human-only**. We’ve opened a priority ticket and notified the team. You’ll get a human reply within 4h. Reference: `/legal` & `/privacy`. For GDPR deletion, reply `GDPR DELETE <email>`."],
        "auto_resolve": False,
    },
    {
        "tag": "general_greeting",
        "category": "general",
        "patterns": ["hello", "hi", "hey", "help", "support", "contact"],
        "responses": ["Hi! I’m **Silvius Bot** — I handle 90% of questions instantly. Try: `Where’s my newsletter?`, `Unsubscribe`, `Payment failed`, `Change topic`. If I miss, you’ll be queued to a human (avg 4h)."],
        "auto_resolve": True,
    },
]

# ---------------------------------------------------------------------------
# Intent scorer (weighted regex, like Cat-Out-Of-The-BOx ExpertRouter)
# ---------------------------------------------------------------------------
INTENT_WEIGHTS = {
    "newsletter_not_received": [(r"not received|didn.?t get|missing|where is my", 4), (r"newsletter|issue|delivery", 2)],
    "unsubscribe": [(r"\bunsubscribe|\bopt out|remove me|stop emails", 5)],
    "payment_failed": [(r"payment|billing|invoice|charge|card declined|stripe", 3)],
    "refund": [(r"refund|money back|chargeback", 4)],
    "trial_expired": [(r"trial|upgrade|pricing|how much|plan|pro", 3)],
    "topic_preference": [(r"topic|preference|niche|customize", 3)],
    "vault_access": [(r"vault|archive|past issues|unlock", 4)],
    "password_login": [(r"password|log.?in|reset|forgot", 3)],
    "schedule_frequency": [(r"frequency|schedule|how often|timezone|daily|weekly", 3)],
    "sales_what_do_i_get": [(r"what do i get|benefits|features|why subscribe", 4)],
    "legal_complaint": [(r"legal|sue|lawyer|complaint|fraud|scam|gdpr", 5)],
    "general_greeting": [(r"^(hi|hello|hey|help)\b", 3)],
}

SENTIMENT_NEG = re.compile(r"\b(angry|upset|frustrat|terrible|awful|hate|sucks|worst|scam|fraud|refund now|immediately)\b", re.I)
SENTIMENT_POS = re.compile(r"\b(love|great|awesome|thanks|appreciate|wonderful|excellent)\b", re.I)

ESCALATION_KEYWORDS = re.compile(r"\b(legal|sue|lawyer|cease|harass|fraud|scam|gdpr|delete all|human|agent|manager|speak to)\b", re.I)


def score_intent(message: str) -> List[Tuple[str, float]]:
    """Return sorted (tag, score)."""
    msg = message.lower()
    scores: Dict[str, float] = {faq["tag"]: 0.0 for faq in SUPPORT_FAQS}
    for tag, patterns in INTENT_WEIGHTS.items():
        for pat, weight in patterns:
            if re.search(pat, msg, re.I):
                scores[tag] += weight
    # Fallback: keyword overlap with patterns
    for faq in SUPPORT_FAQS:
        for pat in faq["patterns"]:
            if pat in msg:
                scores[faq["tag"]] += 1.0
    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    return ranked


def detect_intent(message: str, threshold: float = 2.0) -> Tuple[Optional[str], float, Dict[str, float]]:
    ranked = score_intent(message)
    best, score = ranked[0] if ranked else (None, 0)
    if score < threshold:
        return None, score, dict(ranked)
    return best, score, dict(ranked)


def sentiment(message: str) -> str:
    if SENTIMENT_NEG.search(message):
        return "negative"
    if SENTIMENT_POS.search(message):
        return "positive"
    return "neutral"


def should_escalate(message: str, intent: Optional[str], history_len: int = 0) -> Tuple[bool, str]:
    """Tier 3 escalation rules."""
    if intent == "legal_complaint":
        return True, "legal/complaint intent"
    if intent == "refund" and SENTIMENT_NEG.search(message):
        return True, "refund + negative sentiment"
    if ESCALATION_KEYWORDS.search(message):
        return True, " explicit escalation request"
    if history_len >= 3:
        return True, "3+ exchanges without resolve"
    if sentiment(message) == "negative" and len(message) > 200:
        return True, "long negative message"
    return False, ""


def get_faq(tag: str) -> Optional[Dict]:
    for faq in SUPPORT_FAQS:
        if faq["tag"] == tag:
            return faq
    return None


def canned_answer(tag: str, context: Optional[Dict] = None) -> str:
    faq = get_faq(tag)
    if not faq:
        return ""
    ans = faq["responses"][0]
    if context:
        for k, v in context.items():
            ans = ans.replace("{" + k + "}", str(v))
    return ans


# ---------------------------------------------------------------------------
# LLM fallback via 9Router (or Gemini if configured)
# ---------------------------------------------------------------------------
def llm_answer(prompt: str, system: str = "You are Silvius Support Bot. Be concise, helpful, 2-3 sentences, include links when helpful.", max_tokens: int = 500) -> Optional[str]:
    """Try 9Router OpenAI-compatible, then Gemini, then None."""
    # 1) 9Router
    nine_url = os.getenv("NINE_ROUTER_URL") or os.getenv("OPENAI_BASE_URL") or "http://localhost:20128/v1"
    nine_key = os.getenv("NINE_ROUTER_API_KEY") or os.getenv("OPENAI_API_KEY") or "sk-9router-local"
    nine_model = os.getenv("NINE_ROUTER_MODEL", "auto-balanced")
    if os.getenv("USE_NINE_ROUTER", "1") != "0":
        try:
            import requests
            r = requests.post(f"{nine_url.rstrip('/')}/chat/completions",
                              headers={"Authorization": f"Bearer {nine_key}", "Content-Type": "application/json"},
                              json={"model": nine_model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}], "temperature": 0.4, "max_tokens": max_tokens},
                              timeout=20)
            if r.ok:
                data = r.json()
                content = data.get("choices", [{}])[0].get("message", {}).get("content")
                if content:
                    return content.strip()
        except Exception as e:
            logger.debug("9Router miss: %s", e)
    # 2) Gemini via app's run_ai_task if available
    try:
        from app import run_ai_task  # may fail if not in Flask context
        out = run_ai_task(system, prompt, max_output_tokens=max_tokens)
        if out and "Service unavailable" not in out and "temporarily unavailable" not in out:
            # strip HTML to text
            out = re.sub(r"<[^>]+>", "", out).strip()
            if len(out) > 20:
                return out[:1200]
    except Exception as e:
        logger.debug("run_ai_task miss: %s", e)
    return None


# ---------------------------------------------------------------------------
# DB helpers — support tables (auto-create on first use)
# ---------------------------------------------------------------------------
SUPPORT_SCHEMA = {
    "support_faqs": """
        CREATE TABLE IF NOT EXISTS support_faqs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tag TEXT UNIQUE,
            category TEXT,
            question TEXT,
            answer TEXT,
            keywords TEXT,
            hits INTEGER DEFAULT 0,
            auto_resolve INTEGER DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """,
    "support_tickets": """
        CREATE TABLE IF NOT EXISTS support_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT,
            subject TEXT,
            category TEXT,
            intent TEXT,
            priority TEXT DEFAULT 'normal',
            status TEXT DEFAULT 'open',
            sentiment TEXT,
            auto_resolved INTEGER DEFAULT 0,
            escalated INTEGER DEFAULT 0,
            escalate_reason TEXT,
            session_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            resolved_at TEXT,
            assigned_to TEXT DEFAULT 'bot'
        )
    """,
    "support_messages": """
        CREATE TABLE IF NOT EXISTS support_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ticket_id INTEGER,
            role TEXT,
            content TEXT,
            via TEXT DEFAULT 'bot',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY(ticket_id) REFERENCES support_tickets(id)
        )
    """,
}


def ensure_support_schema(db_path: Optional[str] = None):
    """Idempotent: create support tables + seed FAQs."""
    from db import get_connection
    conn = get_connection(db_path)
    cur = conn.cursor()
    try:
        for ddl in SUPPORT_SCHEMA.values():
            cur.execute(ddl)
        # seed faqs if empty
        cur.execute("SELECT COUNT(*) FROM support_faqs")
        if cur.fetchone()[0] == 0:
            for faq in SUPPORT_FAQS:
                cur.execute("INSERT OR IGNORE INTO support_faqs (tag, category, question, answer, keywords, auto_resolve) VALUES (?, ?, ?, ?, ?, ?)",
                            (faq["tag"], faq["category"], faq["patterns"][0], faq["responses"][0], ",".join(faq["keywords"] if "keywords" in faq else faq["patterns"]), 1 if faq.get("auto_resolve") else 0))
        # Fix wave 2026-12-09 (G-8): a database seeded before the copy
        # correction keeps serving the old newsletter_not_received
        # answer (blanket "sent daily" + an invitation to reply by
        # email, which dies until the MX record lands). Refresh any
        # row still carrying that old copy to the canonical answer;
        # rows edited to anything else are left alone.
        try:
            _nnr = next((f for f in SUPPORT_FAQS
                         if f["tag"] == "newsletter_not_received"), None)
            if _nnr:
                cur.execute(
                    "UPDATE support_faqs SET answer = ? "
                    "WHERE tag = ? AND answer LIKE '%sent daily%'",
                    (_nnr["responses"][0], "newsletter_not_received"))
        except Exception:
            pass
        # Fix-It-All Desk D (G-10 + G-8): refresh rows seeded with the
        # old refund promise (an instant bot refund — contradicts the
        # Owner's Refund Queue law) or the old blanket-daily cadence.
        try:
            for _tag, _like in (("refund", "%will issue instantly%"),
                                ("schedule_frequency", "%Delivery is **daily**%")):
                _f = next((f for f in SUPPORT_FAQS if f["tag"] == _tag), None)
                if _f:
                    cur.execute(
                        "UPDATE support_faqs SET answer = ? "
                        "WHERE tag = ? AND answer LIKE ?",
                        (_f["responses"][0], _tag, _like))
        except Exception:
            pass
        conn.commit()
    finally:
        cur.close()
        conn.close()


def _card_guard(email, text, source='support-bot'):
    """G-N3 (Desk D): redact card data BEFORE storage; record the
    discard on the customer's CRM timeline when known."""
    try:
        import customer_truth as _ct
        from db import get_connection as _gc
        _c = _gc()
        try:
            _, _red = _ct.guard_intake_text(_c, email, text, source=source)
            return _red
        finally:
            _c.close()
    except Exception:
        try:
            import customer_crm as _crm
            return _crm.scan_for_card_data(text)[1]
        except Exception:
            return text


def create_ticket(email: Optional[str], subject: str, category: str, intent: Optional[str], sentiment_val: str, escalated: bool, reason: str, session_id: Optional[str], auto_resolved: bool) -> int:
    from db import execute_sql
    ensure_support_schema()
    subject = _card_guard(email, subject)
    priority = "high" if escalated or sentiment_val == "negative" else "normal"
    if category in ("billing", "escalation"):
        priority = "high"
    # Premium Build-Out (2026-12-10): FRONT-OF-QUEUE SUPPORT — a
    # Premium subscriber's ticket opens at high priority at this
    # door too (the fleet door in app.py applies the same rule).
    if email:
        try:
            from db import fetch_one as _fo
            _sub = _fo("SELECT plan FROM subscribers WHERE email = ?",
                       (str(email).strip().lower(),))
            if _sub and str(_sub.get('plan') or '').strip().lower() == 'premium':
                priority = "high"
        except Exception:
            pass
    status = "resolved" if auto_resolved else ("escalated" if escalated else "open")
    assigned = "human" if escalated else "bot"
    ticket_id = execute_sql(
        "INSERT INTO support_tickets (email, subject, category, intent, priority, status, sentiment, auto_resolved, escalated, escalate_reason, session_id, assigned_to) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (email, subject[:300], category, intent, priority, status, sentiment_val, 1 if auto_resolved else 0, 1 if escalated else 0, reason, session_id, assigned),
        commit=True, fetch_lastrowid=True
    )
    return ticket_id


def add_message(ticket_id: int, role: str, content: str, via: str = "bot"):
    from db import execute_sql
    if role == 'user':
        content = _card_guard(None, content)
    execute_sql("INSERT INTO support_messages (ticket_id, role, content, via) VALUES (?, ?, ?, ?)",
                (ticket_id, role, content, via), commit=True)


def get_subscriber_context(email: Optional[str]) -> Dict[str, str]:
    """Pull last delivery + plan for personalization."""
    if not email:
        return {}
    try:
        from db import fetch_one
        sub = fetch_one("SELECT plan, status, topic_preference FROM subscribers WHERE email=?", (email,))
        log = fetch_one("SELECT created_at, status FROM delivery_logs WHERE target_email=? OR email=? ORDER BY created_at DESC LIMIT 1", (email, email))
        ctx = {}
        if sub:
            ctx["plan"] = sub.get("plan") or "free"
            ctx["topic"] = sub.get("topic_preference") or "your niche"
        if log:
            ctx["last_delivery"] = log.get("created_at") or "recently"
            ctx["last_status"] = log.get("status") or "sent"
        else:
            ctx["last_delivery"] = "today (testing phase, check vault for latest)"
        return ctx
    except Exception:
        return {"last_delivery": "today"}


def answer(message: str, email: Optional[str] = None, session_id: Optional[str] = None, history_len: int = 0) -> Dict:
    """
    Main entry: classify, answer, create ticket, decide auto_resolve.

    Returns dict with: intent, answer, confidence, escalated, ticket_id, category, sentiment
    """
    ensure_support_schema()
    intent, score, all_scores = detect_intent(message)
    sent = sentiment(message)
    escalated, reason = should_escalate(message, intent, history_len)
    faq = get_faq(intent) if intent else None
    category = faq["category"] if faq else "general"
    # Try canned first if high confidence
    canned = None
    if intent and score >= 2.5 and faq:
        ctx = get_subscriber_context(email)
        canned = canned_answer(intent, ctx)
    # LLM fallback for uncovered or low confidence
    llm_text = None
    if canned is None:
        # Build rich prompt with FAQ context
        faq_context = "\n".join([f"- {f['tag']}: {f['responses'][0][:200]}" for f in SUPPORT_FAQS[:8]])
        system = "You are Silvius Support Bot. Answer concisely (2-4 sentences), friendly, include links if helpful. If billing/legal, say you'll escalate."
        prompt = f"User ({sent}, intent={intent or 'unknown'}): {message}\n\nFAQ context:\n{faq_context}\n\nAnswer:"
        llm_text = llm_answer(prompt, system=system)
    final = canned or llm_text or canned_answer("general_greeting", {})
    # Override if escalated
    if escalated and intent != "legal_complaint":
        # still answer but flag escalated
        pass
    auto_resolved = (not escalated) and (faq is not None and faq.get("auto_resolve", True)) and (score >= 2.5 or canned is not None)
    # Create ticket only if needed? Always create for audit; auto_resolved tickets are resolved immediately
    ticket_id = create_ticket(email, message[:120], category, intent, sent, escalated, reason, session_id, auto_resolved)
    add_message(ticket_id, "user", message, via="user")
    add_message(ticket_id, "assistant", final, via="bot" if not escalated else "bot+escalated")
    if auto_resolved:
        # mark resolved
        from db import execute_sql
        execute_sql("UPDATE support_tickets SET resolved_at=CURRENT_TIMESTAMP WHERE id=?", (ticket_id,), commit=True)
        # bump FAQ hits
        if intent:
            try:
                from db import execute_sql as ex
                ex("UPDATE support_faqs SET hits=hits+1 WHERE tag=?", (intent,), commit=True)
            except:
                pass
    return {
        "answer": final,
        "intent": intent,
        "confidence": round(score, 2),
        "category": category,
        "sentiment": sent,
        "escalated": escalated,
        "escalate_reason": reason,
        "ticket_id": ticket_id,
        "auto_resolved": auto_resolved,
        "all_scores": all_scores,
    }
