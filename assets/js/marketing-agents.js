// Marketing AI Department - Autonomous Customer Acquisition System

const MarketingDepartment = {
    campaigns: [
        { id: 1, name: 'Reddit Value-Add', channel: 'reddit', status: 'active', budget: 0, leads: 0 },
        { id: 2, name: 'Forum Authority', channel: 'forum', status: 'active', budget: 0, leads: 0 },
        { id: 3, name: 'SEO Long-tail', channel: 'seo', status: 'active', budget: 0, leads: 0 },
        { id: 4, name: 'Newsletter Swap', channel: 'partnership', status: 'active', budget: 0, leads: 0 },
        { id: 5, name: 'Twitter Threads', channel: 'social', status: 'paused', budget: 0, leads: 0 },
        { id: 6, name: 'LinkedIn Outreach', channel: 'b2b', status: 'active', budget: 0, leads: 0 },
        { id: 7, name: 'Quora Answers', channel: 'qa', status: 'active', budget: 0, leads: 0 },
        { id: 8, name: 'YouTube Comments', channel: 'video', status: 'active', budget: 0, leads: 0 }
    ],

    strategies: {
        reddit: {
            subreddits: ['personalfinance', 'retirement', 'investing', 'seniors'],
            approach: 'Value-first commenting with subtle mention',
            conversionRate: 0.04
        },
        forum: {
            platforms: ['Bogleheads', 'Early-Retirement.org', 'MrMoneyMustache'],
            approach: 'Establish authority, signature link',
            conversionRate: 0.06
        },
        seo: {
            keywords: ['best newsletter for retirees', 'investment news seniors', 'financial literacy 65+'],
            approach: 'Long-form content ranking',
            conversionRate: 0.03
        }
    },

    init: function() {
        this.renderAgentsTable();
        this.startAcquisitionSimulation();
        this.optimizeCampaigns();
    },

    renderAgentsTable: function() {
        const tbody = document.getElementById('marketing-agents-table');
        if (!tbody) return;

        tbody.innerHTML = this.campaigns.map(campaign => `
            <tr class="border-b border-slate-800 hover:bg-slate-800/50 transition-colors">
                <td class="py-3">
                    <div class="flex items-center gap-2">
                        <i class="fas fa-robot text-emerald-500"></i>
                        <span class="text-white font-medium">${campaign.name}</span>
                    </div>
                </td>
                <td class="py-3 text-slate-400 capitalize">${campaign.channel}</td>
                <td class="py-3">
                    <span class="agent-status ${campaign.status === 'active' ? 'agent-active' : 'agent-idle'}">
                        ${campaign.status === 'active' ? '● Active' : '○ Paused'}
                    </span>
                </td>
                <td class="py-3 text-emerald-400 font-mono" id="leads-${campaign.id}">${campaign.leads}</td>
                <td class="py-3 text-blue-400 font-mono">${(this.strategies[campaign.channel]?.conversionRate * 100 || 2).toFixed(1)}%</td>
                <td class="py-3">
                    <button onclick="toggleCampaign(${campaign.id})" class="text-xs ${campaign.status === 'active' ? 'text-amber-400 hover:text-amber-300' : 'text-emerald-400 hover:text-emerald-300'}">
                        ${campaign.status === 'active' ? 'Pause' : 'Activate'}
                    </button>
                </td>
            </tr>
        `).join('');
    },

    startAcquisitionSimulation: function() {
        setInterval(() => {
            const activeCampaigns = this.campaigns.filter(c => c.status === 'active');
            if (activeCampaigns.length === 0) return;

            const campaign = activeCampaigns[Math.floor(Math.random() * activeCampaigns.length)];
            campaign.leads++;
            
            // Update display
            const leadsCell = document.getElementById(`leads-${campaign.id}`);
            if (leadsCell) {
                leadsCell.textContent = campaign.leads;
                leadsCell.classList.add('text-emerald-300');
                setTimeout(() => leadsCell.classList.remove('text-emerald-300'), 500);
            }

            // Add to stream
            addToAcquisitionStream({
                name: campaign.name,
                channel: campaign.channel,
                lead: this.generateLeadName()
            });

        }, 2000);
    },

    generateLeadName: function() {
        const first = ['John', 'Maria', 'Robert', 'Lisa', 'David', 'Sarah', 'Michael', 'Emma'][Math.floor(Math.random() * 8)];
        const last = ['S', 'M', 'R', 'L', 'D', 'J', 'B', 'W'][Math.floor(Math.random() * 8)] + '.';
        return `${first} ${last}`;
    },

    optimizeCampaigns: function() {
        // AI optimization every 30 seconds
        setInterval(() => {
            this.campaigns.forEach(campaign => {
                if (campaign.leads > 50 && campaign.status === 'active' && Math.random() > 0.7) {
                    AICore.logToConsole(`[MARKETING] ${campaign.name} performing well. Scaling up...`, 'marketing');
                }
            });
        }, 30000);
    },

    scaleCampaign: function(id) {
        const campaign = this.campaigns.find(c => c.id === id);
        if (campaign) {
            AICore.logToConsole(`[MARKETING] Scaling ${campaign.name} to 150% capacity`, 'marketing');
        }
    }
};

function toggleCampaign(id) {
    const campaign = MarketingDepartment.campaigns.find(c => c.id === id);
    if (campaign) {
        campaign.status = campaign.status === 'active' ? 'paused' : 'active';
        MarketingDepartment.renderAgentsTable();
        AICore.logToConsole(`[MARKETING] ${campaign.name} ${campaign.status === 'active' ? 'activated' : 'paused'}`, 'marketing');
    }
}

function deployMarketingAgent() {
    const channels = ['tiktok', 'instagram', 'podcast', 'webinar'];
    const channel = channels[Math.floor(Math.random() * channels.length)];
    AICore.logToConsole(`[MARKETING] Deploying new AI agent for ${channel} channel...`, 'marketing');
    alert(`New Marketing AI Agent deployed!\n\nChannel: ${channel}\nStatus: Training on your content...\nETA: 5 minutes to first lead`);
}

function addToAcquisitionStream(data) {
    const stream = document.getElementById('acquisition-stream');
    if (!stream) return;

    const entry = document.createElement('div');
    entry.className = 'flex items-center justify-between p-3 bg-slate-950 rounded border border-slate-800 animate-pulse';
    entry.innerHTML = `
        <div class="flex items-center gap-3">
            <span class="w-2 h-2 bg-emerald-500 rounded-full"></span>
            <span class="text-sm text-slate-300">New lead from ${data.channel}</span>
        </div>
        <span class="text-xs text-slate-500">${new Date().toLocaleTimeString()}</span>
    `;
    
    stream.prepend(entry);
    if (stream.children.length > 10) stream.lastChild.remove();
    
    setTimeout(() => entry.classList.remove('animate-pulse'), 1000);
}

function updateMarketingMetrics() {
    // Update header metrics
    const totalLeads = MarketingDepartment.campaigns.reduce((sum, c) => sum + c.leads, 0);
    const leadElement = document.getElementById('marketing-leads');
    if (leadElement) leadElement.textContent = totalLeads.toLocaleString();
}

// Initialize
document.addEventListener('DOMContentLoaded', () => {
    MarketingDepartment.init();
});
