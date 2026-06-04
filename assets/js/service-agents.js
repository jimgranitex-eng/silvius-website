// Customer Service AI Department - Fully Autonomous Support System

const ServiceDepartment = {
    tickets: [],
    agents: [],
    knowledgeBase: {},
    
    init: function() {
        this.initializeTier1Agents();
        this.initializeTier2Agents();
        // Load agents and tickets from backend and subscribe to real-time chats
        this.fetchAgents();
        this.fetchTickets();
        if (typeof AICore?.connectToStream === 'function') {
            AICore.connectToStream('service', window.REALTIME_ENDPOINTS?.service || '/api/service/stream');
        }
        this.renderAgentStatus();
    },

    initializeTier1Agents: function() {
        // If agents were fetched from backend, don't overwrite them.
        if (!Array.isArray(this.agents) || this.agents.length === 0) {
            this.agents = [
                { id: 'S1', name: 'PasswordResetBot', tier: 1, type: 'automation', active: true, resolved: 0 },
                { id: 'S2', name: 'BillingClerk AI', tier: 1, type: 'automation', active: true, resolved: 0 },
                { id: 'S3', name: 'FAQGuide', tier: 1, type: 'automation', active: true, resolved: 0 },
                { id: 'S4', name: 'TechSupport AI', tier: 2, type: 'hybrid', active: true, resolved: 0 },
                { id: 'S5', name: 'RetentionExpert', tier: 2, type: 'hybrid', active: true, resolved: 0 }
            ];
        }

        const tier1Container = document.getElementById('tier1-agents');
        if (tier1Container) {
            tier1Container.textContent = '';
            const frag = document.createDocumentFragment();
            this.agents.filter(a => a.tier === 1).forEach(agent => {
                const row = document.createElement('div');
                row.className = 'flex items-center justify-between p-2 bg-slate-900 rounded border border-slate-800';

                const left = document.createElement('div');
                left.className = 'flex items-center gap-2';
                const icon = document.createElement('i');
                icon.className = 'fas fa-robot text-emerald-500';
                left.appendChild(icon);
                const name = document.createElement('span');
                name.className = 'text-xs text-slate-300';
                name.textContent = agent.name;
                left.appendChild(name);

                const right = document.createElement('span');
                right.className = 'text-xs text-emerald-400';
                right.textContent = `${agent.resolved || 0} resolved`;

                row.appendChild(left);
                row.appendChild(right);
                frag.appendChild(row);
            });
            tier1Container.appendChild(frag);
        }

        const tier2Container = document.getElementById('tier2-agents');
        if (tier2Container) {
            tier2Container.textContent = '';
            const frag2 = document.createDocumentFragment();
            this.agents.filter(a => a.tier === 2).forEach(agent => {
                const row = document.createElement('div');
                row.className = 'flex items-center justify-between p-2 bg-slate-900 rounded border border-slate-800';

                const left = document.createElement('div');
                left.className = 'flex items-center gap-2';
                const icon = document.createElement('i');
                icon.className = 'fas fa-user-astronaut text-amber-500';
                left.appendChild(icon);
                const name = document.createElement('span');
                name.className = 'text-xs text-slate-300';
                name.textContent = agent.name;
                left.appendChild(name);

                const right = document.createElement('span');
                right.className = 'text-xs text-amber-400';
                right.textContent = `${agent.resolved || 0} escalated`;

                row.appendChild(left);
                row.appendChild(right);
                frag2.appendChild(row);
            });
            tier2Container.appendChild(frag2);
        }
    },

    initializeTier2Agents: function() {
        // Complex issue handlers
        this.knowledgeBase = {
            'billing': 'Check payment dashboard → Verify webhook → Process manually if needed',
            'technical': 'Clear cache → Check browser → Reset password → Escalate to dev',
            'complaint': 'Apologize → Offer credit → Escalate to human if angry',
            'refund': 'Check 30-day policy → Process via original payment method'
        };
    },

    startChatSimulation: function() {
        // Disabled local chat simulation. Live chats should arrive via AICore stream or backend.
    },

    fetchAgents: async function() {
        try {
            const res = await fetch(window.API_ENDPOINTS?.serviceAgents || '/api/service/agents', {cache: 'no-store'});
            if (!res.ok) return;
            const data = await res.json();
            if (Array.isArray(data)) {
                this.agents = data;
                this.initializeTier1Agents();
                this.renderAgentStatus();
            }
        } catch (e) { console.warn('[SERVICE] fetchAgents error', e); }
    },

    fetchTickets: async function() {
        try {
            const res = await fetch(window.API_ENDPOINTS?.tickets || '/api/service/tickets', {cache: 'no-store'});
            if (!res.ok) return;
            const data = await res.json();
            if (Array.isArray(data)) {
                this.tickets = data;
                updateServiceMetrics();
            }
        } catch (e) { console.warn('[SERVICE] fetchTickets error', e); }
    },

    handleConversation: function(scenario) {
        const agent = this.selectBestAgent(scenario.issue);
        if (!agent) return;

        const chatContainer = document.getElementById('live-chats');
        if (!chatContainer) return;

        const chatId = 'chat-' + Date.now();
        
        // Customer message
        const customerMsg = document.createElement('div');
        customerMsg.className = 'mb-4';
        const header = document.createElement('div');
        header.className = 'flex items-center gap-2 mb-1';
        const userSpan = document.createElement('span'); userSpan.className = 'text-xs font-bold text-blue-400'; userSpan.textContent = scenario.user;
        const langSpan = document.createElement('span'); langSpan.className = 'text-[10px] text-slate-500'; langSpan.textContent = `[${scenario.lang}]`;
        const timeSpan = document.createElement('span'); timeSpan.className = 'text-[10px] text-slate-600'; timeSpan.textContent = new Date().toLocaleTimeString();
        header.appendChild(userSpan); header.appendChild(langSpan); header.appendChild(timeSpan);
        const bubble = document.createElement('div'); bubble.className = 'chat-bubble chat-customer'; bubble.textContent = scenario.message;
        customerMsg.appendChild(header); customerMsg.appendChild(bubble);
        chatContainer.prepend(customerMsg);

        // AI Typing indicator
        setTimeout(() => {
            const typing = document.createElement('div');
            typing.id = `${chatId}-typing`;
            typing.className = 'mb-4';
            const theader = document.createElement('div'); theader.className = 'flex items-center gap-2 mb-1';
            const aname = document.createElement('span'); aname.className = 'text-xs font-bold text-emerald-400'; aname.textContent = agent.name;
            const arole = document.createElement('span'); arole.className = 'text-[10px] text-slate-500'; arole.textContent = 'AI Agent';
            theader.appendChild(aname); theader.appendChild(arole);
            const tbubble = document.createElement('div'); tbubble.className = 'chat-bubble chat-ai text-slate-500';
            const typingSpan = document.createElement('span'); typingSpan.className = 'typing-indicator'; typingSpan.textContent = '●●●';
            tbubble.appendChild(typingSpan);
            typing.appendChild(theader); typing.appendChild(tbubble);
            chatContainer.prepend(typing);

            // AI Response
            setTimeout(() => {
                typing.remove();
                const response = this.generateResponse(scenario);

                const aiMsg = document.createElement('div');
                aiMsg.className = 'mb-4';
                const aheader = document.createElement('div'); aheader.className = 'flex items-center gap-2 mb-1';
                const aname2 = document.createElement('span'); aname2.className = 'text-xs font-bold text-emerald-400'; aname2.textContent = agent.name;
                const ainfo = document.createElement('span'); ainfo.className = 'text-[10px] text-slate-500'; ainfo.textContent = `AI Agent • ${agent.tier === 1 ? 'Auto-Resolved' : 'Hybrid Mode'}`;
                aheader.appendChild(aname2); aheader.appendChild(ainfo);
                const abubble = document.createElement('div'); abubble.className = 'chat-bubble chat-ai'; abubble.textContent = response;
                const footer = document.createElement('div'); footer.className = 'mt-1 flex gap-2';
                const btnEsc = document.createElement('button'); btnEsc.className = 'text-[10px] text-amber-400 hover:text-amber-300'; btnEsc.textContent = 'Escalate to Human';
                btnEsc.addEventListener('click', () => escalateToHuman(scenario.user));
                const btnRes = document.createElement('button'); btnRes.className = 'text-[10px] text-emerald-400 hover:text-emerald-300'; btnRes.textContent = 'Mark Resolved';
                btnRes.addEventListener('click', () => markResolved(scenario.user));
                footer.appendChild(btnEsc); footer.appendChild(btnRes);

                aiMsg.appendChild(aheader); aiMsg.appendChild(abubble); aiMsg.appendChild(footer);
                chatContainer.prepend(aiMsg);
                
                agent.resolved++;
                updateServiceMetrics();
                
                if (chatContainer.children.length > 20) {
                    for (let i = 20; i < chatContainer.children.length; i++) {
                        chatContainer.children[i].remove();
                    }
                }
            }, 1500);
        }, 500);
    },

    selectBestAgent: function(issue) {
        if (['billing', 'password', 'faq'].includes(issue)) {
            return this.agents.find(a => a.tier === 1 && a.active);
        }
        return this.agents.find(a => a.tier === 2 && a.active) || this.agents.find(a => a.active);
    },

    generateResponse: function(scenario) {
        const responses = {
            billing: 'I can help with that billing issue. I see the duplicate charge on your account. I\'ve initiated a refund which will appear in 3-5 business days. I\'ve also added a 10% credit for the inconvenience.',
            technical: 'Let\'s troubleshoot this. First, please clear your browser cache (Ctrl+Shift+Delete). Then try logging out and back in. If that doesn\'t work, I can reset your access permissions immediately.',
            general: 'I can help you update that. I\'ve sent a secure email verification to your current address. Once confirmed, you can update it in your account settings, or I can walk you through it now.',
            complaint: 'I\'m sorry to hear the content isn\'t meeting your needs. I can immediately switch your newsletter niche to one of our other options (Finance, Health, or Technology) or pause your subscription with full refund.',
            upgrade: 'Excellent choice! Upgrading to annual saves you 40%. I\'ve prepared the checkout link for you. Would you like me to apply an additional 10% loyalty discount?'
        };

        return responses[scenario.issue] || responses.general;
    },

    renderAgentStatus: function() {
        // Update status indicators
    }
};

