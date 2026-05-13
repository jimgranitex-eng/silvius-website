from app import query_sql, fetch_one
rows = query_sql("SELECT id, niche_topic, is_used, created_at, length(finished_newsletter) as length FROM content_reservoir ORDER BY id DESC LIMIT 3")
print(rows)
latest = fetch_one("SELECT finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1")
if latest:
    with open('seed_output_preview.html','w',encoding='utf8') as f:
        f.write(latest['finished_newsletter'])
    print('WROTE seed_output_preview.html')
else:
    print('No latest row found')
