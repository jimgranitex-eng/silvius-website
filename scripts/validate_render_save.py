#!/usr/bin/env python3
from app import fetch_one
row = fetch_one('SELECT finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1')
html_blob = row['finished_newsletter'] if row else ''
has_anchor = '<a ' in html_blob.lower()
has_svg_data = ('data:image/svg+xml' in html_blob.lower()) or ('data:image/svg+xml;utf8' in html_blob.lower())
with open('c:\\Users\\ssjin\\silvius-mainfix\\scripts\\validate_result.txt', 'w', encoding='utf-8') as f:
    f.write(f'has_anchor: {has_anchor}\n')
    f.write(f'has_svg_data: {has_svg_data}\n')
    f.write('\nSNIPPET:\n')
    f.write((html_blob or '')[:2000])
print('wrote validate_result.txt')