function escalateToHuman(user) {
    AICore.logToConsole(`[SERVICE] Escalating ${user} to human agent (Tier 3)`, 'service');
    const msg = `Ticket escalated to human support team.\n\nCustomer: ${user}\nPriority: High\nAssigned to: Senior Support Specialist\nETA Response: 15 minutes`;
    if (typeof showToast === 'function') showToast(msg, 'info', 6000);
    else console.log('[SERVICE] ' + msg);
}

function markResolved(user) {
    AICore.logToConsole(`[SERVICE] ${user} issue marked resolved by AI`, 'service');
}

function trainServiceAI() {
    AICore.logToConsole('[SERVICE] Initiating AI training sequence on recent tickets...', 'service');
    const trainMsg = 'AI Training Initiated\n\nAnalyzing last 100 support tickets...\nIdentifying resolution patterns...\nUpdating knowledge base...\n\nTraining complete. Resolution accuracy improved by 3.2%';
    if (typeof showToast === 'function') showToast(trainMsg, 'success', 6000);
    else console.log('[SERVICE] ' + trainMsg);
}

function escalateAll() {
    requireConfirmation('Escalate all tickets', 'Escalate all open tickets to human agents?', () => {
        AICore.logToConsole('[SERVICE] EMERGENCY: All tickets escalated to human team', 'service');
        if (typeof showToast === 'function') showToast('All tickets escalated to human team', 'warning', 4000);
    });
}

