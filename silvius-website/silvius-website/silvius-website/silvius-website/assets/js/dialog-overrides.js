// Non-blocking dialog overrides to avoid blocking prompts/alerts in production
(function(){
  try{
    // Safe alert replacement: prefers showToast if available
    window._native_alert = window.alert.bind(window);
    window.alert = function(msg){
      try{
        if(typeof window.showToast === 'function'){
          window.showToast(String(msg||''), '', 4000);
        } else {
          console.log('ALERT:', msg);
        }
      }catch(e){ console.log('ALERT fallback:', msg); }
    };

    // Suppress prompt usage: return null and log
    window._native_prompt = window.prompt ? window.prompt.bind(window) : null;
    window.prompt = function(){
      console.warn('prompt() suppressed in production override; returning null');
      return null;
    };

    // Confirm replacement: non-blocking safe default -> false (do NOT proceed)
    window._native_confirm = window.confirm ? window.confirm.bind(window) : null;
    window.confirm = function(msg){
      console.warn('confirm() replaced by non-blocking default (false) to prevent accidental destructive actions:', msg);
      // If requireConfirmation exists (async), use it but default to false synchronously
      if(typeof window.requireConfirmation === 'function'){
        try{ window.requireConfirmation(String(msg||'Confirm?')); }catch(e){}
      }
      return false;
    };
  }catch(e){ console.warn('dialog override init failed', e); }
})();
