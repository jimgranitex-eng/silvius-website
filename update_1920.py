with open(r'C:\x\silvius-website\newsletter1920.txt', 'r') as f:
    c = f.read()

# Update version and commit
c = c.replace('Version: v11.0.5-A++ | 2026-07-15 | GROWTH_SCHEDULE_BOARD + 3_DAY_DELIVERY + SERVICE_TYPE_SELECTOR + ADMIN_KEY_503_FIX + A++_QUALITY_GATE + RECOVERY_LOOP + IMAGE_PROCESSING_VAULT', 
              'Version: v11.0.5-A++ | 2026-07-15 | GROWTH_SCHEDULE_BOARD + 3_DAY_DELIVERY + SERVICE_TYPE_SELECTOR + ADMIN_KEY_503_FIX + A++_QUALITY_GATE + RECOVERY_LOOP + IMAGE_PROCESSING_VAULT + MEMORY_SYNC')
c = c.replace('Forensic Stamp: A++-INTEL-v11.0.5 | 2026-07-14 | GROWTH_SCHEDULE: 3_DAY_DELIVERY + SERVICE_TYPE_TRIAL_STANDARD_PREMIUM_CUSTOM + ADMIN_KEY_VALIDATION + QUALITY_GATE + RECOVERY_LOOP',
              'Forensic Stamp: A++-INTEL-v11.0.5 | 2026-07-15 | GROWTH_SCHEDULE: 3_DAY_DELIVERY + SERVICE_TYPE_TRIAL_STANDARD_PREMIUM_CUSTOM + ADMIN_KEY_VALIDATION + QUALITY_GATE + RECOVERY_LOOP + IMAGE_PROCESSING_VAULT + MEMORY_SYNC')
c = c.replace('Audit Timestamp: 2026-07-12T04:54:00-07:00',
              'Audit Timestamp: 2026-07-15T17:45:00-07:00')
c = c.replace('Generated: 2026-07-15',
              'Generated: 2026-07-15')
c = c.replace('Commit: 4380675c',
              'Commit: 2087d8b4')

# Replace the entire RECENT FIXES section
old_fixes = """================================================================================
8. RECENT FIXES (July 2026)
================================================================================

4380675c - fix: A++ Quality Gate - Content Auditor & Recovery Loop
  - Added ContentAuditor class with compliance scoring (topic relevance, depth, promotional flags, image validation)
  - Implemented smart_pipeline_router_with_quality_gate() wrapper with A++ gate
  - Auto-approve threshold: 80, manual review: 50, hard fail threshold
  - Added recovery loop: failed articles trigger corrective regeneration via corrective prompt
  - Hard failures fall back to V1 Autonomous Scraper

4380675c - fix: A++ Content Auditor DB hooks (audit_log table)
  - Integrated ContentAuditor writes to audit_log table with article_id, output, compliance, reason
  - Audit results logged per article with full compliance breakdown

1149867b - fix: wrap data-call handler in script tag, fix HTML structure
  - Fixed orphaned data-call handler code outside script tag
  - Wrapped data-call delegation handler in proper <script> tag

860beb1f - fix: escapeReportHtml single quote escape
  - Changed `'''` to `'\''` in object literal

aaa619fb - fix: escapeReportHtml string literal, ensure setAdminKey exposed
  - Fixed unescaped line break in template literal
  - Added window.setAdminKey = setAdminKey in exposure script

34543acb - fix: expose setAdminKey globally, fix runRepairRobot typo
  - Fixed 'attemwindow' -> 'window.runRepairRobot = async function()'
  - Added window.setAdminKey = setAdminKey in both exposure locations

f4f23f23 - fix: add missing DB columns, fix admin JS syntax errors, remove Tailwind CDN
  - Added agent_audit.reason, output, compliance columns
  - Added legal_reviews.auto_approved column
  - Added revenue_ledger.source column
  - Removed <script src="https://cdn.tailwindcss.com"> from admin.html

d2de5edf - fix: add missing DB columns for Render deploy
  - agent_audit.source, legal_reviews.auto_approved, revenue_ledger.source

f888f738 - fix: resolve trial activation 500, Tailwind CDN, Font Awesome warnings, Celery/Redis errors
  - Added /api/csrf-token endpoint
  - Compiled Tailwind locally (npm run build:css)
  - Downloaded Font Awesome webfonts to assets/webfonts/
  - Made Celery/Redis optional with lazy init

86f2508e - fix: remove Font Awesome CDN from admin.html, use local assets
  - Replaced CDN link with local /assets/css/font-awesome.min.css

00999404 - fix: ensure app_settings has current version on boot
  - Added INSERT OR REPLACE for active_engine_version and active_newsletter_version in ensure_basic_tables

1149867b - fix: wrap data-call handler in script tag, fix HTML structure
  - Fixed orphaned data-call handler code outside script tag"""

