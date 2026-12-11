"""
Email delivery system for Silvius.
3-tier fallback: Resend SDK -> HTTP POST -> Simulation -> Blocked.

All delivery attempts are logged to delivery_logs table.
"""
import os
import time
import logging
import datetime
from typing import Optional

import requests

from db import execute_sql

try:
    from legal_guard import legal_guard
except ImportError:
    legal_guard = None

logger = logging.getLogger('silvius.delivery')


def delivery_agent_send(
    target_email: str,
    subject: str,
    html_content: str,
    article_id=None,
    get_app_setting_fn=None,
    resend_client=None,
) -> bool:
    """Send email via Resend SDK if available, otherwise fall back to HTTP.
    Always record an entry in delivery_logs.

    Args:
        target_email: Recipient email address
        subject: Email subject line
        html_content: HTML body
        get_app_setting_fn: Function to check app settings (kill switch, etc.)
        resend_client: Initialized Resend SDK client (optional)
    """
    # One sender identity (Customer-Journey Fix Wave, Finding 9):
    # hello@silvius.world — the address the FAQ tells customers to
    # whitelist. (A Render env override of SENDER_EMAIL /
    # SENDER_DISPLAY_NAME still wins; the house values are the
    # defaults every path now agrees on.)
    sender = os.environ.get('SENDER_EMAIL', 'hello@silvius.world')
    display = os.environ.get('SENDER_DISPLAY_NAME', 'Silvius')
    api_key = os.environ.get('RESEND_API_KEY', '')

    # Security gates
    if get_app_setting_fn:
        if get_app_setting_fn('system_killed') == '1':
            logger.warning("[HALT] Delivery to %s blocked: System Kill Switch is ACTIVE.", target_email)
            return False
        if get_app_setting_fn('division_active_delivery', '1') == '0':
            logger.warning("[HALT] Delivery to %s blocked: Delivery Division is INACTIVE.", target_email)
            return False

    # Suppression gate (Assurance Pass 2026-12-10, Leg 7 — mirrors app.py's
    # choke-point guard): a subscriber row in cancelled/unsubscribed status
    # is never mailed, whichever caller asks. Non-subscribers pass; a lookup
    # failure refuses (fail-closed).
    try:
        from db import fetch_one as _fetch_one
        _sub_row = _fetch_one("SELECT status FROM subscribers WHERE email = ?", (target_email,))
    except Exception as _sup_e:
        logger.warning("[SUPPRESSION-GATE] Delivery to %s refused: status lookup failed: %s", target_email, _sup_e)
        return False
    if _sub_row and str(_sub_row.get('status') or '').strip().lower() in ('cancelled', 'unsubscribed'):
        logger.warning("[SUPPRESSION-GATE] Delivery to %s refused: subscriber status=%s", target_email, _sub_row.get('status'))
        return False

    # Provider suppression list (Assurance A-1, 2026-12-10 — mirrors
    # app.py): a bounce/complaint suppression recorded by the Resend
    # webhook is honoured directly, so a later subscriber-status write
    # cannot resurrect the address. Lookup failure refuses (fail-closed).
    try:
        import send_integrity as _si_sup
        from db import get_connection as _gc_sup
        _sup_conn = _gc_sup()
        try:
            _si_sup.ensure_schema(_sup_conn)
            _sup_row = _si_sup.is_suppressed(_sup_conn, target_email)
        finally:
            _sup_conn.close()
    except Exception as _sup_e:
        logger.warning("[SUPPRESSION-GATE] Delivery to %s refused: suppression lookup failed: %s", target_email, _sup_e)
        return False
    if _sup_row:
        logger.warning("[SUPPRESSION-GATE] Delivery to %s refused: suppression kind=%s since %s", target_email, _sup_row.get('kind'), _sup_row.get('created_at'))
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, 'refused_suppressed', ?, CURRENT_TIMESTAMP)",
                (target_email, subject, f"suppression kind={_sup_row.get('kind')}"),
                commit=True,
            )
        except Exception as e:
            logger.debug('Failed to insert suppression refusal log: %s', e)
        return False

    # ---- Content guard (Customer-Journey Fix Wave, Finding 3 —
    # mirrors app.py's choke point): no letter carrying an unfilled
    # template placeholder or an internal build marker leaves
    # through this parallel send copy either. The 2026-12-10
    # customer letter printed a literal "{article_id}" and an
    # internal build string; the guard makes that class of defect
    # undeliverable on every path. Fail-closed on guard error.
    try:
        import customer_surface as _cs_guard
        _guard_extra = []
        try:
            from app import CURRENT_ENGINE_VERSION as _cev_g, FORENSIC_AUDIT_STAMP as _fas_g
            _guard_extra = [_cev_g, _fas_g]
        except Exception:
            pass
        _guard_reason = _cs_guard.guard_reason(
            subject, html_content, extra_markers=_guard_extra)
    except Exception as _cg_e:
        logger.warning("[CONTENT-GUARD] Delivery to %s refused: guard error (fail-closed): %s", target_email, _cg_e)
        return False
    if _guard_reason:
        logger.warning("[CONTENT-GUARD] Delivery to %s refused: %s", target_email, _guard_reason)
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, 'refused_content_guard', ?, CURRENT_TIMESTAMP)",
                (target_email, subject, _guard_reason[:400]),
                commit=True,
            )
        except Exception as e:
            logger.debug('Failed to insert content-guard refusal log: %s', e)
        return False

    # ---- Asset gate + per-customer duplicate gate (CC-5/CC-1,
    # 2026-12-10): this parallel send copy previously ran with NO asset
    # gate at all — a caller on it bypassed the whole code-binding
    # system. It now runs the same implementation as app.py's choke
    # point: asset_registry.gate_for_send resolves the asset behind the
    # exact HTML, and duplicate_serve_check refuses a repeat serve of
    # that asset to this recipient (an identical retry of the same
    # logical send passes — the provider dedupe owns it). Proven sends
    # below are recorded under the asset, so serves made through this
    # copy are visible to the check on both paths. Fail-closed on any
    # registry error, the legal gate's discipline.
    _asset_id = None
    _send_key = None
    _prior = None
    try:
        import asset_registry as _ar
        from db import get_connection as _get_conn
        _conn = _get_conn()
        try:
            _paid = False
            try:
                import reservoir_policy as _rp
                _prow = _conn.execute(
                    "SELECT plan, tier FROM subscribers WHERE email = ?",
                    (target_email,)).fetchone()
                if _prow:
                    _paid = _rp.paid_tier_for_plan(_prow[1] or _prow[0])
            except Exception:
                _paid = False
            _asset_ok, _asset_reason, _asset_id = _ar.gate_for_send(
                _conn, subject, html_content, paid_tier=_paid, reservoir_id=article_id)
            if _asset_ok and _asset_id:
                _send_key = _ar.logical_send_key(target_email, subject, html_content)
                _prior = _ar.duplicate_serve_check(
                    _conn, _asset_id, target_email, send_key=_send_key,
                    actor='asset-gate')
        finally:
            _conn.close()
    except Exception as _gate_e:
        logger.warning("[ASSET-GATE] Delivery to %s refused: asset gate error (fail-closed): %s", target_email, _gate_e)
        return False
    if not _asset_ok:
        logger.warning("[ASSET-GATE] Delivery to %s refused: %s", target_email, _asset_reason)
        return False
    if _prior:
        logger.warning("[DUPLICATE-GATE] Delivery to %s refused: asset %s already delivered to this customer (delivery_log_id=%s at %s)", target_email, _asset_id, _prior.get('delivery_log_id'), _prior.get('ts'))
        try:
            execute_sql(
                "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, 'refused_duplicate_customer', ?, CURRENT_TIMESTAMP)",
                (target_email, subject, f"asset={_asset_id} prior_delivery_log_id={_prior.get('delivery_log_id')} prior_ts={_prior.get('ts')}"),
                commit=True,
            )
        except Exception as e:
            logger.debug('Failed to insert duplicate refusal log: %s', e)
        return False

    # ---- Household gate (James's 360 order, 2026-12-10 — mirrors
    # app.py's choke point): the CC-1 check's household extension.
    # Same house = not the same newsletter by default; the only
    # override is the household's explicit request, recorded with its
    # reference (household.set_shared_ok). Fail-closed on error.
    if _asset_ok and _asset_id:
        _hh_hit = None
        try:
            import household as _hh
            from db import get_connection as _get_conn_hh
            _hconn = _get_conn_hh()
            try:
                _hh_hit = _hh.household_duplicate_check(
                    _hconn, _asset_id, target_email, actor='asset-gate')
            finally:
                _hconn.close()
        except Exception as _hh_e:
            logger.warning("[HOUSEHOLD-GATE] Delivery to %s refused: household check error (fail-closed): %s", target_email, _hh_e)
            return False
        if _hh_hit:
            logger.warning("[HOUSEHOLD-GATE] Delivery to %s refused: asset %s already delivered to household member %s (household %s)", target_email, _asset_id, _hh_hit.get('member'), _hh_hit.get('household_key'))
            try:
                execute_sql(
                    "INSERT INTO delivery_logs (target_email, subject, status, provider_response, created_at) VALUES (?, ?, 'refused_duplicate_household', ?, CURRENT_TIMESTAMP)",
                    (target_email, subject, f"asset={_asset_id} household={_hh_hit.get('household_key')} member={_hh_hit.get('member')} prior_delivery_log_id={_hh_hit.get('prior', {}).get('delivery_log_id')}"),
                    commit=True,
                )
            except Exception as e:
                logger.debug('Failed to insert household refusal log: %s', e)
            return False

    # Provider linkage (Assurance A-5, 2026-12-10 — mirrors app.py):
    # the reservoir article behind the asset the gate resolved, stamped
    # on the log row at send time; the Resend message id joins it on
    # success in _update_log below.
    _article_id = None
    if _asset_id:
        try:
            import asset_registry as _ar5
            from db import get_connection as _gc5
            _c5 = _gc5()
            try:
                _asset_row = _ar5.get_asset(_c5, _asset_id)
            finally:
                _c5.close()
            if _asset_row and _asset_row.get('reservoir_id') is not None:
                _article_id = int(_asset_row['reservoir_id'])
        except Exception as _a5_e:
            logger.debug('article_id resolve failed: %s', _a5_e)

    # Create audit row
    log_id = None
    try:
        log_id = execute_sql(
            """INSERT INTO delivery_logs (target_email, subject, status, provider_response, article_id, created_at)
               VALUES (?, ?, 'pending', ?, ?, CURRENT_TIMESTAMP)""",
            (target_email, subject, 'queued', _article_id),
            commit=True,
            fetch_lastrowid=True,
        )
    except Exception as e:
        logger.debug('Failed to insert initial delivery log: %s', e)

    # ---- LegalGuard: inject USPTO / affiliate / copyright footer ----
    if legal_guard is not None:
        try:
            html_content = legal_guard(html_content, metadata={
                "target_email": target_email,
                "subject": subject,
            })
        except Exception as lg_err:
            logger.warning("LegalGuard failed (non-blocking): %s", lg_err)

    # ---- Unsubscribe (Customer-Journey Fix Wave, Finding 1 —
    # mirrors app.py): EVERY send carries the working one-click
    # unsubscribe link in the body, in the customer's own language,
    # plus the List-Unsubscribe headers (attached to both provider
    # payloads below). This parallel copy previously sent with
    # neither. Fail-closed: an injection failure refuses the send
    # rather than mailing a letter the customer cannot leave.
    _unsub_url = ''
    try:
        import customer_surface as _cs_unsub
        try:
            from app import TOKEN_SECRET as _unsub_secret
        except Exception:
            _unsub_secret = (os.environ.get('GRADE_TOKEN_SECRET')
                             or os.environ.get('TOKEN_SECRET')
                             or 'silvius-grade-lab-secret')
        _unsub_lang = 'en'
        try:
            _lang_row = _fetch_one(
                "SELECT language FROM subscribers WHERE email = ?",
                (target_email,))
            if _lang_row:
                _unsub_lang = _cs_unsub.normalize_language(
                    _lang_row.get('language'))
        except Exception:
            pass
        _unsub_base = (os.environ.get('BASE_URL')
                       or 'https://silvius.world').rstrip('/')
        _unsub_url = _cs_unsub.unsubscribe_url(
            target_email, _unsub_secret, base_url=_unsub_base)
        html_content = _cs_unsub.inject_unsubscribe(
            html_content, target_email, _unsub_secret,
            base_url=_unsub_base, language=_unsub_lang)
    except Exception as _unsub_e:
        logger.warning("[UNSUBSCRIBE] Delivery to %s refused: injection failed (fail-closed): %s", target_email, _unsub_e)
        return False
    _unsub_headers = {
        'List-Unsubscribe': f'<{_unsub_url}>',
        'List-Unsubscribe-Post': 'List-Unsubscribe=One-Click',
    } if _unsub_url else {}

    # ---- Per-issue grading block (James's order 2026-12-10 01:52 ET):
    # the parallel send copy injects the identical block as app.py's
    # choke point (one implementation, issue_grading) — per-recipient,
    # after the gates and the legal footer. Best-effort: a grading
    # failure never blocks a send.
    if _asset_id:
        try:
            import issue_grading as _ig
            from db import get_connection as _get_conn_g
            try:
                from app import TOKEN_SECRET as _grade_secret
            except Exception:
                _grade_secret = (os.environ.get('GRADE_TOKEN_SECRET')
                                 or os.environ.get('TOKEN_SECRET')
                                 or 'silvius-grade-lab-secret')
            _gconn = _get_conn_g()
            try:
                _gsub = _gconn.execute(
                    "SELECT id FROM subscribers WHERE email = ?",
                    (target_email,)).fetchone()
                if _gsub:
                    _placement = 'bottom'
                    if get_app_setting_fn:
                        _placement = (get_app_setting_fn(
                            'grade_block_placement') or 'bottom')
                    if _placement == 'ab':
                        _placement = 'top' if _gsub[0] % 2 else 'bottom'
                    _gtoken = _ig.make_grade_token(
                        _grade_secret, subscriber_id=_gsub[0],
                        email=target_email, asset_id=_asset_id)
                    _gbase = (os.environ.get('BASE_URL')
                              or 'https://silvius.world').rstrip('/')
                    html_content = _ig.inject_rating_block(
                        html_content,
                        _ig.render_rating_block(_gbase, _gtoken,
                                                placement=_placement),
                        placement=_placement)
            finally:
                _gconn.close()
        except Exception as _g_e:
            logger.debug('grading block injection failed '
                         '(non-blocking): %s', _g_e)

    # CC-2 stamp line (Desk D) — same choke-point print as app.py.
    if _asset_id:
        try:
            import customer_crm as _crm2
            import customer_truth as _ct2
            from db import get_connection as _get_conn_s
            _sconn = _get_conn_s()
            try:
                _ssub = _sconn.execute(
                    "SELECT id FROM subscribers WHERE email = ?",
                    (target_email,)).fetchone()
                _stamp = _crm2.piece_stamp(
                    _sconn, _asset_id,
                    subscriber_id=_ssub[0] if _ssub else None)
                # CC-3 (Fix Wave 3): stamp line carries the scannable
                # verify URL for this piece's SLV-ISSUE code.
                import verify_code as _vc3
                html_content = _ct2.inject_stamp_line(
                    html_content, _vc3.stamp_line_with_verify(
                        _stamp, os.environ.get('BASE_URL')
                        or 'https://silvius.world'))
            finally:
                _sconn.close()
        except Exception as _st_e:
            logger.debug('stamp line injection failed (non-blocking): %s', _st_e)

    # Tier 1: Resend SDK
    if resend_client:
        try:
            if hasattr(resend_client, 'emails') and hasattr(resend_client.emails, 'send'):
                resp = resend_client.emails.send({
                    'from': f"{display} <{sender}>",
                    'to': target_email,
                    'subject': subject,
                    'html': html_content,
                    'headers': _unsub_headers,
                })
                try:
                    import send_integrity as _si5
                    _pmid = _si5.extract_provider_message_id(resp)
                except Exception:
                    _pmid = None
                _update_log(log_id, 'sent', str(resp), provider_message_id=_pmid)
                _record_asset_delivery(_asset_id, target_email, log_id, _send_key, html_content=html_content, article_id=article_id)
                return True
        except Exception as e:
            logger.warning('Resend SDK send failed, falling back to HTTP: %s', e)

    # Tier 2: HTTP POST to Resend API
    if api_key and api_key.lower() != 'change-me':
        try:
            payload = {
                'from': f"{display} <{sender}>",
                'to': target_email,
                'subject': subject,
                'html': html_content,
                'headers': _unsub_headers,
            }
            # Assurance Pass 2026-12-10 (Leg 1/3): stable idempotency key for
            # this logical send (recipient + subject + exact HTML), so a
            # retry of the same send dedupes at Resend instead of doubling.
            import hashlib as _hashlib
            _idem_key = _hashlib.sha256(
                f"{target_email}|{subject}|{html_content}".encode('utf-8', 'ignore')
            ).hexdigest()
            headers = {'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json', 'Idempotency-Key': _idem_key}
            r = requests.post('https://api.resend.com/emails', json=payload, headers=headers, timeout=15)
            status = 'sent' if r.ok else 'failed'
            _pmid = None
            if r.ok:
                try:
                    import send_integrity as _si5h
                    _pmid = _si5h.extract_provider_message_id(r.text)
                except Exception:
                    _pmid = None
            _update_log(log_id, status, f"{r.status_code}:{(r.text or '')[:400]}", provider_message_id=_pmid)
            if r.ok:
                _record_asset_delivery(_asset_id, target_email, log_id, _send_key, html_content=html_content, article_id=article_id)
            return r.ok
        except Exception as e:
            logger.error('HTTP send to Resend failed: %s', e)
            _update_log(log_id, 'failed', str(e)[:400])
            return False

    # Tier 3: Simulation (opt-in only)
    if os.environ.get('ALLOW_SIMULATE_DELIVERY', '0') == '1':
        sim_resp = f"SIMULATED - {datetime.datetime.utcnow().isoformat()}"
        _update_log(log_id, 'simulated', sim_resp[:400])
        logger.info('[SIMULATION] Would have sent email to %s', target_email)
        _record_asset_delivery(_asset_id, target_email, log_id, _send_key, html_content=html_content, article_id=article_id)
        return True

    # Blocked
    _update_log(log_id, 'failed', 'No RESEND_API_KEY configured')
    logger.warning('[BLOCKED] Delivery to %s blocked: No RESEND_API_KEY and simulation not enabled.', target_email)
    return False


