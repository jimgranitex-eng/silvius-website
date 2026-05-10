#!/usr/bin/env python3
"""
Phase 2.1 weld script: Apply timezone capture and user_vault table to app.py
"""
import sys

with open('app.py', 'r', encoding='utf-8') as f:
    lines = f.readlines()

# Convert to list without newlines for easier manipulation
lines = [line.rstrip('\r\n') for line in lines]

# STEP 1: Find "for name, ddl in master_tables.items():" and add schema code after the for loop
print("[STEP 1] Adding Phase 2.1 schema to verify_global_schema...")
for i, line in enumerate(lines):
    if 'for name, ddl in master_tables.items():' in line:
        # Find the end of the for loop
        j = i + 1
        while j < len(lines):
            if lines[j].strip() and not lines[j].startswith('        '):
                # Found end of for block - insert before this line
                phase_2_1_schema = [
                    '',
                    '    # PHASE 2.1: Timezone Columns & Private Vault Table',
                    '    try:',
                    "        execute_sql(\"ALTER TABLE subscribers ADD COLUMN timezone TEXT DEFAULT 'America/New_York'\", commit=True)",
                    '    except Exception: pass',
                    '    ',
                    '    try:',
                    "        execute_sql(\"ALTER TABLE subscribers ADD COLUMN preferred_delivery_time TEXT DEFAULT '08:00'\", commit=True)",
                    '    except Exception: pass',
                    '',
                    '    execute_sql(\'\'\'',
                    '        CREATE TABLE IF NOT EXISTS user_vault (',
                    '            id INTEGER PRIMARY KEY AUTOINCREMENT,',
                    '            subscriber_email TEXT,',
                    '            reservoir_id INTEGER,',
                    '            plan_tier TEXT,',
                    '            vault_html TEXT,',
                    '            delivered_at TEXT DEFAULT CURRENT_TIMESTAMP',
                    '        )',
                    "    ''', commit=True)",
                ]
                lines = lines[:j] + phase_2_1_schema + lines[j:]
                print(f"  ✅ Inserted {len(phase_2_1_schema)} lines at position {j}")
                break
            j += 1
        break

# STEP 2: Find start_trial and add timezone extraction + update
print("[STEP 2] Adding timezone intake to start_trial...")
for i, line in enumerate(lines):
    if "now = datetime.datetime.utcnow().isoformat() + 'Z'" in line:
        if 1100 < i < 1400:  # Ensure we're in start_trial
            # Insert timezone extraction after this line
            phase_2_1_intake = [
                '    ',
                '    # PHASE 2.1: Safely extract and format scheduling preferences',
                "    timezone = str(data.get('timezone') or 'America/New_York').strip()",
                "    pref_time = str(data.get('preferred_delivery_time') or '08:00').strip()",
            ]
            lines = lines[:i+1] + phase_2_1_intake + lines[i+1:]
            print(f"  ✅ Inserted timezone extraction at position {i+1}")
            
            # Now find the execute_sql INSERT and add timezone UPDATE after
            for j in range(i+4, min(i+30, len(lines))):
                if 'execute_sql(\'INSERT INTO subscribers' in lines[j] or 'execute_sql("INSERT INTO subscribers' in lines[j]:
                    # Find the line with closing paren and commit=True
                    for k in range(j, min(j+5, len(lines))):
                        if 'commit=True)' in lines[k]:
                            # Insert timezone UPDATE after this
                            phase_2_1_update = [
                                '            ',
                                '            # PHASE 2.1: Attach scheduling preferences to the subscriber',
                                '            try:',
                                '                execute_sql("UPDATE subscribers SET timezone = ?, preferred_delivery_time = ? WHERE email = ?", ',
                                '                            (timezone, pref_time, email), commit=True)',
                                '            except Exception as e:',
                                "                logger.debug('Timezone update failed for %s: %s', email, e)",
                                '                ',
                            ]
                            lines = lines[:k+1] + phase_2_1_update + lines[k+1:]
                            print(f"  ✅ Inserted timezone UPDATE at position {k+1}")
                            break
                    break
            break

# STEP 3: Find _enqueue_trial_activation and add vault deposit
print("[STEP 3] Adding vault deposit to _enqueue_trial_activation...")
for i, line in enumerate(lines):
    if 'subject = f"Silvius Intel: {tp.capitalize()}"' in line:
        if 1000 < i < 1400:  # Ensure we're in _enqueue_trial_activation
            # Insert vault code after this line
            phase_2_1_vault = [
                '        ',
                "        # PHASE 2.1: Deposit exact tier copy into User's Private Vault",
                '        try:',
                '            # Fetch plan dynamically to ensure we log the correct tier in the vault',
                '            sub_record = fetch_one("SELECT plan FROM subscribers WHERE email = ?", (em,))',
                "            current_plan = str(sub_record.get('plan', 'starter')).lower() if sub_record else 'starter'",
                '',
                '            execute_sql("""',
                '                INSERT INTO user_vault (subscriber_email, reservoir_id, plan_tier, vault_html, delivered_at)',
                '                VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)',
                '            """, (em, article_id, current_plan, content_html), commit=True)',
                '        except Exception as e:',
                "            logger.debug('Vault deposit failed for %s: %s', em, e)",
                '        ',
            ]
            lines = lines[:i+1] + phase_2_1_vault + lines[i+1:]
            print(f"  ✅ Inserted vault deposit at position {i+1}")
            break

# Write back
with open('app.py', 'w', encoding='utf-8') as f:
    f.write('\n'.join(lines))

print('\n✅ Phase 2.1 weld completed successfully!')
sys.exit(0)
