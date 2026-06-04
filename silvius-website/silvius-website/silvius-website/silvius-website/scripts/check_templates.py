import os
import sys

TEMPLATE_DIR = 'templates'

def run_check():
    if not os.path.exists(TEMPLATE_DIR):
        print(f"Directory {TEMPLATE_DIR} not found.")
        sys.exit(1)
    
    errors = 0
    for filename in os.listdir(TEMPLATE_DIR):
        if filename.endswith('.html'):
            filepath = os.path.join(TEMPLATE_DIR, filename)
            with open(filepath, 'r', encoding='utf-8') as f:
                content = f.read().strip()
                
                # Only check full-page templates (ignore partials/includes)
                if '<!doctype html>' in content.lower() or '<html' in content.lower():
                    if not content.endswith('</html>'):
                        print(f"[FATAL] Full-page template truncated or missing </html>: {filename}")
                        errors += 1
                    else:
                        print(f"[PASS] Template intact: {filename}")
                else:
                    print(f"[SKIP] Partial template ignored: {filename}")
    
    if errors > 0:
        print(f"DEPLOYMENT BLOCKED: {errors} template(s) corrupted.")
        sys.exit(1)
        
    print("ALL TEMPLATES PASSED INTEGRITY CHECK. CLEAR TO DEPLOY.")
    sys.exit(0)

if __name__ == "__main__":
    run_check()
