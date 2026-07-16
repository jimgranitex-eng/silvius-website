with open(r'C:\x\silvius-website\app.py', 'r', encoding='utf-8') as f:
    c = f.read()

# Find the generate_premium_newsletter_v9_2_9 function
idx = c.find('def generate_premium_newsletter_v9_2_9(')
next_def = c.find('\ndef ', idx+20)

# Read the new engine content
with open(r'C:\x\silvius-website\new_engine.py', 'r', encoding='utf-8') as f:
    new_engine = f.read()

# Replace the function
new_c = c[:idx] + new_engine + c[next_def:]

with open(r'C:\x\silvius-website\app.py', 'w', encoding='utf-8') as f:
    f.write(new_c)

print('Replaced successfully!')
print(f'Replaced {next_def - idx} chars with {len(new_engine)} chars')