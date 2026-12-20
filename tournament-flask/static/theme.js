// Loaded in <head> without defer, so the theme is set before the page paints and dark mode never flashes white.
(function () {
  var t = null;
  try { t = localStorage.getItem('theme'); } catch (e) {}
  if (t === 'dark' || (!t && window.matchMedia('(prefers-color-scheme: dark)').matches)) {
    document.documentElement.classList.add('dark');
  }
  // Bracket layout ("rounds" or "full"), chosen before paint so it doesn't jump.
  // Phones start on rounds; the View switch remembers a choice (static/app.js).
  var v = null;
  try { v = localStorage.getItem('bracketView'); } catch (e) {}
  if (v !== 'rounds' && v !== 'full') v = window.matchMedia('(max-width: 767px)').matches ? 'rounds' : 'full';
  document.documentElement.setAttribute('data-bv', v);
})();
