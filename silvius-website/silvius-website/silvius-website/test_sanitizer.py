import app
bad_input = "Format the following raw article text into well-structured HTML.\n\n[FEED SUMMARY]: Bose Lifestyle Ultra Soundbar... CNET...\nBose brings back its 'Lifestyle' branding... WIRED...\n\nHere is the raw scraped text that is ugly."
result = app.sanitize_article_html(bad_input, "https://example.com/bose.jpg")
print("--- START OUTPUT ---")
print(result)
print("--- END OUTPUT ---")
