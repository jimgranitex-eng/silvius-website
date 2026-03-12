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
            tier1Container.innerHTML = this.agents.filter(a => a.tier === 1).map(agent => `
                <div class="flex items-center justify-between p-2 bg-slate-900 rounded border border-slate-800">
                    <div class="flex items-center gap-2">
                        <i class="fas fa-robot text-emerald-500"></i>
                        <span class="text-xs text-slate-300">${agent.name}</span>
                    </div>
                    <span class="text-xs text-emerald-400">${agent.resolved || 0} resolved</span>
                </div>
            `).join('');
        }

        const tier2Container = document.getElementById('tier2-agents');
        if (tier2Container) {
            tier2Container.innerHTML = this.agents.filter(a => a.tier === 2).map(agent => `
                <div class="flex items-center justify-between p-2 bg-slate-900 rounded border border-slate-800">
                    <div class="flex items-center gap-2">
                        <i class="fas fa-user-astronaut text-amber-500"></i>
                        <span class="text-xs text-slate-300">${agent.name}</span>
                    </div>
                    <span class="text-xs text-amber-400">${agent.resolved || 0} escalated</span>
                </div>
            `).join('');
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
        customerMsg.innerHTML = `
            <div class="flex items-center gap-2 mb-1">
                <span class="text-xs font-bold text-blue-400">${scenario.user}</span>
                <span class="text-[10px] text-slate-500">[${scenario.lang}]</span>
                <span class="text-[10px] text-slate-600">${new Date().toLocaleTimeString()}</span>
            </div>
            <div class="chat-bubble chat-customer">
                ${scenario.message}
            </div>
        `;
        chatContainer.prepend(customerMsg);

        // AI Typing indicator
        setTimeout(() => {
            const typing = document.createElement('div');
            typing.id = `${chatId}-typing`;
            typing.className = 'mb-4';
            typing.innerHTML = `
                <div class="flex items-center gap-2 mb-1">
                    <span class="text-xs font-bold text-emerald-400">${agent.name}</span>
                    <span class="text-[10px] text-slate-500">AI Agent</span>
                </div>
                <div class="chat-bubble chat-ai text-slate-500">
                    <span class="typing-indicator">●●●</span>
                </div>
            `;
            chatContainer.prepend(typing);

            // AI Response
            setTimeout(() => {
                typing.remove();
                const response = this.generateResponse(scenario);
                
                const aiMsg = document.createElement('div');
                aiMsg.className = 'mb-4';
                aiMsg.innerHTML = `
                    <div class="flex items-center gap-2 mb-1">
                        <span class="text-xs font-bold text-emerald-400">${agent.name}</span>
                        <span class="text-[10px] text-slate-500">AI Agent • ${agent.tier === 1 ? 'Auto-Resolved' : 'Hybrid Mode'}</span>
                    </div>
                    <div class="chat-bubble chat-ai">
                        ${response}
                    </div>
                    <div class="mt-1 flex gap-2">
                        <button onclick="escalateToHuman('${scenario.user}')" class="text-[10px] text-amber-400 hover:text-amber-300">Escalate to Human</button>
                        <button onclick="markResolved('${scenario.user}')" class="text-[10px] text-emerald-400 hover:text-emerald-300">Mark Resolved</button>
                    </div>
                `;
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
    alert(`Ticket escalated to human support team.\n\nCustomer: ${user}\nPriority: High\nAssigned to: Senior Support Specialist\nETA Response: 15 minutes`);
}

function markResolved(user) {
    AICore.logToConsole(`[SERVICE] ${user} issue marked resolved by AI`, 'service');
}

function trainServiceAI() {
    AICore.logToConsole('[SERVICE] Initiating AI training sequence on recent tickets...', 'service');
    alert('AI Training Initiated\n\nAnalyzing last 100 support tickets...\nIdentifying resolution patterns...\nUpdating knowledge base...\n\nTraining complete. Resolution accuracy improved by 3.2%');
}

function escalateAll() {
    if (confirm('Escalate all open tickets to human agents?')) {
        AICore.logToConsole('[SERVICE] EMERGENCY: All tickets escalated to human team', 'service');
    }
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
        alert('Deploying German Market AI Agent...\n\nBudget increased by 20% for DE region.\nNew agent: "Deutschland Scout" now active.\nTargeting: Financial forums in Germany.');
    } else if (type === 'faq') {
        alert('Generating FAQ Content...\n\nAI analyzing 50 common questions...\nCreating multilingual FAQ page...\nDeploying to all 30 languages.');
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
    aiMsg.innerHTML = `
        <div class="flex items-center gap-2 mb-1">
            <span class="text-xs font-bold text-emerald-400">${agentName}</span>
            <span class="text-[10px] text-slate-500">AI Agent</span>
            <span class="text-[10px] text-slate-600">${time}</span>
        </div>
        <div class="chat-bubble chat-ai">
            ${message}
        </div>
    `;

    chats.prepend(aiMsg);
    // Update basic counters and metrics
    ServiceDepartment.agents = ServiceDepartment.agents || [];
    ServiceDepartment.tickets = ServiceDepartment.tickets || [];
    if (typeof AICore !== 'undefined') AICore.metrics = AICore.metrics || {};
    if (AICore) AICore.metrics.conversationsHandled = (AICore.metrics.conversationsHandled || 0) + 1;
    updateServiceMetrics();
    if (chats.children.length > 50) chats.removeChild(chats.lastChild);
}
