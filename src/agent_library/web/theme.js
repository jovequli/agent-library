/* Resolves the appearance before first paint, so it loads without defer (the CSP forbids inline scripts). */
(function (global) {
  'use strict';
  const key='agent-library.theme', root=document.documentElement;
  const system=global.matchMedia('(prefers-color-scheme: dark)');
  let preference;
  try { preference=localStorage.getItem(key); } catch (_) {}
  if (preference!=='light' && preference!=='dark') preference='auto';
  function apply() { root.dataset.theme=preference==='auto' ? (system.matches ? 'dark' : 'light') : preference; }
  function set(value) {
    preference=value==='light' || value==='dark' ? value : 'auto';
    try { if (preference==='auto') localStorage.removeItem(key); else localStorage.setItem(key,preference); } catch (_) {}
    apply();
  }
  system.addEventListener('change',apply);
  apply();
  global.LibraryTheme=Object.freeze({set,preference:()=>preference});
})(window);