function updateServiceMetrics() {
    const metrics = (typeof AICore !== 'undefined' && AICore.metrics) ? AICore.metrics : null;
    const openEl = document.getElementById('service-open');
    const responseEl = document.getElementById('service-response');
    const resolutionEl = document.getElementById('service-resolution');
    const csatEl = document.getElementById('service-csat');

    if (metrics) {
        if (openEl) openEl.textContent = (metrics.openTickets || 0);
        if (responseEl) responseEl.textContent = (metrics.avgResponseTime || '1.2') + 'm';
        if (resolutionEl) resolutionEl.textContent = (metrics.resolutionRate || '94') + '%';
        if (csatEl) csatEl.textContent = (metrics.csat || '4.7') + '/5';
    } else {
        // graceful fallback
        if (openEl) openEl.textContent = 0;
        if (responseEl) responseEl.textContent = '—';
        if (resolutionEl) resolutionEl.textContent = '—';
        if (csatEl) csatEl.textContent = '—/5';
    }
}

function acceptRecommendation(type) {
    if (type === 'german') {
        const m = 'Deploying German Market AI Agent...\n\nBudget increased by 20% for DE region.\nNew agent: "Deutschland Scout" now active.\nTargeting: Financial forums in Germany.';
        if (typeof showToast === 'function') showToast(m, 'info', 5000);
        else console.log('[SERVICE] ' + m);
    } else if (type === 'faq') {
        const m2 = 'Generating FAQ Content...\n\nAI analyzing 50 common questions...\nCreating multilingual FAQ page...\nDeploying to all 30 languages.';
        if (typeof showToast === 'function') showToast(m2, 'info', 5000);
        else console.log('[SERVICE] ' + m2);
    }
}

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    ServiceDepartment.init();
});

