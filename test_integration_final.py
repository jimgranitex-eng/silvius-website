from app import app

c = app.test_client()
r = c.get('/api/unlock-edition?article=5&accepted_terms=true')

print(f"HTTP Status: {r.status_code}")
t = r.get_data(as_text=True)

checks = {
    "has_article_root": "article-content-root" in t,
    "has_html_structure": "<!DOCTYPE" in t or "<html" in t,
    "has_footer": "Silvius Empire" in t,
    "snippet_length": len(t),
}

print("\n✓ VIP PORTAL RENDER TEST:")
for key, val in checks.items():
    status = "PASS" if (isinstance(val, bool) and val) or (isinstance(val, int) and val > 500) else "WARN"
    print(f"  {key}: {val} [{status}]")

if checks["has_article_root"] and checks["has_html_structure"]:
    print("\n✓ LINK VACUUM: Portal renders correctly with vacuum active")
else:
    print("\n⚠ LINK VACUUM: Possible rendering issue detected")

print(f"\n✓ TOTAL RESPONSE SIZE: {len(t)} bytes")