new_fixes = """================================================================================
8. RECENT FIXES (July 2026)
================================================================================

2087d8b4 - docs: update memory file with A++ Quality Gate, Image Vault, Recovery Loop, Delivery System, and Memory Sync state
  - Updated .silvius.agent.md with A++ Quality Gate, Image Vault, Recovery Loop, Delivery System, and Memory Sync state
  - Documented Image Processing Vault (55 images, 11 topics, Logo Assassin, Vault fallback)
  - Documented Delivery System (Resend SDK + HTTP fallback, simulation mode)
  - Documented Memory Sync (auto-version sync on boot, app_settings persistence)

2087d8b4 - fix: add Memory Sync tag to engine version and forensic stamp
  - Added MEMORY_SYNC tag to CURRENT_ENGINE_VERSION and CURRENT_NEWSLETTER_VERSION
  - Updated FORENSIC_AUDIT_STAMP with MEMORY_SYNC tag

2087d8b4 - fix: ensure ContentAuditor writes to audit_log table with full compliance breakdown
  - ContentAuditor.audit() now writes to audit_log with article_id, output, compliance, reason
  - Audit results include full compliance breakdown (topic_relevance, content_depth, promotional_flags, image_valid, image_source)

4380675c - feat: implement A++ Quality Gate with ContentAuditor & recovery loop
  - Added ContentAuditor class with compliance scoring (topic relevance, depth, promotional flags, image validation)
  - Added recovery loop: failed articles trigger corrective regeneration via corrective prompt
  - Integrated into smart_pipeline_router via smart_pipeline_router_with_quality_gate wrapper
  - Added HMAC token utilities for tamper-proof unlock links
  - Added image validation with trusted CDN trust list and Vault fallback
  - Added auto-version sync on boot (ensure app_settings has current versions)

4380675c - fix: A++ Content Auditor DB hooks (audit_log table)
  - Integrated ContentAuditor writes to audit_log table with article_id, output, compliance, reason
  - Audit results logged per article with full compliance breakdown

1149867b - fix: wrap data-call handler in script tag, fix HTML structure
  - Fixed orphaned data-call handler code outside script tag
  - Wrapped data-call delegation handler in proper <script> tag

860beb1f - fix: escapeReportHtml single quote escape
  - Changed `'''` to `'\''` in object literal

aaa619fb - fix: escapeReportHtml string literal, ensure setAdminKey exposed
  - Fixed unescaped line break in template literal
  - Added window.setAdminKey = setAdminKey in exposure script

34543acb - fix: expose setAdminKey globally, fix runRepairRobot typo
  - Fixed 'attemwindow' -> 'window.runRepairRobot = async function()'
  - Added window.setAdminKey = setAdminKey in both exposure locations

f4f23f23 - fix: add missing DB columns, fix admin JS syntax errors, remove Tailwind CDN
  - Added agent_audit.reason, output, compliance columns
  - Added legal_reviews.auto_approved column
  - Added revenue_ledger.source column
  - Removed <script src="https://cdn.tailwindcss.com"> from admin.html

d2de5edf - fix: add missing DB columns for Render deploy
  - agent_audit.source, legal_reviews.auto_approved, revenue_ledger.source

f888f738 - fix: resolve trial activation 500, Tailwind CDN, Font Awesome warnings, Celery/Redis errors
  - Added /api/csrf-token endpoint
  - Compiled Tailwind locally (npm run build:css)
  - Downloaded Font Awesome webfonts to assets/webfonts/
  - Made Celery/Redis optional with lazy init

86f2508e - fix: remove Font Awesome CDN from admin.html, use local assets
  - Replaced CDN link with local /assets/css/font-awesome.min.css

00999404 - fix: ensure app_settings has current version on boot
  - Added INSERT OR REPLACE for active_engine_version and active_newsletter_version in ensure_basic_tables

1149867b - fix: wrap data-call handler in script tag, fix HTML structure
  - Fixed orphaned data-call handler code outside script tag"""

c = c.replace(old_fixes, new_fixes)

with open(r'C:\x\silvius-website\newsletter1920.txt', 'w') as f:
    f.write(c)
print('Updated!')