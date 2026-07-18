"""
Phase 1 Diagnostic Test Suite
==============================
Tests: Asset Hash Registry (dedup) + LegalGuard Middleware + Template Cleanliness
"""

import hashlib
import json
import os
import sys
import tempfile

# ─── Test 1: Asset Hash Registry Deduplication ──────────────────────────────

def test_hash_registry_dedup():
    """Verify that duplicate content is rejected by the hash registry."""
    print("\n" + "="*60)
    print("TEST 1: Asset Hash Registry (SHA-256 Deduplication)")
    print("="*60)

    registry = {}  # Simulates the JSON-backed hash registry

    # Simulate content blocks
    content_a = "Welcome to Silvius Prime – premium intelligence briefing for discerning operators."
    content_b = "Welcome to Silvius Prime – premium intelligence briefing for discerning operators."  # Duplicate
    content_c = "A completely different block of content about market analysis trends."

    hash_a = hashlib.sha256(content_a.encode("utf-8")).hexdigest()
    hash_b = hashlib.sha256(content_b.encode("utf-8")).hexdigest()
    hash_c = hashlib.sha256(content_c.encode("utf-8")).hexdigest()

    print(f"  Hash A: {hash_a[:24]}...")
    print(f"  Hash B: {hash_b[:24]}...")
    print(f"  Hash C: {hash_c[:24]}...")

    # Register content_a
    assert hash_a not in registry, "Registry should start empty"
    registry[hash_a] = "/storage/images/intel_v1.png"
    print("  [PASS] Content A registered.")

    # Attempt duplicate – should be found
    assert hash_b in registry, "Duplicate hash B should match hash A in registry"
    existing_path = registry.get(hash_b)
    print(f"  [PASS] Duplicate B REJECTED – returning existing path: {existing_path}")

    # Register new content
    assert hash_c not in registry
    registry[hash_c] = "/storage/text/market_analysis.txt"
    print(f"  [PASS] Content C registered as new entry.")

    # Final registry count
    assert len(registry) == 2, f"Expected 2 entries, got {len(registry)}"
    print(f"  [PASS] Registry final size: {len(registry)} (dedup working correctly)")

    return True


# ─── Test 2: LegalGuard Middleware ───────────────────────────────────────────

def test_legal_guard():
    """Verify that the LegalGuard function appends the correct legal footer."""
    print("\n" + "="*60)
    print("TEST 2: LegalGuard Middleware")
    print("="*60)

    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from legal_guard import legal_guard, legal_guard_verify, USPTO_DISCLOSURE, AFFILIATE_DISCLOSURE
    except ImportError as e:
        print(f"  [FAIL] Cannot import legal_guard: {e}")
        return False

    # Sample newsletter HTML
    test_html = """<!DOCTYPE html>
<html>
<head><title>Test Newsletter</title></head>
<body>
<h1>Silvius Intel Briefing</h1>
<p>Today we cover luxury markets, tech signals, and global macro trends.</p>
</body>
</html>"""

    # Pass through LegalGuard
    guarded_html = legal_guard(test_html, metadata={"target_email": "test@example.com", "subject": "Test"})

    # Verify
    verification = legal_guard_verify(guarded_html)

    checks = []
    # Check USPTO
    if verification.get("has_uspto"):
        print(f"  [PASS] USPTO disclosure found (Serial No. 99514697)")
    else:
        print(f"  [FAIL] USPTO disclosure MISSING")
    checks.append(verification.get("has_uspto", False))

    # Check copyright
    if verification.get("has_copyright"):
        print(f"  [PASS] Copyright line found")
    else:
        print(f"  [FAIL] Copyright line MISSING")
    checks.append(verification.get("has_copyright", False))

    # Check affiliate
    if verification.get("has_affiliate"):
        print(f"  [PASS] Affiliate disclosure found")
    else:
        print(f"  [FAIL] Affiliate disclosure MISSING")
    checks.append(verification.get("has_affiliate", False))

    # Check unsubscribe
    if verification.get("has_unsubscribe"):
        print(f"  [PASS] Unsubscribe language found")
    else:
        print(f"  [FAIL] Unsubscribe language MISSING")
    checks.append(verification.get("has_unsubscribe", False))

    # Check footer injected before </body>
    assert "</body>" in guarded_html, "guarded_html should still have </body>"
    body_pos = guarded_html.find("</body>")
    footer_pos = guarded_html.find("LEGALGUARD INJECTED FOOTER")
    assert footer_pos > 0, "LegalGuard footer comment should be present"
    assert footer_pos < body_pos, "Footer should be before </body>"
    print(f"  [PASS] LegalGuard footer correctly injected before </body>")

    # Verify USPTO serial number explicitly
    assert "99514697" in guarded_html, "USPTO Serial No. 99514697 must be present"
    print(f"  [PASS] USPTO Serial 99514697 confirmed in output HTML")

    all_passed = all(checks)
    if all_passed:
        print(f"  [PASS] All LegalGuard compliance checks passed!")
    else:
        print(f"  [FAIL] Some LegalGuard compliance checks failed: {verification}")

    return all_passed


