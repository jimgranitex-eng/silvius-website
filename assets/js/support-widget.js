/* Silvius Support Mini-Bot Widget — 90% auto-handle
 * Plug-and-play: include on any page: <script src="/assets/js/support-widget.js" data-api="/api"></script>
 * Inspired by ConvoStack/convostack (embeddable widget) + irfanbob26 intents.json (FAQ chips)
 */
(function(){
  const API = (document.currentScript && document.currentScript.dataset.api) || '/api';
  const LS_KEY = 'silvius_support_session';
  let sessionId = localStorage.getItem(LS_KEY) || ('sess_' + Math.random().toString(36).slice(2,9));
  localStorage.setItem(LS_KEY, sessionId);
  let historyLen = 0;

  const style = document.createElement('style');
  style.textContent = `
  #silvius-bubble{position:fixed;bottom:22px;right:22px;width:58px;height:58px;border-radius:50%;background:linear-gradient(135deg,#7c3aed,#06b6d4);color:#fff;border:none;cursor:pointer;box-shadow:0 8px 24px rgba(0,0,0,.25);font-size:26px;z-index:9999;display:flex;align-items:center;justify-content:center}
  #silvius-panel{position:fixed;bottom:90px;right:22px;width:360px;max-height:560px;background:#0f172a;color:#e2e8f0;border-radius:16px;box-shadow:0 20px 50px rgba(0,0,0,.35);display:none;flex-direction:column;overflow:hidden;z-index:9999;font-family:Inter,system-ui,sans-serif}
  #silvius-panel.open{display:flex}
  #silvius-head{padding:14px 16px;background:#1e293b;border-bottom:1px solid #334155;display:flex;justify-content:space-between;align-items:center}
  #silvius-head b{font-size:14px}
  #silvius-head span{font-size:12px;opacity:.7}
  #silvius-close{background:transparent;border:none;color:#94a3b8;cursor:pointer;font-size:18px;min-width:44px;min-height:44px;padding:10px;display:inline-flex;align-items:center;justify-content:center;margin:-10px -6px -10px 0}
  #silvius-msgs{flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px}
  .sil-bubble{max-width:84%;padding:10px 12px;border-radius:14px;font-size:13px;line-height:1.5}
  .sil-bubble.user{align-self:flex-end;background:#7c3aed;color:#fff;border-bottom-right-radius:4px}
  .sil-bubble.bot{align-self:flex-start;background:#1e293b;border:1px solid #334155;border-bottom-left-radius:4px}
  .sil-bubble.bot a{color:#38bdf8;text-decoration:underline}
  #silvius-chips{padding:8px 14px;display:flex;flex-wrap:wrap;gap:6px;border-top:1px solid #1e293b}
  .sil-chip{font-size:11px;padding:6px 10px;min-height:40px;display:inline-flex;align-items:center;border-radius:999px;background:#1e293b;border:1px solid #475569;color:#cbd5e1;cursor:pointer}
  #silvius-input-row{display:flex;gap:8px;padding:12px;border-top:1px solid #1e293b;background:#0f172a}
  #silvius-input{flex:1;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:999px;padding:10px 14px;font-size:13px;outline:none}
  #silvius-send{background:#7c3aed;border:none;color:#fff;border-radius:999px;padding:10px 16px;cursor:pointer;font-weight:600}
  #silvius-email{width:100%;background:#1e293b;border:1px solid #334155;color:#e2e8f0;border-radius:8px;padding:8px 10px;font-size:12px;margin-bottom:8px}
  `;
  document.head.appendChild(style);

  const bubble = document.createElement('button');
  bubble.id='silvius-bubble';
  bubble.innerHTML='💬';
  bubble.title='Silvius Support — instant answers';
  document.body.appendChild(bubble);

  const panel = document.createElement('div');
  panel.id='silvius-panel';
  panel.innerHTML = `
    <div id="silvius-head"><div><b>Silvius Support</b><br><span>Bot handles 90% instantly · escalates to human in 4h</span></div><button id="silvius-close">✕</button></div>
    <div id="silvius-msgs"></div>
    <div id="silvius-chips">
      <button class="sil-chip" data-q="Where is my newsletter?">Where’s my newsletter?</button>
      <button class="sil-chip" data-q="Unsubscribe">Unsubscribe</button>
      <button class="sil-chip" data-q="Payment failed">Payment failed</button>
      <button class="sil-chip" data-q="Change my topic to AI startups">Change topic</button>
      <button class="sil-chip" data-q="Vault access">Vault access</button>
      <button class="sil-chip" data-q="Refund">Refund</button>
    </div>
    <div style="padding:0 12px"><input id="silvius-email" placeholder="Your email (for personalized help, optional)"/></div>
    <div id="silvius-input-row"><input id="silvius-input" placeholder="Ask anything…"/><button id="silvius-send">Send</button></div>
  `;
  document.body.appendChild(panel);

  const msgs = panel.querySelector('#silvius-msgs');
  const input = panel.querySelector('#silvius-input');
  const emailInput = panel.querySelector('#silvius-email');
  const sendBtn = panel.querySelector('#silvius-send');
  const closeBtn = panel.querySelector('#silvius-close');

  function add(role, text){
    const d=document.createElement('div');
    d.className='sil-bubble '+role;
    d.innerHTML=text.replace(/\n/g,'<br>');
    msgs.appendChild(d);
    msgs.scrollTop=msgs.scrollHeight;
  }

  function showTyping(){
    const d=document.createElement('div');
    d.className='sil-bubble bot';
    d.id='typing';
    d.textContent='…';
    msgs.appendChild(d);
    msgs.scrollTop=msgs.scrollHeight;
    return d;
  }

  async function send(q){
    const text = (q||input.value).trim();
    if(!text) return;
    add('user', text);
    input.value='';
    const typing=showTyping();
    historyLen++;
    try{
      const r=await fetch(API+'/support/chat', {
        method:'POST',
        headers:{'Content-Type':'application/json','X-Session-Id':sessionId},
        body: JSON.stringify({message:text, email: emailInput.value.trim(), session_id: sessionId, history_len: historyLen})
      });
      const j=await r.json();
      typing.remove();
      if(j.ok){
        let meta = j.auto_resolved ? ' ✓ auto-resolved' : (j.escalated ? ' ⚑ escalated to human (4h)' : '');
        add('bot', j.answer + `<br><span style="opacity:.6;font-size:11px">[${j.intent||'general'} · ${j.confidence} · ${j.category}]${meta} · ticket #${j.ticket_id}</span>`);
      } else {
        add('bot', 'Sorry — '+ (j.error||'try again shortly.') + ' You can also email hello@silvius.world');
      }
    }catch(e){
      typing.remove();
      add('bot','Network error — please try again or email hello@silvius.world');
    }
  }

  bubble.onclick=()=>{ panel.classList.toggle('open'); if(panel.classList.contains('open') && msgs.children.length===0){ add('bot','Hi! I’m <b>Silvius Bot</b> — I handle 90% of questions instantly.<br>Try a chip below or type your question.'); }};
  closeBtn.onclick=()=> panel.classList.remove('open');
  sendBtn.onclick=()=> send();
  input.onkeydown=e=>{ if(e.key==='Enter') send(); };
  panel.querySelectorAll('.sil-chip').forEach(c=> c.onclick=()=> send(c.dataset.q));
})();
