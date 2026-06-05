import os

fp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py")
with open(fp, "r", encoding="utf-8") as f:
    content = f.read()

# === FIX 1: Replace the old AI prompt body ===
old_prompt_start = '                    "\U0001f6a8 STRICT NEGATIVE CONSTRAINTS'
old_prompt_end = '                    f"Raw source material to synthesize:\\n{master_dossier_text}"\n                )'

new_prompt = '"""
                    "STRICT RULES:\\n"
                    "- Write 1200-2000 words of flowing prose. Do NOT stop early.\\n"
                    "- NO section headers. No <h2>, no <h3>, no <div> boxes, no 'Key Takeaway' or 'Executive Dossier' sections.\\n"
                    "- NO bullet points, NO lists, NO <ul>/<ol>/<li> tags.\\n"
                    "- NO standalone quotes. Weave all quotes INTO the narrative flow as part of a sentence.\\n"
                    "- NO source names or domain names in the body text. Do not write 'According to REUTERS' or 'As reported by CNBC'.\\n"
                    "- Use ONLY <p> tags for paragraphs. Every paragraph should be 80-150 words.\\n"
                    "- The article should read like a feature story in a printed magazine — one long piece of journalism with flowing text.\\n"
                    "- Do NOT include a title. Do NOT include an image tag. Those are handled separately.\\n"
                    "- Return ONLY valid HTML with <p> tags. No markdown, no code ticks.\\n\\n"
                    f"Raw source material to synthesize:\\n{master_dossier_text}"\n                )"""

def do_replace():
    idx_start = content.find(old_prompt_start)
    if idx_start == -1:
        print("ERROR: Could not find old prompt start")
        return False
    
    idx_end = content.find(old_prompt_end, idx_start)
    if idx_end == -1:
        print("ERROR: Could not find old prompt end")
        return False
    
    idx_end = content.index(")", idx_end) + 1
    
    old_block = content[idx_start:idx_end]
    print("Found old prompt block (" + str(len(old_block)) + " chars)")
    print("First 80 chars: " + old_block[:80])
    print("Last 80 chars: " + old_block[-80:])
    return True

do_replace()
