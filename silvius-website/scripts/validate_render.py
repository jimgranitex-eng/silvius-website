#!/usr/bin/env python3
"""Validate that the latest reservoir item contains no <a> tags in the body
and that the Intelligence Visual uses a data:image/svg+xml URI.
"""
from app import fetch_one

row = fetch_one('SELECT finished_newsletter FROM content_reservoir ORDER BY id DESC LIMIT 1')
html_blob = row['finished_newsletter'] if row else ''

has_anchor = '<a ' in html_blob.lower()
has_svg_data = ('data:image/svg+xml' in html_blob.lower()) or ('data:image/svg+xml;utf8' in html_blob.lower())

print('has_anchor:', has_anchor)
print('has_svg_data:', has_svg_data)
if len(html_blob) > 800:
    print('\nSNIPPET:\n', html_blob[:800])
else:
    print('\nHTML BLOB:\n', html_blob)
