from app import generate_article_batch
arts = generate_article_batch('travel')
print('count=', len(arts))
print('svg_in_first=', 'data:image/svg+xml' in arts[0])
print(arts[0][:400])
