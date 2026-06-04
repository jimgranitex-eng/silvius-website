// Lightweight global toast utility
(function(){
  function ensureContainer(){
    let c = document.getElementById('global-toast-container');
    if(!c){
      c = document.createElement('div');
      c.id = 'global-toast-container';
      c.style.position = 'fixed';
      c.style.right = '16px';
      c.style.top = '16px';
      c.style.zIndex = 99999;
      c.style.display = 'flex';
      c.style.flexDirection = 'column';
      c.style.gap = '8px';
      document.body.appendChild(c);
    }
    return c;
  }

  window.showToast = function(message, type='info', duration=4000){
    try{
      const cont = ensureContainer();
      const t = document.createElement('div');
      t.className = 'global-toast-message';
      t.style.minWidth = '220px';
      t.style.maxWidth = '420px';
      t.style.padding = '10px 14px';
      t.style.borderRadius = '8px';
      t.style.boxShadow = '0 6px 18px rgba(0,0,0,0.35)';
      t.style.color = '#fff';
      t.style.fontFamily = 'Segoe UI, Roboto, system-ui, sans-serif';
      t.style.fontSize = '13px';
      t.style.lineHeight = '1.2';
      t.style.opacity = '0';
      t.style.transform = 'translateY(-8px)';
      t.style.transition = 'opacity 220ms ease, transform 220ms ease';

      const bg = (type === 'error') ? '#ef4444' : (type === 'warning' ? '#f59e0b' : (type === 'success' ? '#10b981' : '#3b82f6'));
      t.style.background = bg;
      t.textContent = String(message || '');

      cont.appendChild(t);
      requestAnimationFrame(()=>{ t.style.opacity = '1'; t.style.transform = 'translateY(0)'; });

      const hide = () => {
        t.style.opacity = '0'; t.style.transform = 'translateY(-8px)';
        setTimeout(()=>{ try{ t.remove(); }catch(e){} }, 260);
      };

      if(duration > 0){ setTimeout(hide, duration); }
      t.addEventListener('click', hide);
      return t;
    }catch(e){ console.warn('showToast failed', e); }
  };
})();