def _record_asset_delivery(asset_id, target_email, log_id, send_key=None, html_content=None, article_id=None) -> None:
    """Record a completed delivery under its asset ID (best-effort) —
    the write half of the CC-1 per-customer duplicate check, shared
    with app.py's send path via asset_registry.record_delivery."""
    if not asset_id:
        return
    try:
        import asset_registry as _ar
        from db import get_connection as _get_conn
        conn = _get_conn()
        try:
            # Simulation-dedupe parity (Fix Wave 2): a send already
            # recorded under this logical send key is not recorded
            # again — production's gate treats the same-key retry as
            # already-proven, and the record now obeys the same rule
            # on every path, simulated or real.
            if not _ar.already_recorded_for_send_key(
                    conn, asset_id, target_email, send_key):
                _ar.record_delivery(conn, asset_id, subscriber=target_email,
                                    delivery_log_id=log_id, actor='delivery',
                                    send_key=send_key)
            if html_content:
                try:
                    import customer_truth as _ct
                    _ct.archive_delivery(
                        conn, target_email, html_content,
                        article_id=article_id, asset_id=asset_id,
                        delivery_log_id=log_id)
                except Exception as _va_e:
                    logger.debug('vault archive failed: %s', _va_e)
        finally:
            conn.close()
    except Exception as e:
        logger.debug('asset delivery record failed: %s', e)


def _update_log(log_id: Optional[int], status: str, response: str,
                provider_message_id: Optional[str] = None) -> None:
    """Update a delivery log entry (A-5: with the provider message id
    when the send produced one)."""
    if not log_id:
        return
    try:
        execute_sql(
            "UPDATE delivery_logs SET status = ?, provider_response = ?, provider_message_id = ? WHERE id = ?",
            (status, response[:400], provider_message_id, log_id),
            commit=True,
        )
    except Exception:
        try:
            execute_sql(
                "UPDATE delivery_logs SET status = ?, provider_response = ? WHERE id = ?",
                (status, response[:400], log_id),
                commit=True,
            )
        except Exception:
            pass