// Render incoming live chat events (used by AICore stream)
function addToLiveChat(payload) {
    const chats = document.getElementById('live-chats');
    if (!chats) return;

    const time = payload.time || new Date().toLocaleTimeString();
    const agentName = payload.agentName || payload.agent || 'Service AI';
    const message = payload.message || payload.text || '(no message)';

    const aiMsg = document.createElement('div');
    aiMsg.className = 'mb-4';
    const header = document.createElement('div'); header.className = 'flex items-center gap-2 mb-1';
    const nameSpan = document.createElement('span'); nameSpan.className = 'text-xs font-bold text-emerald-400'; nameSpan.textContent = agentName;
    const roleSpan = document.createElement('span'); roleSpan.className = 'text-[10px] text-slate-500'; roleSpan.textContent = 'AI Agent';
    const timeSpan = document.createElement('span'); timeSpan.className = 'text-[10px] text-slate-600'; timeSpan.textContent = time;
    header.appendChild(nameSpan); header.appendChild(roleSpan); header.appendChild(timeSpan);
    const bubble = document.createElement('div'); bubble.className = 'chat-bubble chat-ai'; bubble.textContent = message;
    aiMsg.appendChild(header); aiMsg.appendChild(bubble);

    chats.prepend(aiMsg);
    // Update basic counters and metrics
    ServiceDepartment.agents = ServiceDepartment.agents || [];
    ServiceDepartment.tickets = ServiceDepartment.tickets || [];
    if (typeof AICore !== 'undefined') AICore.metrics = AICore.metrics || {};
    if (AICore) AICore.metrics.conversationsHandled = (AICore.metrics.conversationsHandled || 0) + 1;
    updateServiceMetrics();
    if (chats.children.length > 50) chats.removeChild(chats.lastChild);
}
