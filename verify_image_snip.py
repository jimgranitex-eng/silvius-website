with open(r'C:\x\silvius-website\newsletterImageSnipt101.txt', 'r') as f:
    c = f.read()
print('Size:', len(c))
print('Lines:', c.count('\n')+1)
sections = ['GLOBAL_IMAGE_MAP', 'LOGO_KILL_LIST_HOSTS', 'is_likely_logo_or_junk', 'is_valid_image', 'validate_and_select_image', 'VAULT', 'newsletter_premium.html', 'HERO IMAGE', 'delivery_agent_send', 'VAULT STATS', 'KEY FILES', 'FINAL IMAGE VALIDATION', 'FLOW SUMMARY']
for s in sections:
    print(s + ': ' + ('OK' if s in c else 'MISSING'))