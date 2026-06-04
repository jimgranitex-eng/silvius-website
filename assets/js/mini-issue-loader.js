// MINI-ISSUE LOADER v2.0 - Embeds actual newsletter preview
// Add this script to ALL landing pages: sales-v1 through sales-v6, sample-v1 through v5

(function() {
    'use strict';
    
    // CONFIGURATION
    const CONFIG = {
        // Auto-detect subject from URL: ?subject=cooking or ?id=xyz&topic=tech
        urlParams: new URLSearchParams(window.location.search),
        
        // Issue numbering system (auto-increments daily)
        issueData: {
            number: Math.floor((new Date() - new Date('2026-01-01')) / (1000 * 60 * 60 * 24)) + 847,
            date: new Date().toLocaleDateString('en-US', { 
                weekday: 'long', 
                year: 'numeric', 
                month: 'long', 
                day: 'numeric' 
            }),
            volume: 'Vol. II'
        },
        
        // Content database for 5 subjects (miniature versions)
        content: {
            cooking: {
                headline: "The Sunday Dinner Secret",
                subhead: "How Grandma's 1947 Technique Still Outperforms Modern Ovens",
                lead: "Yesterday, 73-year-old Margaret Chen from Ohio revealed why her roast chicken never dries out. 'My mother taught me this in 1952,' she said. The method takes 4 minutes longer but produces restaurant-quality results...",
                bullet1: "The 'Butter Under Skin' trick (no basting needed)",
                bullet2: "Temperature mistake 90% of seniors make",
                bullet3: "Grandkid-friendly sides that cook simultaneously",
                cta: "Get Today's Full Recipe + 3-Day Trial"
            },
            tech: {
                headline: "Your Phone Is Listening (Here's the Fix)",
                subhead: "3 Settings to Disable Today That Block 94% of Scam Calls",
                lead: "Last Tuesday, Robert from Florida received his 47th robocall. 'I was ready to throw the phone out,' he told us. But after changing these three settings—taking 90 seconds—his spam calls dropped to zero...",
                bullet1: "The 'Silence Unknown Callers' toggle location",
                bullet2: "Hidden app permission draining your battery",
                bullet3: "How to video-call grandchildren in HD",
                cta: "Get Tech Protection Guide + 3-Day Trial"
            },
            finance: {
                headline: "The $2,400 Social Security Mistake",
                subhead: "Why 68% of Retirees Claim at the Wrong Age (Cost Analysis)",
                lead: "William and Patricia, married 41 years, discovered last month they had been leaving $200 monthly on the table. 'We claimed at 62 because everyone said to,' William explained. The breakeven calculation shows...",
                bullet1: "Age 67 vs 70: The $50,000 difference",
                bullet2: "Spousal benefit loophole ending 2026",
                bullet3: "Medicare Part B timing calculator",
                cta: "Get Full Financial Brief + 3-Day Trial"
            },
            health: {
                headline: "The 7-Minute Arthritis Relief",
                subhead: "Mayo Clinic Study: Morning Routine Reduces Joint Pain 43%",
                lead: "Dr. Sarah Mitchell's recent findings surprised the rheumatology community. Patients over 65 who performed this specific sequence before breakfast reported dramatic mobility improvements within 9 days...",
                bullet1: "The 'Warm Shower Protocol' timing",
                bullet2: "Anti-inflammatory breakfast mistake",
                bullet3: "When to walk vs. when to rest",
                cta: "Get Wellness Protocol + 3-Day Trial"
            },
            travel: {
                headline: "The Hidden Senior Travel Hack",
                subhead: "How to Fly First Class for Coach Price (Legitimate Method)",
                lead: "When Eleanor, 71, booked her Rome trip last March, she paid $287 for a seat worth $1,200. 'The gate agent asked how I did it,' she laughed. The strategy involves timing and one specific membership...",
                bullet1: "Tuesday 3pm booking window",
                bullet2: "AARP benefit most members ignore",
                bullet3: "Travel insurance that covers pre-existing conditions",
                cta: "Get Travel Insider Guide + 3-Day Trial"
            }
        }
    };

    // DETECT SUBJECT from URL or default to cooking
    const subject = CONFIG.urlParams.get('subject') || 
                   CONFIG.urlParams.get('topic') || 
                   CONFIG.urlParams.get('s') || 
                   'cooking'; // Default fallback
    
    const issue = CONFIG.content[subject] || CONFIG.content.cooking;
    
    // BUILD MINI-ISSUE HTML
    const miniIssueHTML = `
        <div id="mini-issue-container" style="
            background: linear-gradient(135deg, #f8fafc 0%, #e2e8f0 100%);
            border: 3px solid #cbd5e1;
            border-radius: 12px;
            padding: 30px;
            margin: 20px 0;
            font-family: Georgia, serif;
            box-shadow: 0 10px 40px rgba(0,0,0,0.1);
            position: relative;
            overflow: hidden;
        ">
            <!-- Watermark/Background Pattern -->
            <div style="
                position: absolute;
                top: 50%;
                left: 50%;
                transform: translate(-50%, -50%) rotate(-45deg);
                font-size: 80px;
                opacity: 0.03;
                color: #000;
                pointer-events: none;
                font-weight: bold;
                letter-spacing: 20px;
            ">SAMPLE</div>
            
            <!-- Header -->
            <div style="border-bottom: 2px solid #94a3b8; padding-bottom: 15px; margin-bottom: 20px;">
                <div style="display: flex; justify-content: space-between; align-items: baseline;">
                    <div style="font-size: 24px; font-weight: 900; color: #1e293b; letter-spacing: -0.5px;">
                        ${subject.toUpperCase()} DAILY BRIEF
                    </div>
                    <div style="text-align: right; font-size: 12px; color: #64748b;">
                        <div style="font-weight: bold; color: #0f172a;">${CONFIG.issueData.volume}</div>
                        <div>Issue No. ${CONFIG.issueData.number}</div>
                        <div>${CONFIG.issueData.date}</div>
                    </div>
                </div>
            </div>
            
            <!-- Lead Story -->
            <div style="margin-bottom: 25px;">
                <h2 style="
                    font-size: 28px;
                    font-weight: 800;
                    color: #0f172a;
                    margin: 0 0 10px 0;
                    line-height: 1.2;
                ">${issue.headline}</h2>
                <h3 style="
                    font-size: 16px;
                    color: #475569;
                    font-weight: 600;
                    margin: 0 0 15px 0;
                    font-style: italic;
                ">${issue.subhead}</h3>
                <p style="
                    font-size: 16px;
                    line-height: 1.6;
                    color: #334155;
                    margin: 0;
                ">${issue.lead}</p>
            </div>
            
            <!-- Quick Hits -->
            <div style="
                background: white;
                border-left: 4px solid #10b981;
                padding: 15px 20px;
                margin-bottom: 20px;
                border-radius: 0 8px 8px 0;
            ">
                <div style="font-size: 12px; font-weight: 800; color: #10b981; margin-bottom: 10px; text-transform: uppercase;">
                    TODAY'S BRIEF
                </div>
                <ul style="margin: 0; padding-left: 20px; font-size: 15px; color: #334155; line-height: 1.8;">
                    <li><strong>${issue.bullet1}</strong></li>
                    <li><strong>${issue.bullet2}</strong></li>
                    <li><strong>${issue.bullet3}</strong></li>
                </ul>
            </div>
            
            <!-- Preview Notice -->
            <div style="
                background: #fef3c7;
                border: 1px dashed #f59e0b;
                padding: 12px;
                text-align: center;
                font-size: 13px;
                color: #92400e;
                margin-bottom: 20px;
                border-radius: 6px;
            ">
                <i class="fas fa-eye" style="margin-right: 5px;"></i>
                This is a preview. Full issue delivered instantly to your email.
            </div>
            
            <!-- SUBJECT SELECTOR (Inline) -->
            <div style="margin-bottom: 20px; padding: 15px; background: white; border-radius: 8px; border: 1px solid #e2e8f0;">
                <label style="display: block; font-size: 14px; font-weight: bold; color: #0f172a; margin-bottom: 8px;">
                    Select Your Interest:
                </label>
                <select id="subject-selector" onchange="changeSubject(this.value)" style="
                    width: 100%;
                    padding: 12px;
                    font-size: 16px;
                    border: 2px solid #cbd5e1;
                    border-radius: 6px;
                    background: white;
                    cursor: pointer;
                ">
                    <option value="cooking" ${subject === 'cooking' ? 'selected' : ''}>🍳 Cooking & Recipes</option>
                    <option value="tech" ${subject === 'tech' ? 'selected' : ''}>💻 Technology Help</option>
                    <option value="finance" ${subject === 'finance' ? 'selected' : ''}>💰 Finance & Retirement</option>
                    <option value="health" ${subject === 'health' ? 'selected' : ''}>❤️ Health & Wellness</option>
                    <option value="travel" ${subject === 'travel' ? 'selected' : ''}>✈️ Travel & Leisure</option>
                </select>
            </div>
            
            <!-- DUAL CTA STRATEGY -->
            <div style="display: grid; gap: 12px;">
                <!-- PRIMARY: Instant Free Issue -->
                <button onclick="instantDeliver()" style="
                    background: linear-gradient(135deg, #10b981 0%, #059669 100%);
                    color: white;
                    border: none;
                    padding: 18px 30px;
                    font-size: 18px;
                    font-weight: 800;
                    border-radius: 8px;
                    cursor: pointer;
                    box-shadow: 0 4px 15px rgba(16, 185, 129, 0.3);
                    transition: all 0.2s;
                    text-transform: uppercase;
                    letter-spacing: 0.5px;
                " onmouseover="this.style.transform='translateY(-2px)'" onmouseout="this.style.transform='translateY(0)'>
                    <i class="fas fa-paper-plane" style="margin-right: 8px;"></i>
                    ${issue.cta}
                </button>
                
                <!-- SECONDARY: Subscribe (Subtle) -->
                <div style="text-align: center;">
                    <button onclick="goToSubscribe()" style="
                        background: transparent;
                        color: #64748b;
                        border: 1px solid #cbd5e1;
                        padding: 10px 20px;
                        font-size: 14px;
                        cursor: pointer;
                        border-radius: 6px;
                        transition: all 0.2s;
                    " onmouseover="this.style.background='#f1f5f9'" onmouseout="this.style.background='transparent'">
                        Skip Trial, Subscribe Now →
                    </button>
                </div>
            </div>
            
            <!-- Email Input (Hidden until click) -->
            <div id="email-capture" style="display: none; margin-top: 20px; padding: 20px; background: #f8fafc; border-radius: 8px; border: 2px solid #10b981;">
                <label style="display: block; font-size: 14px; font-weight: bold; color: #0f172a; margin-bottom: 8px;">
                    Where should we send your free issue?
                </label>
                <input type="email" id="trial-email" placeholder="your@email.com" style="
                    width: 100%;
                    padding: 14px;
                    font-size: 16px;
                    border: 2px solid #cbd5e1;
                    border-radius: 6px;
                    margin-bottom: 12px;
                    box-sizing: border-box;
                ">
                <div style="display: flex; gap: 10px;">
                    <button onclick="submitTrial()" style="
                        flex: 1;
                        background: #0f172a;
                        color: white;
                        border: none;
                        padding: 14px;
                        font-size: 16px;
                        font-weight: bold;
                        border-radius: 6px;
                        cursor: pointer;
                    ">Send My Free Issue</button>
                    <button onclick="closeEmailCapture()" style="
                        background: #e2e8f0;
                        color: #475569;
                        border: none;
                        padding: 14px 20px;
                        font-size: 16px;
                        border-radius: 6px;
                        cursor: pointer;
                    ">×</button>
                </div>
                <p style="font-size: 12px; color: #64748b; margin-top: 10px; margin-bottom: 0;">
                    <i class="fas fa-lock" style="margin-right: 4px;"></i>
                    No spam. Unsubscribe anytime. 3-day trial, then $9.99/mo.
                </p>
            </div>
            
            <!-- Success Message -->
            <div id="delivery-success" style="display: none; margin-top: 20px; padding: 20px; background: #d1fae5; border: 2px solid #10b981; border-radius: 8px; text-align: center;">
                <i class="fas fa-check-circle" style="font-size: 40px; color: #10b981; margin-bottom: 10px;"></i>
                <h4 style="margin: 0 0 10px 0; color: #065f46;">Check your inbox!</h4>
                <p style="margin: 0; color: #065f46; font-size: 14px;">
                    Issue No. ${CONFIG.issueData.number} arriving in 2 minutes.<br>
                    <strong>Next:</strong> Daily briefings at 7:00 AM
                </p>
            </div>
        </div>
    `;
    
    // INJECTION LOGIC
    function injectMiniIssue() {
        // Find injection point (look for common containers)
        const targets = [
            document.getElementById('hero-section'),
            document.getElementById('main-content'),
            document.querySelector('.landing-container'),
            document.querySelector('main'),
            document.body
        ];
        
        const target = targets.find(t => t !== null);
        if (target) {
            // Create container
            const container = document.createElement('div');
            container.innerHTML = miniIssueHTML;
            
            // Insert after hero or at top
            if (target.firstChild) {
                target.insertBefore(container, target.firstChild.nextSibling);
            } else {
                target.appendChild(container);
            }
            
            // Add Font Awesome if not present
            if (!document.querySelector('link[href*="font-awesome"]')) {
                const fa = document.createElement('link');
                fa.rel = 'stylesheet';
                fa.href = 'https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css';
                document.head.appendChild(fa);
            }
        }
    }

    // Traffic source detection helper
    function detectTrafficSource() {
        const ref = document.referrer || '';
        const params = CONFIG.urlParams;
        if (params.get('ref')) return 'referral';
        if (params.get('utm_source') === 'facebook') return 'facebook_ad';
        if (params.get('utm_source') === 'email') return 'email_campaign';
        if (ref.includes('google')) return 'seo';
        if (ref.includes('facebook')) return 'social';
        return 'direct';
    }

    // Expose source on window for analytics
    window.__landing_source = detectTrafficSource();
    
    // GLOBAL FUNCTIONS (attached to window for onclick handlers)
    window.changeSubject = function(newSubject) {
        // Reload page with new subject parameter
        const url = new URL(window.location);
        url.searchParams.set('subject', newSubject);
        window.location.href = url.toString();
    };
    
    window.instantDeliver = function() {
        // Show email capture
        document.getElementById('email-capture').style.display = 'block';
        document.getElementById('email-capture').scrollIntoView({ behavior: 'smooth' });
    };
    
    window.closeEmailCapture = function() {
        document.getElementById('email-capture').style.display = 'none';
    };
    
    window.goToSubscribe = function() {
        // Go to payment page with current subject pre-selected
        const url = `/index.html?subject=${subject}&flow=subscribe&utm_source=landing_skip`;
        window.location.href = url;
    };
    
    window.submitTrial = async function() {
        const email = document.getElementById('trial-email').value;
        if (!email || !email.includes('@')) {
            alert('Please enter a valid email address');
            return;
        }
        
        // Get name from URL if available
        const name = CONFIG.urlParams.get('name') || email.split('@')[0];
        
        try {
            // Send to backend
            const res = await fetch('/api/trial/instant-deliver', {
                method: 'POST',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({
                    email: email,
                    name: name,
                    subject: subject,
                    issue_number: CONFIG.issueData.number,
                    landing_version: document.body.getAttribute('data-landing-version') || 'unknown',
                    referrer: document.referrer
                })
            });
            
            const data = await res.json();
            
            if (data.success) {
                document.getElementById('email-capture').style.display = 'none';
                document.getElementById('delivery-success').style.display = 'block';
                
                // Fire conversion pixel if available
                if (window.gtag) {
                    gtag('event', 'trial_signup', {
                        'landing_version': document.body.getAttribute('data-landing-version'),
                        'subject': subject
                    });
                }
            } else {
                alert('Error: ' + data.error);
            }
        } catch (e) {
            console.error('Delivery error:', e);
            alert('Network error. Please try again.');
        }
    };
    
    // AUTO-INJECT ON DOM READY
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', injectMiniIssue);
    } else {
        injectMiniIssue();
    }
    
})();
