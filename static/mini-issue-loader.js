(function () {
    const PRIMARY_BACKEND_URL = (window.BACKEND_URL || "https://silvius.world").replace(/\/$/, "");
    const SAME_ORIGIN_BACKEND = window.location.origin.replace(/\/$/, "");
    const LANDING_PREVIEWS = {
        sales: {
            eyebrow: "Live Briefing Preview",
            headline: "What operators see before everyone else",
            body: "A compact morning brief with one market shift, one execution angle, and one risk you should not ignore.",
            bullets: [
                "Breaking move with context, not just links",
                "One immediate action to take today",
                "Risk scan so you do not miss the downside"
            ]
        },
        "sales-v1-urgency": {
            eyebrow: "Capacity Preview",
            headline: "The issue that makes urgency concrete",
            body: "A sharp briefing built for buyers who need a reason to act now instead of delaying another week.",
            bullets: [
                "One closing window to watch",
                "One signal competitors are missing",
                "One action to take before the window moves"
            ]
        },
        "sales-v2-social": {
            eyebrow: "Crowded Room Signal",
            headline: "The issue built to prove momentum",
            body: "This sample shows what a social-proof led pitch looks like when the product still has substance behind it.",
            bullets: [
                "Operator movement and why it matters",
                "A real use case from the field",
                "The next step readers usually take"
            ]
        },
        "sales-v3-minimal": {
            eyebrow: "Minimal Brief",
            headline: "Less noise. More signal.",
            body: "A stripped down issue for readers who only want the signal, the implication, and the move.",
            bullets: [
                "Single high-signal shift",
                "Short strategic implication",
                "Next move in plain language"
            ]
        },
        "sales-v4-video": {
            eyebrow: "Walkthrough Sample",
            headline: "What the 60-second pitch does not show",
            body: "This sample issue follows the same path as the video page: show the product, then prove the depth behind it.",
            bullets: [
                "Morning summary in operator language",
                "Why the story matters commercially",
                "What to do before tomorrow morning"
            ]
        },
        "sales-v5-story": {
            eyebrow: "Story-Driven Brief",
            headline: "Narrative that still lands a decision",
            body: "A preview tuned for story-led pages that still needs to convert into a hard business decision.",
            bullets: [
                "Narrative hook tied to market reality",
                "Operator takeaway in plain English",
                "A clean next action, not fluff"
            ]
        },
        "sales-v6-faq": {
            eyebrow: "FAQ Sample",
            headline: "A briefing that answers the real objection",
            body: "This sample issue is tuned for skeptical readers who want the product proven before they opt in.",
            bullets: [
                "The signal itself",
                "Why it is credible",
                "What action the reader should take"
            ]
        },
        "sample-v1-quiz": {
            eyebrow: "Quiz Match",
            headline: "Your sample issue is ready",
            body: "This preview mirrors the quiz flow: fast personalization, quick value, and one next step into the trial.",
            bullets: [
                "Topic-matched lead story",
                "One tactical move based on your answers",
                "A direct invitation into the full trial"
            ]
        },
        "sample-v2-instant": {
            eyebrow: "Instant Preview",
            headline: "Read the style, then unlock the full feed",
            body: "A lightweight preview that shows the rhythm of the brief before asking for the email.",
            bullets: [
                "Lead story with operator framing",
                "One short tactical note",
                "A clean handoff into trial activation"
            ]
        },
        "sample-v3-referral": {
            eyebrow: "Referral Sample",
            headline: "The issue readers forward",
            body: "This version emphasizes why current readers share the briefing and how the next reader gets immediate value.",
            bullets: [
                "A signal worth forwarding",
                "Fast context for new readers",
                "Immediate access to the next issue"
            ]
        },
        "sample-v4-exit": {
            eyebrow: "Exit Capture Preview",
            headline: "Before you leave, take one real issue",
            body: "A short rescue preview for exit-intent pages that converts interest into an actual inbox relationship.",
            bullets: [
                "One missed signal from this week",
                "Why it matters right now",
                "One click into the trial"
            ]
        },
        "sample-v5-squeeze": {
            eyebrow: "Squeeze Page Sample",
            headline: "Short form page, real value delivery",
            body: "This sample keeps the promise tight: a useful issue now, then the 3-day trial if the reader wants more.",
            bullets: [
                "Tight opening headline",
                "One practical takeaway",
                "Immediate email delivery promise"
            ]
        }
    };

    let bootstrapConfig = {
        landingVersion: "landing"
    };
    let overlay;
    let messageNode;
    let emailNode;
    let consentNode;
    let submitNode;
    let checkoutNode;
    let previewHeadlineNode;
    let previewBodyNode;
    let previewListNode;
    let previewEyebrowNode;
    let bound = false;
    let attributedAgent = "organic";
    let landingTopic = "general";

    function initializeAttribution() {
        try {
            const params = new URLSearchParams(window.location.search || "");
            attributedAgent = params.get("agent") || params.get("ref") || sessionStorage.getItem("attributed_agent") || "organic";
            landingTopic = params.get("subject") || params.get("topic") || sessionStorage.getItem("landing_topic") || "general";
            sessionStorage.setItem("attributed_agent", attributedAgent);
            sessionStorage.setItem("landing_topic", landingTopic);
            sessionStorage.setItem("landing_page", window.location.pathname || "/");
        } catch (error) {
            attributedAgent = "organic";
            landingTopic = "general";
            void error;
        }
    }

    function sendCheckin() {
        fetchWithFailover("/api/agent/checkin", {
            method: "POST",
            headers: {
                "Content-Type": "application/json"
            },
            body: JSON.stringify({
                agent_id: attributedAgent,
                location: window.location.pathname,
                topic: landingTopic,
                timestamp: new Date().toISOString(),
                user_agent: String(navigator.userAgent || "").slice(0, 100),
                referrer: document.referrer || "direct"
            })
        }).catch(function () {
            return null;
        });
    }

    function backendCandidates() {
        const list = [];
        if (PRIMARY_BACKEND_URL) {
            list.push(PRIMARY_BACKEND_URL);
        }
        const isLocal = ["localhost", "127.0.0.1"].includes(window.location.hostname);
        if (isLocal && SAME_ORIGIN_BACKEND && !list.includes(SAME_ORIGIN_BACKEND)) {
            list.push(SAME_ORIGIN_BACKEND);
        }
        return list;
    }

    async function fetchWithFailover(path, options) {
        const candidates = backendCandidates();
        let lastError = null;

        for (const base of candidates) {
            const controller = new AbortController();
            const timeout = window.setTimeout(function () {
                controller.abort();
            }, 45000);

            try {
                const response = await fetch(base + path, Object.assign({}, options, {
                    mode: "cors",
                    signal: controller.signal
                }));
                window.clearTimeout(timeout);
                if (response.ok) {
                    return response;
                }
                const payload = await response.json().catch(function () {
                    return {};
                });
                const reason = payload.message || payload.error || response.statusText || ("HTTP " + response.status);
                lastError = new Error(reason);
                if (response.status !== 404) {
                    throw lastError;
                }
            } catch (error) {
                window.clearTimeout(timeout);
                lastError = error;
            }
        }

        throw lastError || new Error("Network unavailable");
    }

    function previewFor(version) {
        return LANDING_PREVIEWS[version] || LANDING_PREVIEWS.sales;
    }

    function escapeHtml(value) {
        return String(value || "")
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/\"/g, "&quot;")
            .replace(/'/g, "&#39;");
    }

    function ensureUi() {
        if (overlay) {
            return;
        }

        overlay = document.createElement("div");
        overlay.id = "mini-issue-overlay";
        overlay.style.cssText = [
            "position:fixed",
            "inset:0",
            "z-index:9999",
            "display:none",
            "align-items:center",
            "justify-content:center",
            "padding:24px",
            "background:rgba(2,6,23,0.82)"
        ].join(";");

        overlay.innerHTML = [
            '<div style="width:min(780px,100%);max-height:90vh;overflow:auto;border:1px solid rgba(148,163,184,0.18);border-radius:24px;background:linear-gradient(180deg,#0f172a 0%,#111827 100%);box-shadow:0 32px 80px rgba(15,23,42,0.6);color:#e5e7eb;position:relative;">',
            '<button type="button" id="mini-issue-close" aria-label="Close" style="position:absolute;top:18px;right:18px;border:0;background:rgba(148,163,184,0.16);color:#fff;width:36px;height:36px;border-radius:999px;font-size:18px;cursor:pointer;">x</button>',
            '<div style="padding:28px 28px 20px 28px;border-bottom:1px solid rgba(148,163,184,0.12);">',
            '<p id="mini-issue-eyebrow" style="margin:0 0 8px 0;font-size:11px;letter-spacing:0.18em;text-transform:uppercase;color:#93c5fd;">Live Briefing Preview</p>',
            '<h3 id="mini-issue-headline" style="margin:0 0 12px 0;font-size:30px;line-height:1.15;color:#fff;">Your first issue is one step away</h3>',
            '<p id="mini-issue-body" style="margin:0;color:#cbd5e1;font-size:15px;line-height:1.7;">Read the shape of the briefing now, then send the full trial to your inbox.</p>',
            '</div>',
            '<div style="padding:24px 28px;display:grid;grid-template-columns:minmax(0,1.1fr) minmax(320px,0.9fr);gap:22px;">',
            '<section style="background:rgba(15,23,42,0.55);border:1px solid rgba(59,130,246,0.22);border-radius:18px;padding:22px;">',
            '<p style="margin:0 0 14px 0;font-size:12px;text-transform:uppercase;letter-spacing:0.14em;color:#34d399;">Mini Issue</p>',
            '<div style="border-left:3px solid #3b82f6;padding-left:14px;margin-bottom:16px;">',
            '<p style="margin:0 0 8px 0;font-size:12px;text-transform:uppercase;color:#93c5fd;">Lead Signal</p>',
            '<p style="margin:0;font-size:16px;line-height:1.7;color:#f8fafc;">A structured briefing built to answer three questions fast: what moved, why it matters, and what to do before the window closes.</p>',
            '</div>',
            '<ul id="mini-issue-list" style="margin:0;padding-left:18px;color:#cbd5e1;line-height:1.8;font-size:14px;">',
            '<li>One high-signal development the market has not absorbed yet</li>',
            '<li>One practical response an operator can execute today</li>',
            '<li>One risk or blind spot worth checking before acting</li>',
            '</ul>',
            '</section>',
            '<section style="background:rgba(15,23,42,0.78);border:1px solid rgba(148,163,184,0.16);border-radius:18px;padding:22px;">',
            '<p style="margin:0 0 12px 0;font-size:12px;text-transform:uppercase;letter-spacing:0.14em;color:#fbbf24;">Unlock 3-Day Trial</p>',
            '<label style="display:block;font-size:13px;color:#cbd5e1;margin-bottom:8px;">Email address</label>',
            '<input id="mini-issue-email" type="email" placeholder="you@example.com" style="width:100%;box-sizing:border-box;padding:13px 14px;border-radius:12px;border:1px solid rgba(148,163,184,0.28);background:#020617;color:#fff;font-size:14px;outline:none;">',
            '<label style="display:flex;align-items:flex-start;gap:10px;margin-top:14px;font-size:12px;color:#94a3b8;line-height:1.5;">',
            '<input id="mini-issue-consent" type="checkbox" style="margin-top:2px;">',
            '<span>I agree to the <a href="/privacy.html" target="_blank" rel="noopener" style="color:#93c5fd;">Privacy Policy</a> and want my sample issue delivered by email.</span>',
            '</label>',
            '<button id="mini-issue-submit" type="button" style="width:100%;margin-top:16px;border:0;border-radius:12px;padding:14px 16px;background:linear-gradient(90deg,#2563eb 0%,#0ea5e9 100%);color:#fff;font-weight:700;font-size:14px;cursor:pointer;">Send My Issue</button>',
            '<p id="mini-issue-message" style="min-height:20px;margin:12px 0 0 0;font-size:12px;color:#cbd5e1;"></p>',
            '<p style="margin:12px 0 0 0;font-size:11px;color:#64748b;line-height:1.5;">No credit card required. Trial activation uses the same backend as the main front door.</p>',
            '</section>',
            '</div>',
            '</div>'
        ].join("");

        document.body.appendChild(overlay);

        messageNode = document.getElementById("mini-issue-message");
        emailNode = document.getElementById("mini-issue-email");
        consentNode = document.getElementById("mini-issue-consent");
        submitNode = document.getElementById("mini-issue-submit");
        checkoutNode = overlay;
        previewEyebrowNode = document.getElementById("mini-issue-eyebrow");
        previewHeadlineNode = document.getElementById("mini-issue-headline");
        previewBodyNode = document.getElementById("mini-issue-body");
        previewListNode = document.getElementById("mini-issue-list");

        document.getElementById("mini-issue-close").addEventListener("click", closeOverlay);
        overlay.addEventListener("click", function (event) {
            if (event.target === overlay) {
                closeOverlay();
            }
        });
        submitNode.addEventListener("click", function () {
            window.submitTrial(emailNode.value, {
                trigger: "mini-issue-overlay",
                checkoutUrl: checkoutNode.dataset.checkoutUrl || ""
            });
        });
    }

    function renderPreview() {
        const preview = previewFor(bootstrapConfig.landingVersion);
        if (!previewHeadlineNode) {
            return;
        }
        previewEyebrowNode.textContent = preview.eyebrow;
        previewHeadlineNode.textContent = preview.headline;
        previewBodyNode.textContent = preview.body;
        previewListNode.innerHTML = preview.bullets
            .map(function (item) {
                return "<li>" + escapeHtml(item) + "</li>";
            })
            .join("");
    }

    function setMessage(text, tone) {
        if (!messageNode) {
            return;
        }
        messageNode.textContent = text || "";
        if (tone === "error") {
            messageNode.style.color = "#fca5a5";
        } else if (tone === "success") {
            messageNode.style.color = "#86efac";
        } else {
            messageNode.style.color = "#cbd5e1";
        }
    }

    function openOverlay(options) {
        ensureUi();
        renderPreview();
        overlay.style.display = "flex";
        checkoutNode.dataset.checkoutUrl = (options && options.checkoutUrl) || "";
        if (options && options.email) {
            emailNode.value = options.email;
        }
        setMessage("", "info");
        window.setTimeout(function () {
            emailNode.focus();
        }, 20);
    }

    function closeOverlay() {
        if (!overlay) {
            return;
        }
        overlay.style.display = "none";
        setMessage("", "info");
    }

    function normalizeEmail(value) {
        return String(value || "").trim().toLowerCase();
    }

    function looksLikeEmail(value) {
        return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value || "");
    }

    function primaryEmailInput(context) {
        if (context && typeof context.querySelector === "function") {
            const scoped = context.querySelector('input[type="email"]');
            if (scoped) {
                return scoped;
            }
        }
        return document.querySelector('input[type="email"]');
    }

    async function submitTrialInternal(email, extra) {
        ensureUi();
        const normalized = normalizeEmail(email);
        if (!looksLikeEmail(normalized)) {
            setMessage("Please enter a valid email address.", "error");
            openOverlay({ email: normalized, checkoutUrl: extra && extra.checkoutUrl });
            return null;
        }
        if (!consentNode.checked) {
            setMessage("Please accept the privacy policy before delivery.", "error");
            openOverlay({ email: normalized, checkoutUrl: extra && extra.checkoutUrl });
            return null;
        }

        submitNode.disabled = true;
        submitNode.style.opacity = "0.7";
        submitNode.textContent = "Activating...";
        setMessage("Activating your 3-day trial. First launch can take up to 30 seconds.", "info");

        try {
            const response = await fetchWithFailover("/api/trial/activate", {
                method: "POST",
                headers: {
                    "Content-Type": "application/json"
                },
                body: JSON.stringify({
                    email: normalized,
                    agent_id: attributedAgent,
                    topic: landingTopic,
                    landing_page: sessionStorage.getItem("landing_page") || window.location.pathname,
                    conversion_type: "trial_start",
                    landing_version: bootstrapConfig.landingVersion,
                    landing_path: window.location.pathname,
                    landing_title: document.title,
                    referrer: document.referrer,
                    checkout_url: (extra && extra.checkoutUrl) || "",
                    trigger: (extra && extra.trigger) || "inline-trial"
                })
            });
            const payload = await response.json().catch(function () {
                return {};
            });
            if (!response.ok) {
                throw new Error(payload.message || payload.error || "Server unavailable");
            }
            setMessage(payload.message || "Trial activated. Check your inbox.", "success");
            submitNode.textContent = "Delivered";
            if (window.confetti) {
                try {
                    window.confetti({ particleCount: 80, spread: 60, origin: { y: 0.65 } });
                } catch (error) {
                    void error;
                }
            }
            return payload;
        } catch (error) {
            const reason = error && error.message ? error.message : "Server unavailable";
            setMessage("System busy: " + reason, "error");
            throw error;
        } finally {
            submitNode.disabled = false;
            submitNode.style.opacity = "1";
            if (submitNode.textContent !== "Delivered") {
                submitNode.textContent = "Send My Issue";
            }
        }
    }

    function bindSquareCheckout() {
        if (document.documentElement.dataset.inlineCheckoutBound === "1") {
            return;
        }
        document.documentElement.dataset.inlineCheckoutBound = "1";
        document.addEventListener("click", function (event) {
            const link = event.target.closest('a[href*="checkout.square.site"]');
            if (!link) {
                return;
            }
            event.preventDefault();
            event.stopImmediatePropagation();
            openOverlay({ checkoutUrl: link.href });
        }, true);
    }

    function bindRedirectForms() {
        const forms = document.querySelectorAll("form");
        forms.forEach(function (form) {
            if (form.dataset.inlineTrialBound === "1") {
                return;
            }
            const emailInput = form.querySelector('input[type="email"]');
            if (!emailInput) {
                return;
            }
            const inlineHandler = form.getAttribute("onsubmit") || "";
            if (!/index\.html\?email/i.test(inlineHandler) && form.hasAttribute("action") && form.getAttribute("action")) {
                return;
            }
            form.dataset.inlineTrialBound = "1";
            form.addEventListener("submit", function (event) {
                event.preventDefault();
                event.stopImmediatePropagation();
                openOverlay({ email: emailInput.value });
            }, true);
        });
    }

    function bindLegacyHandlers() {
        ["deliverQuizSample", "grabSample", "handleSubmit"].forEach(function (name) {
            const existing = window[name];
            if (typeof existing !== "function" || existing.__miniIssueWrapped) {
                return;
            }
            const wrapped = function (event) {
                if (event && typeof event.preventDefault === "function") {
                    event.preventDefault();
                }
                const input = primaryEmailInput(document);
                openOverlay({ email: input ? input.value : "" });
                return false;
            };
            wrapped.__miniIssueWrapped = true;
            window[name] = wrapped;
        });
    }

    function bindButtons() {
        const selectors = [
            '#storefront-cta',
            'a[href="#trial"]',
            'a[href="#lock"]'
        ];
        selectors.forEach(function (selector) {
            document.querySelectorAll(selector).forEach(function (element) {
                if (element.dataset.inlineTrialBound === "1") {
                    return;
                }
                element.dataset.inlineTrialBound = "1";
                element.addEventListener("click", function (event) {
                    event.preventDefault();
                    const input = primaryEmailInput(document);
                    openOverlay({ email: input ? input.value : "" });
                });
            });
        });
    }

    function initMiniIssueBootstrap(config) {
        bootstrapConfig = Object.assign({}, bootstrapConfig, config || {});
        initializeAttribution();
        if (document.body && bootstrapConfig.landingVersion) {
            document.body.dataset.landingVersion = bootstrapConfig.landingVersion;
        }
        ensureUi();
        renderPreview();
        sendCheckin();
        if (!bound) {
            bindSquareCheckout();
            bindRedirectForms();
            bindLegacyHandlers();
            bindButtons();
            bound = true;
        }
    }

    window.initMiniIssueBootstrap = initMiniIssueBootstrap;
    window.instantDeliver = function (options) {
        openOverlay(options || {});
    };
    window.submitTrial = function (email, extra) {
        return submitTrialInternal(email, extra || {});
    };
})();
