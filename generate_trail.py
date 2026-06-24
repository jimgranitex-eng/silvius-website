
import app
import logging
import os

# Set up logging to see the output from the app
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger('trail_generator')

def generate_newsletter_trail():
    """
    Generates a series of newsletters on different topics to form a 'trail'.
    """
    # Deactivate AI for generating the newsletter trail
    app.set_ai_state(False)

    topics = ["Tech", "Health", "Finance"]
    trail = {}

    for topic in topics:
        logger.info(f"--- Generating newsletter for topic: {topic} ---")
        # Use a flask application context to make sure the functions in app.py run correctly
        with app.app.app_context():
            articles = app.generate_article_batch(topic)
        if articles:
            # Assuming generate_article_batch returns a list of articles,
            # and we are interested in the first one.
            trail[topic] = articles[0]['html']
        else:
            trail[topic] = "Failed to generate newsletter for this topic."
        logger.info(f"--- Finished generating for topic: {topic} ---")
        
    return trail

if __name__ == "__main__":
    newsletter_trail = generate_newsletter_trail()
    for topic, html_content in newsletter_trail.items():
        print(f"--- Newsletter for {topic} ---")
        print(html_content)
        print(f"--- End of Newsletter for {topic} ---")
        print(os.linesep * 2)
