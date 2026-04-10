import sys
from app import generate_article_batch

arts = generate_article_batch('fashion')
print('COUNT', len(arts))
if arts:
    print('FIRST_SNIPPET:\n', arts[0][:800])
else:
    print('NO ARTICLES')
