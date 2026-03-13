// assets/js/safe-dom.js
// Lightweight safe DOM helpers for the admin UI. Attaches to `window` so
// existing inline scripts can call these without module loading changes.
(function () {
    function appendSovereignLog(containerId, message, type = 'info') {
        const container = document.getElementById(containerId);
        if (!container) return;
        const entry = document.createElement('div');
        const colors = {
            info: 'text-blue-400',
            success: 'text-emerald-400',
            error: 'text-red-500',
            yield: 'text-purple-400'
        };
        entry.className = `font-mono text-[10px] mb-1 ${colors[type] || colors.info}`;
        entry.textContent = `> [${new Date().toLocaleTimeString()}] ${message}`;
        container.appendChild(entry);
        container.scrollTop = container.scrollHeight;
    }

    function safeUpdateText(id, text) {
        const el = document.getElementById(id);
        if (el) el.textContent = text;
    }

    function renderTableMessage(tableBodyId, message, extraClass) {
        const body = document.getElementById(tableBodyId);
        if (!body) return;
        body.textContent = '';
        const tr = document.createElement('tr');
        const td = document.createElement('td');
        td.colSpan = 3;
        td.className = (extraClass || 'text-center p-4 text-gray-500');
        td.textContent = message;
        tr.appendChild(td);
        body.appendChild(tr);
    }

    // Expose helpers globally
    window.appendSovereignLog = appendSovereignLog;
    window.safeUpdateText = safeUpdateText;
    window.renderTableMessage = renderTableMessage;
})();
