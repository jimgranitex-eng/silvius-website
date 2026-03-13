// AI Core System - Central Orchestrator
const AICore = {
    departments: {
        marketing: { agents: [], active: true },
        service: { agents: [], active: true },
        finance: { agents: [], active: true },
        content: { agents: [], active: true }
    },
    
    metrics: {
        leadsToday: 0,
        conversationsHandled: 0,
        revenueToday: 0
    },

    init: function() {
        console.log('[AI CORE] Initializing Newsletter Empire OS...');
        this.initializeAgents();
        this.startAutonomousOperations();
        this.beginMetricsTracking();
    },

    initializeAgents: function() {
        // Marketing Department
        this.departments.marketing.agents = [
            { id: 'M1', name: 'Reddit Scout', type: 'social', status: 'active', leads: 0 },
            { id: 'M2', name: 'Forum Hunter', type: 'forum', status: 'active', leads: 0 },
            { id: 'M3', name: 'SEO Optimizer', type: 'seo', status: 'active', leads: 0 },
            { id: 'M4', name: 'Ad Creative AI', type: 'creative', status: 'idle', leads: 0 },
            { id: 'M5', name: 'Email Outreach', type: 'email', status: 'active', leads: 0 },
            { id: 'M6', name: 'Partnership Bot', type: 'partnership', status: 'active', leads: 0 }
        ];

        // Service Department
        this.departments.service.agents = [
            { id: 'S1', name: 'Tier 1 Support', type: 'automated', tier: 1, chats: 0 },
            { id: 'S2', name: 'Billing Assistant', type: 'automated', tier: 1, chats: 0 },
            { id: 'S3', name: 'Technical Guru', type: 'hybrid', tier: 2, chats: 0 },
            { id: 'S4', name: 'Retention Specialist', type: 'hybrid', tier: 2, chats: 0 },
            { id: 'S5', name: 'Complaint Handler', type: 'human', tier: 3, chats: 0 }
        ];

        this.renderAgentLists();
    },

    executeCommand: function(command) {
        console.log(`[AI CORE] Executing: ${command}`);
        
        if (command.includes('marketing') || command.includes('scale')) {
            this.scaleMarketing(command);
        } else if (command.includes('service') || command.includes('support')) {
            this.adjustServiceLevels(command);
        } else if (command.includes('status')) {
            this.reportStatus();
        }
    },

    scaleMarketing: function(command) {
        const increase = command.match(/\d+/) ? parseInt(command.match(/\d+/)[0]) : 20;
        
        // Activate idle agents
        this.departments.marketing.agents.forEach(agent => {
            if (agent.status === 'idle') {
                agent.status = 'active';
                console.log(`[MARKETING] Activated ${agent.name}`);
            }
        });

        this.logToConsole(`Marketing scaled by ${increase}%. All agents now active.`, 'marketing');
    },

    adjustServiceLevels: function(command) {
        this.logToConsole('Service levels adjusted. Tier 1 capacity increased.', 'service');
    },

    reportStatus: function() {
        const totalAgents = Object.values(this.departments).reduce((sum, dept) => sum + dept.agents.length, 0);
        this.logToConsole(`System Status: ${totalAgents} agents online. All departments operational.`, 'system');
    },

    logToConsole: function(message, type) {
        const container = document.getElementById('console-logs');
        if (!container) return;

        const entry = document.createElement('div');
        const time = new Date().toLocaleTimeString();
        const color = type === 'marketing' ? 'text-emerald-500' : type === 'service' ? 'text-blue-500' : 'text-slate-500';
        entry.className = `${color} font-mono text-xs`;

        const timeSpan = document.createElement('span');
        timeSpan.className = 'opacity-50';
        timeSpan.textContent = `[${time}] `;
        entry.appendChild(timeSpan);

        const msgSpan = document.createElement('span');
        msgSpan.textContent = message;
        entry.appendChild(msgSpan);

        container.appendChild(entry);
        container.scrollTop = container.scrollHeight;
    },

    renderAgentLists: function() {
        // Render marketing agents
        const mktList = document.getElementById('marketing-agents-list');
        if (mktList) {
            mktList.textContent = '';
            const frag = document.createDocumentFragment();
            this.departments.marketing.agents.forEach(agent => {
                const row = document.createElement('div');
                row.className = 'flex items-center justify-between p-2 bg-slate-950 rounded border border-slate-800';

                const left = document.createElement('div');
                left.className = 'flex items-center gap-2';
                const dot = document.createElement('span');
                dot.className = `w-2 h-2 rounded-full ${agent.status === 'active' ? 'bg-emerald-500 animate-pulse' : 'bg-slate-600'}`;
                left.appendChild(dot);
                const name = document.createElement('span');
                name.className = 'text-xs text-slate-300';
                name.textContent = agent.name;
                left.appendChild(name);

                const right = document.createElement('span');
                right.className = 'text-[10px] text-slate-500 uppercase';
                right.textContent = agent.type;

                row.appendChild(left);
                row.appendChild(right);
                frag.appendChild(row);
            });
            mktList.appendChild(frag);
        }

        // Render service agents
        const svcList = document.getElementById('service-agents-list');
        if (svcList) {
            svcList.textContent = '';
            const frag2 = document.createDocumentFragment();
            this.departments.service.agents.forEach(agent => {
                const row = document.createElement('div');
                row.className = 'flex items-center justify-between p-2 bg-slate-950 rounded border border-slate-800';

                const left = document.createElement('div');
                left.className = 'flex items-center gap-2';
                const dot = document.createElement('span');
                dot.className = `w-2 h-2 rounded-full ${agent.tier === 1 ? 'bg-emerald-500' : agent.tier === 2 ? 'bg-amber-500' : 'bg-red-500'}`;
                left.appendChild(dot);
                const tier = document.createElement('span');
                tier.className = 'text-xs text-slate-300';
                tier.textContent = `Tier ${agent.tier}`;
                left.appendChild(tier);

                const right = document.createElement('span');
                right.className = 'text-[10px] text-slate-500';
                right.textContent = `${agent.chats} chats`;

                row.appendChild(left);
                row.appendChild(right);
                frag2.appendChild(row);
            });
            svcList.appendChild(frag2);
        }
    },

    startAutonomousOperations: function() {
        // Disabled client-side simulation. Instead connect to real-time
        // data streams (EventSource/SSE) or fallback to polling fetch.
        const marketingEndpoint = window.REALTIME_ENDPOINTS?.marketing || '/api/marketing/stream';
        const serviceEndpoint = window.REALTIME_ENDPOINTS?.service || '/api/service/stream';
        this.connectToStream('marketing', marketingEndpoint);
        this.connectToStream('service', serviceEndpoint);
    },

    connectToStream: function(name, url) {
        // Attempt EventSource (SSE) first
        try {
            if (typeof EventSource !== 'undefined') {
                const es = new EventSource(url);
                es.onmessage = (e) => {
                    try {
                        const data = JSON.parse(e.data);
                        this.handleStreamEvent(name, data);
                    } catch (err) {
                        console.warn('[AI CORE] Invalid stream message', err);
                    }
                };
                es.onerror = (err) => {
                    console.error('[AI CORE] Stream error for', name, err);
                    // fallback to polling
                    if (!this._pollers) this._pollers = {};
                    if (!this._pollers[name]) this._pollers[name] = setInterval(() => this.pollOnce(name, url), 5000);
                };
                this.logToConsole(`Connected to ${name} stream: ${url}`, 'system');
                return;
            }
        } catch (e) {
            console.warn('[AI CORE] EventSource not available', e);
        }

        // Fallback: polling via fetch every 5s
        this.logToConsole(`Using polling for ${name} from ${url}`, 'system');
        if (!this._pollers) this._pollers = {};
        if (this._pollers[name]) clearInterval(this._pollers[name]);
        this._pollers[name] = setInterval(() => this.pollOnce(name, url), 5000);
    },

    pollOnce: async function(name, url) {
        try {
            const res = await fetch(url, {cache: 'no-store'});
            if (!res.ok) return;
            const payload = await res.json();
            this.handleStreamEvent(name, payload);
        } catch (err) {
            console.warn('[AI CORE] Poll error', name, err);
        }
    },

    handleStreamEvent: function(name, data) {
        // Expected shapes:
        // { type: 'acquisition', payload: { agentId, agentName, leads, channel } }
        // { type: 'chat', payload: { agentId, agentName, message } }
        if (!data || !data.type) return;
        if (name === 'marketing' && data.type === 'acquisition') {
            const p = data.payload || {};
            this.metrics.leadsToday = (this.metrics.leadsToday || 0) + (p.leads || 1);
            if (typeof addToAcquisitionStream === 'function') addToAcquisitionStream(p);
            if (typeof updateMarketingMetrics === 'function') updateMarketingMetrics();
            this.logToConsole(`${p.agentName || 'Agent'} acquired ${p.leads || 1} lead(s) via ${p.channel || 'unknown'}`, 'marketing');
        } else if (name === 'service' && data.type === 'chat') {
            const p = data.payload || {};
            this.metrics.conversationsHandled = (this.metrics.conversationsHandled || 0) + 1;
            if (typeof addToLiveChat === 'function') addToLiveChat(p);
            if (typeof updateServiceMetrics === 'function') updateServiceMetrics();
            this.logToConsole(`${p.agentName || 'Service'}: ${p.message || ''}`, 'service');
        } else {
            // generic metrics update
            if (data.metrics) {
                Object.assign(this.metrics, data.metrics);
            }
        }
    },
    // Note: local simulation functions removed. Live events should arrive via streams.

    beginMetricsTracking: function() {
        setInterval(() => {
            const el = document.getElementById('ai-leads-today');
            if (el) el.textContent = this.metrics.leadsToday;
        }, 1000);
    }
};

// Global helper functions
function executeAICommand() {
    const input = document.getElementById('ai-command-input');
    if (!input || !input.value.trim()) return;
    
    AICore.executeCommand(input.value);
    input.value = '';
}

function toggleAIConsole() {
    const console = document.getElementById('ai-console');
    if (console) {
        console.classList.toggle('translate-x-full');
    }
}

function switchDept(dept) {
    // Hide all views
    document.querySelectorAll('.dept-view').forEach(v => v.classList.add('hidden'));
    document.querySelectorAll('.dept-btn').forEach(b => {
        b.classList.remove('bg-emerald-900/30', 'text-emerald-400', 'border', 'border-emerald-700/50');
        b.classList.add('text-slate-400');
    });
    
    // Show selected
    document.getElementById(`dept-${dept}`).classList.remove('hidden');
    const btn = document.querySelector(`[data-dept="${dept}"]`);
    btn.classList.remove('text-slate-400');
    btn.classList.add('bg-emerald-900/30', 'text-emerald-400', 'border', 'border-emerald-700/50');
}

// Initialize on load
document.addEventListener('DOMContentLoaded', () => {
    AICore.init();
});
