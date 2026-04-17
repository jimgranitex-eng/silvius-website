import argparse
import json
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup


def inspect_url(url: str):
    headers = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 '
                      '(KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36'
    }
    result = {
        'url': url,
        'domain': urlparse(url).netloc.lower(),
        'og_image': '',
        'copyright_notice': '',
        'robots': '',
        'recommended_text_policy': 'fair-use-executive-digest',
        'recommended_image_policy': 'topic-based-unsplash-or-house-fallback',
        'republication_safe': False,
        'digest_safe': True,
        'notes': [],
    }

    try:
        response = requests.get(url, headers=headers, timeout=12)
        response.raise_for_status()
        soup = BeautifulSoup(response.content, 'html.parser')

        og_image = soup.find('meta', attrs={'property': 'og:image'}) or soup.find('meta', attrs={'name': 'twitter:image'})
        if og_image and og_image.get('content'):
            result['og_image'] = og_image.get('content', '').strip()

        robots = soup.find('meta', attrs={'name': 'robots'})
        if robots and robots.get('content'):
            result['robots'] = robots.get('content', '').strip()

        text_blob = soup.get_text(' ', strip=True)
        lowered = text_blob.lower()
        for marker in ('copyright', 'all rights reserved', 'terms of use', 'licensing', 'reuse prohibited'):
            if marker in lowered:
                result['copyright_notice'] = marker
                break

        if result['og_image']:
            result['notes'].append('Lead editorial image detected — do not display or rehost it in the newsletter; use a topic-safe Unsplash or house-image fallback instead.')
        if result['copyright_notice']:
            result['notes'].append('Rights notice found on page — keep to digest/commentary formatting and attribution only.')
        if result['robots']:
            result['notes'].append(f"Robots hint present: {result['robots']}")

        result['notes'].append('Default safe mode: do not republish full text; transform the material into a longer executive digest with commentary and move the legal notice into a subtle footer with source attribution.')
    except Exception as exc:
        result['notes'].append(f'Inspection error: {exc}')

    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Rule-based legal / copyright gate for source URLs.')
    parser.add_argument('url', help='Source URL to inspect')
    args = parser.parse_args()
    print(json.dumps(inspect_url(args.url), indent=2))
