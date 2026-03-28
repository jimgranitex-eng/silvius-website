import sqlite3
import datetime

def seed_food_articles():
    conn = sqlite3.connect('empire_customers.db')
    cursor = conn.cursor()
    
    articles = [
        "<h2>The Maillard Reaction</h2><p>The secret to a restaurant-quality sear on a steak or scallop isn't just heat—it's patience. The Maillard reaction creates that beautiful crust, but moving the protein too early tears it. Let the pan do the work.</p>",
        "<h2>Emulsification in Pan Sauces</h2><p>A broken pan sauce is a tragedy. To keep your butter and reduction perfectly unified, always mount cold butter into your pan off the heat, swirling constantly to create a tight emulsion.</p>",
        "<h2>Resting Your Dough</h2><p>Whether it's fresh pasta or a sourdough boule, gluten needs time to relax. Skipping the resting phase leads to tough, chewy results. Give your dough at least 30 minutes of peace before rolling or shaping.</p>"
    ]
    
    for i, content in enumerate(articles):
        cursor.execute('''
            INSERT INTO content_reservoir (niche_topic, finished_newsletter, is_used, created_at)
            VALUES (?, ?, 0, ?)
        ''', ('Culinary Arts & Recipes', content, str(datetime.datetime.now())))
        
    conn.commit()
    conn.close()
    print("✅ Successfully injected 3 Culinary Arts & Recipes articles into the tank!")

if __name__ == '__main__':
    seed_food_articles()
