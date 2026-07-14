import re

with open('templates/admin.html', 'r', encoding='utf-8') as f:
    content = f.read()

print("=== AUDIT REPORT ===")

# 1. Bracket balance
open_parens = content.count('(')
close_parens = content.count(')')
open_braces = content.count('{')
close_braces = content.count('}')
open_brackets = content.count('[')
close_brackets = content.count(']')

print(f'\n1. BRACKET BALANCE:')
print(f'   Parens: {open_parens} open, {close_parens} close (diff: {open_parens - close_parens})')
print(f'   Braces: {open_braces} open, {close_braces} close (diff: {open_braces - close_braces})')
print(f'   Brackets: {open_brackets} open, {close_brackets} close (diff: {open_brackets - close_brackets})')

# 2. Duplicate IDs
ids = re.findall(r'id="([^"]+)"', content)
dupes = [x for x in set(ids) if ids.count(x) > 1]
print(f'\n2. DUPLICATE IDs ({len(dupes)}):')
for d in dupes:
    print(f'   - {d} (count: {ids.count(d)})')

# 3. Duplicate function definitions
funcs = re.findall(r'function\s+(\w+)\s*\(', content)
dupes = [x for x in set(funcs) if funcs.count(x) > 1]
print(f'\n3. DUPLICATE FUNCTIONS ({len(dupes)}):')
for d in dupes:
    print(f'   - {d} (count: {funcs.count(d)})')

# 4. Core utility definitions
patterns = {
    'api': [r'async function api\(', r'function api\(', r'window\.api\s*='],
    'hasAdminKey': [r'function hasAdminKey\(', r'window\.hasAdminKey\s*='],
    'getAdminKey': [r'function getAdminKey\(', r'window\.getAdminKey\s*='],
    'adminHeaders': [r'function adminHeaders\(', r'window\.adminHeaders\s*='],
    'setDiag': [r'function setDiag\(', r'window\.setDiag\s*='],
    'setStableLiveRevenue': [r'function setStableLiveRevenue\(', r'window\.setStableLiveRevenue\s*='],
    'showAdminKeyInput': [r'function showAdminKeyInput\(', r'window\.showAdminKeyInput\s*='],
    'saveAdminKeyFromInput': [r'function saveAdminKeyFromInput\(', r'window\.saveAdminKeyFromInput\s*='],
    'clearAdminKeyFromInput': [r'function clearAdminKeyFromInput\(', r'window\.clearAdminKeyFromInput\s*='],
}

print('\n4. CORE UTILITY DEFINITIONS:')
for name, patterns in patterns.items():
    total = sum(len(re.findall(p, content)) for p in patterns)
    if total == 0:
        print(f'   {name}: MISSING!')
    elif total > 1:
        print(f'   {name}: {total} definitions (DUPLICATE!)')
    else:
        print(f'   {name}: OK (1)')

# 5. Check for syntax errors
print('\n5. SYNTAX ERRORS:')
# Check for stray characters
if '<function(){})();' in content or '<function(){}' in content:
    print('   ERROR: Stray <function(){} artifact found')

# Check for unreachable code
if 'unreachable code after return' in content:
    print('   WARNING: Unreachable code after return detected')

# 6. Duplicate IDs
ids = re.findall(r'id="([^"]+)"', content)
dupes = [x for x in set(ids) if ids.count(x) > 1]
print(f'\n6. DUPLICATE IDs ({len(dupes)}):')
for d in dupes:
    print(f'   - {d} (count: {ids.count(d)})')

# 7. Script blocks
scripts = re.findall(r'<script[^>]*>.*?</script>', content, re.DOTALL)
print(f'\n7. SCRIPT BLOCKS: {len(scripts)}')

# 8. Check data-call buttons
datacalls = re.findall(r'data-call="([^"]+)"', content)
print(f'\n8. DATA-CALL BUTTONS: {len(datacalls)}')
func_calls = set(re.findall(r'data-call="([^"]+)"', content))
for fc in sorted(func_calls):
    # Check if function exists
    if f'function {fc}' not in content and f'window.{fc}' not in content and f'async function {fc}' not in content:
        print(f'   MISSING HANDLER: {fc}')

# 9. Check event listeners in init
init_listeners = re.findall(r'addEventListener\([\'"](\w+)[\'"]', content)
print(f'\n9. EVENT LISTENERS in init: {len(init_listeners)}')

# 10. Check for proper closing of async function init
if '})();' in content:
    print('\n10. Init function properly closed: YES')
else:
    print('\n10. Init function properly closed: NO')

# 11. Check admin auth shim position
if 'CORE UTILITIES' in content:
    idx = content.index('CORE UTILITIES')
    print(f'\n11. CORE UTILITIES defined at position: {idx} ({idx/len(content)*100:.1f}% through file)')

# 12. Check for syntax errors in template literals
if 'unreachable code after return' in content:
    print('\nWARNING: Unreachable code after return found in source')

print('\n=== AUDIT COMPLETE ===')