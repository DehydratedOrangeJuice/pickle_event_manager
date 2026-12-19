// Small enhancements, no framework. Every page works without this file.

// Dark mode toggle: remembers the choice; otherwise follows the phone/PC setting.
document.addEventListener('click', function (e) {
  if (!e.target.closest('[data-theme-toggle]')) return;
  var dark = document.documentElement.classList.toggle('dark');
  try { localStorage.setItem('theme', dark ? 'dark' : 'light'); } catch (err) {}
});

// Back-to-top button: appears once the page header has scrolled out of view.
(function () {
  var btn = document.querySelector('[data-back-to-top]');
  var header = document.querySelector('body > header');
  if (!btn || !header || !('IntersectionObserver' in window)) return;
  new IntersectionObserver(function (entries) {
    var show = !entries[0].isIntersecting;
    btn.classList.toggle('opacity-0', !show);
    btn.classList.toggle('pointer-events-none', !show);
    btn.tabIndex = show ? 0 : -1;
  }).observe(header);
  btn.addEventListener('click', function () {
    var reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' });
  });
})();

// "+ Add another contact" on the event form: one more contact box (up to 6).
document.addEventListener('click', function (e) {
  var btn = e.target.closest('[data-add-contact]');
  if (!btn) return;
  var list = btn.closest('[data-contacts]').querySelector('[data-contact-list]');
  var boxes = list.querySelectorAll('input');
  if (boxes.length >= 6) { btn.hidden = true; return; }
  var box = boxes[boxes.length - 1].cloneNode(false);
  box.value = ''; box.required = false;
  list.appendChild(box); box.focus();
  if (boxes.length + 1 >= 6) btn.hidden = true;
});

// Payment mode on the new-event form: the QR upload only applies to bank transfer.
document.addEventListener('change', function (e) {
  if (e.target.name !== 'payment_mode') return;
  var form = e.target.form, qr = form && form.querySelector('[data-qr-field]');
  if (qr) qr.hidden = e.target.value !== 'bank_transfer';
});

// Fold-away panels: a link to "#id" of a [data-panel] opens it, [data-close] closes its panel.
document.addEventListener('click', function (e) {
  var a = e.target.closest('a[href^="#"]');
  if (!a) return;
  if (a.hasAttribute('data-close')) {
    var open = a.closest('[data-panel]');
    if (open) { e.preventDefault(); open.classList.remove('open'); }
    return;
  }
  var el = document.getElementById(a.getAttribute('href').slice(1));
  if (!el || !el.hasAttribute('data-panel')) return;
  e.preventDefault();
  var show = !el.classList.contains('open');
  el.classList.toggle('open', show);
  if (show) {
    var r = el.getBoundingClientRect();
    if (r.top < 0 || r.top > window.innerHeight - 80) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
    var first = el.querySelector('input:not([type=hidden]), select, textarea');
    if (first) first.focus({ preventScroll: true });
  }
});

// In-place updates for pages marked data-swap-root: tab links (a[data-swap]) and
// forms load the next page in the background and swap only the page content,
// so the page doesn't flash or jump back to the top.
(function () {
  var busy = false;

  function root() { return document.querySelector('[data-swap-root]'); }

  function swap(html, url, push) {
    var doc = new DOMParser().parseFromString(html, 'text/html');
    // Swap all of <main>, so flash messages ("Saved.") come along too.
    var next = doc.querySelector('[data-swap-root]') && doc.getElementById('main');
    var cur = root() && document.getElementById('main');
    if (!next || !cur) { window.location.href = url; return; }
    var y = window.scrollY;
    var apply = function () {
      cur.replaceWith(next);
      document.title = doc.title;
      window.scrollTo(0, y);
    };
    if (push) history.pushState({ swap: true }, '', url);
    else history.replaceState({ swap: true }, '', url);
    if (document.startViewTransition) document.startViewTransition(apply);
    else apply();
  }

  function load(url, opts, push) {
    if (busy) return;
    busy = true;
    var cur = root();
    cur.setAttribute('aria-busy', 'true');
    fetch(url, Object.assign({ credentials: 'same-origin', headers: { 'X-Requested-With': 'fetch' } }, opts))
      .then(function (res) {
        return res.text().then(function (html) {
          var ct = res.headers.get('content-type') || '';
          if (!res.ok || ct.indexOf('text/html') < 0) {
            // Errors, logins and downloads: show them the normal way.
            document.open(); document.write(html); document.close();
            return;
          }
          swap(html, res.url.split('#')[0], push);
        });
      })
      .catch(function () { window.location.href = url; })
      .finally(function () { busy = false; var r = root(); if (r) r.removeAttribute('aria-busy'); });
  }

  document.addEventListener('click', function (e) {
    var a = e.target.closest('a[data-swap]');
    if (!a || !root() || e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
    e.preventDefault();
    load(a.href, {}, true);
  });

  document.addEventListener('submit', function (e) {
    var form = e.target;
    if (!root() || !root().contains(form) || form.hasAttribute('data-no-swap')) return;
    // Read the attributes: form.action would return a field named "action" instead.
    if ((form.getAttribute('method') || 'get').toLowerCase() !== 'post') return;
    e.preventDefault();
    var url = new URL(form.getAttribute('action') || window.location.href, window.location.href).href;
    load(url, { method: 'POST', body: new FormData(form, e.submitter) }, false);
  });

  window.addEventListener('popstate', function () {
    if (root()) load(window.location.href, {}, false);
  });
})();
