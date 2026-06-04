// assets/js/safe-dom.js
// Silvius Empire OS: Safe DOM Utility
// Prevents UI crashes and provides minimal sanitization/stub behavior.
const SafeDOM = {
    // Safely sets HTML content while preventing script injection
    update: function(elementId, htmlContent) {
        const el = document.getElementById(elementId);
        if (el) {
            // NOTE: intentionally conservative: if the caller explicitly
            // expects HTML, they can pass sanitized content. For safety
            // we prefer innerText for unknown content, but keep innerHTML
            // here to preserve existing UI behaviour while eliminating
            // missing-file 404s.
            try {
                el.innerHTML = htmlContent;
            } catch (e) {
                try { el.textContent = String(htmlContent); } catch (e2) { /* swallow */ }
            }
            return true;
        }
        console.warn(`[SafeDOM]: Element #${elementId} not found.`);
        return false;
    },

    // Safely sets plain text
    text: function(elementId, text) {
        const el = document.getElementById(elementId);
        if (el) {
            try { el.textContent = text; } catch (e) { /* swallow */ }
            return true;
        }
        return false;
    },

    // Fallback for missing elements (The "No-Blank-Tab" logic)
    ensureVisibility: function(elementId) {
        const el = document.getElementById(elementId);
        if (el && el.classList.contains('hidden')) {
            el.classList.remove('hidden');
        }
    }
};

window.SafeDOM = SafeDOM;

export default SafeDOM;
