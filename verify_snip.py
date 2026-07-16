with open(r'C:\x\silvius-website\newsletterSnipt101.txt', 'r') as f:
    c = f.read()
print('Size:', len(c))
print('Lines:', c.count('\n')+1)
sections = ['smart_pipeline_router', 'generate_article_batch', 'seed_reservoir_if_empty', '_enqueue_trial_activation', 'delivery_agent_send', 'newsletter_premium.html', 'TRIAL FLOW', 'KEY FILES']
for s in sections:
    print(s + ': ' + ('OK' if s in c else 'MISSING'))