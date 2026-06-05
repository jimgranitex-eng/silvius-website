import os

fp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
with open(fp, "r", encoding="utf-8") as f:
    lines = f.readlines()

changes = 0

# FIX 1: Replace AI prompt body (old constraints + structure -> new magazine rules)
emoji_line = None
raw_source_line = None
for i, line in enumerate(lines):
    if "STRICT NEGATIVE CONSTRAINTS" in line:
        emoji_line = i
    if emoji_line and "Raw source material to synthesize" in line and "master_dossier_text" in line:
        raw_source_line = i
        break

if emoji_line and raw_source_line:
    indent = "                    "
    new_lines = [
        indent + '"STRICT RULES:\\n"\n',
        indent + '"- Write 1200-2000 words of flowing prose. Do NOT stop early.\\n"\n',
        indent + ""- NO section headers. No <h2>, no <h3>, no <div> boxes, no 'Key Takeaway' or 'Executive Dossier' sections.\\n"\n",
        indent + '"- NO bullet points, NO lists, NO <ul>/<ol>/<li> tags.\\n"\n',
        indent + '"- NO standalone quotes. Weave all quotes INTO the narrative flow as part of a sentence.\\n"\n',
        indent + ""- NO source names or domain names in the body text. Do not write 'According to REUTERS' or 'As reported by CNBC'.\\n"\n",
        indent + '"- Use ONLY <p> tags for paragraphs. Every paragraph should be 80-150 words.\\n"\n',
        indent + '"- The article should read like a feature story in a printed magazine - one long piece of journalism with flowing text.\\n"\n',
        indent + '"- Do NOT include a title. Do NOT include an image tag. Those are handled separately.\\n"\n',
        indent + '"- Return ONLY valid HTML with <p> tags. No markdown, no code ticks.\\n\\n"\n',
        indent + 'f"Raw source material to synthesize:\\n{master_dossier_text}"\n',
    ]
    lines[emoji_line:raw_source_line+1] = new_lines
    changes += 1
    print("FIX 1: Replaced AI prompt body (" + str(raw_source_line - emoji_line + 1) + " old -> " + str(len(new_lines)) + " new)")
else:
    print("FIX 1: SKIP (emoji=" + str(emoji_line) + " raw=" + str(raw_source_line) + ")")

# FIX 2: Increase max_output_tokens in run_ai_task call
for i, line in enumerate(lines):
    if "ai_out = run_ai_task(master_dossier_text, ai_instruction, top_image=master_hero_image)" in line:
        lines[i] = "                ai_out = run_ai_task(master_dossier_text, ai_instruction, top_image=master_hero_image, max_output_tokens=4000)\n"
        changes += 1
        print("FIX 2: Increased max_output_tokens to 4000")
        break
else:
    print("FIX 2: SKIP")

# FIX 3: Tighten bleach allowlist
for i, line in enumerate(lines):
    if "allowed_tags = ['p', 'h2', 'h3', 'strong', 'em', 'u', 'br', 'img', 'div', 'blockquote', 'span']" in line:
        lines[i] = "                allowed_tags = ['p', 'strong', 'em', 'u', 'br', 'img']\n"
        changes += 1
        print("FIX 3: Tightened bleach allowlist")
        break
else:
    print("FIX 3: SKIP")

# FIX 4: Add filter before generate_premium_newsletter_v7_2 call
for i, line in enumerate(lines):
    if "clean_html = generate_premium_newsletter_v7_2(newsletter_sections, topic=topic)" in line:
        lines[i] = "                    # v7.3.3 force clean narrative only\n"
        lines.insert(i+1, "                    newsletter_sections = [s for s in newsletter_sections if s.get('raw_text')]\n")
        lines.insert(i+2, "                    clean_html = generate_premium_newsletter_v7_2(newsletter_sections, topic=topic)\n")
        changes += 1
        print("FIX 4: Added filter before generate_premium_newsletter_v7_2")
        break
else:
    print("FIX 4: SKIP")

# FIX 5: Paragraph styling tighter
for i, line in enumerate(lines):
    if "margin-bottom:22px; line-height:1.78; font-size:16.5px" in line:
        lines[i] = line.replace("margin-bottom:22px; line-height:1.78; font-size:16.5px", "margin-bottom:18px; line-height:1.72; font-size:16.2px; text-indent:0")
        changes += 1
        print("FIX 5: Tightened paragraph spacing")
        break
else:
    print("FIX 5: SKIP")

# FIX 6: Version constants
for i, line in enumerate(lines):
    if 'CURRENT_ENGINE_VERSION = "v7.3.2' in line:
        lines[i] = 'CURRENT_ENGINE_VERSION = "v7.3.3 | 2026-06-05 | stable"\n'
        changes += 1
        print("FIX 6a: ENGINE -> v7.3.3")
    elif 'CURRENT_NEWSLETTER_VERSION = "v7.3.2' in line:
        lines[i] = 'CURRENT_NEWSLETTER_VERSION = "v7.3.3 | 2026-06-05 | stable"\n'
        changes += 1
        print("FIX 6b: NEWSLETTER -> v7.3.3")

# FIX 7: Update non-AI path logger
for i, line in enumerate(lines):
    if "AI OFF" in line and "v7.3.1" in line:
        lines[i] = line.replace("v7.3.1", "v7.3.3")
        changes += 1
        print("FIX 7: Non-AI logger -> v7.3.3")
        break

if changes > 0:
    with open(fp, "w", encoding="utf-8") as f:
        f.writelines(lines)
    print("\nApplied " + str(changes) + " fixes!")
else:
    print("\nNo changes needed!")
