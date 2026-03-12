// dashboard.js — safe initializer and guards for missing backend during development
(function(){
    // Ensure global endpoints exist
    if (!window.REALTIME_ENDPOINTS) window.REALTIME_ENDPOINTS = {};
    if (!window.API_ENDPOINTS) window.API_ENDPOINTS = {};

    function safeInit() {
        // Attempt to connect streams via AICore if available
        try {
            if (typeof AICore !== 'undefined' && typeof AICore.connectToStream === 'function') {
                if (window.REALTIME_ENDPOINTS.marketing) AICore.connectToStream('marketing', window.REALTIME_ENDPOINTS.marketing);
                if (window.REALTIME_ENDPOINTS.service) AICore.connectToStream('service', window.REALTIME_ENDPOINTS.service);
            }
        } catch (e) {
            console.warn('[DASHBOARD] AICore connect error', e);
        }

        // Trigger fetch calls if the modules provide them
        try { if (typeof MarketingDepartment !== 'undefined' && typeof MarketingDepartment.fetchCampaigns === 'function') MarketingDepartment.fetchCampaigns(); } catch(e){}
        try { if (typeof ServiceDepartment !== 'undefined' && typeof ServiceDepartment.fetchAgents === 'function') ServiceDepartment.fetchAgents(); } catch(e){}
        try { if (typeof ServiceDepartment !== 'undefined' && typeof ServiceDepartment.fetchTickets === 'function') ServiceDepartment.fetchTickets(); } catch(e){}

        // Basic UI sanity: ensure all required DOM containers exist
        ['marketing-agents-table','acquisition-stream','live-chats','console-logs'].forEach(id=>{ if(!document.getElementById(id)){ console.debug('[DASHBOARD] missing DOM id:', id); } });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', safeInit); else safeInit();
})();