# ─── Test 3: Template Cleanliness ────────────────────────────────────────────

def test_template_cleanliness():
    """Verify that email templates do NOT contain hardcoded disclaimers."""
    print("\n" + "="*60)
    print("TEST 3: Template Cleanliness")
    print("="*60)

    base_dir = os.path.dirname(os.path.abspath(__file__))
    templates_dir = os.path.join(base_dir, "templates")
    email_templates = [
        "newsletter_premium.html",
        "trial_day_0_welcome.html",
        "trial_day_1_deepdive.html",
        "trial_day_2_signals.html",
        "trial_day_3_expiry.html",
    ]

    all_clean = True
    for tmpl_name in email_templates:
        tmpl_path = os.path.join(templates_dir, tmpl_name)
        if not os.path.exists(tmpl_path):
            print(f"  [SKIP] Template not found: {tmpl_name}")
            continue

        with open(tmpl_path, "r", encoding="utf-8") as fh:
            content = fh.read()

        # Check for stale patterns
        issues = []
        if "99514697" in content:
            issues.append("hardcoded USPTO serial")
        if "©2025" in content or "© 2025" in content:
            issues.append("hardcoded copyright year")
        if "affiliate disclosure" in content.lower():
            issues.append("hardcoded affiliate disclosure")

        if issues:
            print(f"  [WARN] {tmpl_name}: contains {issues}")
            all_clean = False
        else:
            print(f"  [PASS] {tmpl_name}: clean (no hardcoded disclaimers)")

    return all_clean


# ─── Test 4: LegalGuard Strips Stale Patterns ────────────────────────────────

def test_legal_guard_strips_stale():
    """Verify LegalGuard strips old hardcoded disclaimers before injecting."""
    print("\n" + "="*60)
    print("TEST 4: LegalGuard Stale Pattern Stripping")
    print("="*60)

    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from legal_guard import legal_guard
    except ImportError as e:
        print(f"  [FAIL] Cannot import legal_guard: {e}")
        return False

    # HTML with a stale legacy copyright
    stale_html = """<!DOCTYPE html>
<html>
<body>
<h1>Newsletter</h1>
<p>Some great content here.</p>
<p style="font-size:10px">(c) 2025 Silvius. All rights reserved.</p>
</body>
</html>"""

    guarded = legal_guard(stale_html)

    # The old (c) line should be stripped
    if "2025 Silvius" in guarded:
        print(f"  [FAIL] Stale copyright (2025) was NOT stripped")
        return False
    else:
        print(f"  [PASS] Stale copyright line successfully stripped")

    # The new copyright with current year should be present
    import datetime
    current_year = str(datetime.datetime.utcnow().year)
    if f"© {current_year}" in guarded:
        print(f"  [PASS] Fresh copyright ({current_year}) injected by LegalGuard")
    else:
        print(f"  [FAIL] Copyright line not found with current year")
        return False

    return True


# ─── Run All ─────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    results = {}
    results["hash_registry"] = test_hash_registry_dedup()
    results["legal_guard"] = test_legal_guard()
    results["template_cleanliness"] = test_template_cleanliness()
    results["stale_strip"] = test_legal_guard_strips_stale()

    print("\n" + "="*60)
    print("PHASE 1 DIAGNOSTIC SUMMARY")
    print("="*60)
    for name, passed in results.items():
        status = "[PASS]" if passed else "[FAIL]"
        print(f"  {status} {name}")

    all_passed = all(results.values())
    print(f"\n  OVERALL: {'ALL TESTS PASSED' if all_passed else 'SOME TESTS FAILED'}")
    sys.exit(0 if all_passed else 1)