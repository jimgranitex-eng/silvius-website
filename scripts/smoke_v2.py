"""Smoke test for V2 content engine (build_premium_dossier).

Run: python scripts/smoke_v2.py
"""
import sys
import traceback

try:
    try:
        import agents.content_engine as ce
        engine = ce
    except Exception:
        engine = None
        try:
            # fallback to app's implementation if present
            from app import build_premium_dossier as bp
            engine = None
            bp_fallback = bp
        except Exception as e:
            print('No content engine available:', e)
            sys.exit(2)

    if engine:
        articles = engine.build_premium_dossier('Food')
    else:
        articles = bp_fallback('Food')

    print('articles_count=', len(articles))
    if not articles:
        print('NO ARTICLES RETURNED')
        sys.exit(3)

    first = articles[0]
    # Count paragraph-like tags
    p_count = first.count('<p') + first.count('<h4') + first.count('<h3') + first.count('<h2')
    print('first_length=', len(first))
    print('paragraph_like_count=', p_count)
    # Check for recipe block markers
    recipe_markers = ['OPERATOR BONUS: CULINARY INTEL', 'CULINARY', 'Espresso-Rubbed', 'Charred Lemon-Garlic']
    found_recipe = any(m in first for m in recipe_markers)
    print('recipe_block_found=', found_recipe)
    # Print snippet
    print('snippet:\n', first[:800].replace('\n', ' ') )
except Exception:
    traceback.print_exc()
    sys.exit(10)
