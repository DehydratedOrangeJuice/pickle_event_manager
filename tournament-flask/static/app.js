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

// Open/close motion for <details> and fold-away panels. Only the height (and fade)
// is animated, with the Web Animations API, so nothing runs while idle. Without
// JavaScript, or with reduced motion, things still open and close, just instantly.
var motion = (function () {
  var reduce = window.matchMedia ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
  var EASE = 'cubic-bezier(.2,.7,.2,1)';
  function on() { return !(reduce && reduce.matches) && typeof Element.prototype.animate === 'function'; }
  function px(v) { return v + 'px'; }

  // Animate el between two keyframes; done() runs only if it isn't interrupted.
  function run(el, from, to, done) {
    if (el._anim) el._anim.cancel();
    var dist = Math.abs(parseFloat(to.height) - parseFloat(from.height)) || 0;
    el.style.overflow = 'hidden';
    var a = el.animate([from, to], { duration: Math.round(Math.max(160, Math.min(320, 140 + dist * 0.25))), easing: EASE });
    el._anim = a;
    a.onfinish = function () {
      if (el._anim !== a) return;
      el._anim = null; el.style.overflow = '';
      if (done) done();
    };
    a.oncancel = function () { if (el._anim === a) { el._anim = null; el.style.overflow = ''; } };
  }

  // <details>: open or close with a height animation instead of a jump.
  document.addEventListener('click', function (e) {
    var s = e.target.closest('summary');
    if (!s || e.defaultPrevented || e.button !== 0) return;
    var d = s.parentElement;
    if (!d || d.tagName !== 'DETAILS' || d.querySelector('summary') !== s || !on()) return;
    var inner = e.target.closest('a, button, input, select, textarea, label');
    if (inner && s.contains(inner)) return;  // a link or field inside the summary keeps its own click
    e.preventDefault();
    var opening = d.hasAttribute('data-closing') || !d.open;
    var start = d.getBoundingClientRect().height;
    if (d._anim) d._anim.cancel();
    d.removeAttribute('data-closing');
    var end;
    if (opening) {
      d.open = true;
      end = d.getBoundingClientRect().height;
      run(d, { height: px(start) }, { height: px(end) });
    } else {
      d.open = false;
      end = d.getBoundingClientRect().height;
      d.open = true;
      d.setAttribute('data-closing', '');
      run(d, { height: px(start) }, { height: px(end) }, function () {
        d.removeAttribute('data-closing');
        d.open = false;
      });
    }
  });

  // Fold-away panels: measure the open box, then grow it from nothing (or shrink it to nothing).
  var BOX = ['height', 'paddingTop', 'paddingBottom', 'marginTop', 'marginBottom'];
  function box(el) {
    var cs = getComputedStyle(el), k = {};
    k.height = px(el.getBoundingClientRect().height);
    BOX.slice(1).forEach(function (p) { k[p] = cs[p]; });
    k.opacity = 1;
    return k;
  }
  var NONE = { height: '0px', paddingTop: '0px', paddingBottom: '0px', marginTop: '0px', marginBottom: '0px', opacity: 0 };
  function panelShown(el) { return getComputedStyle(el).display !== 'none' && !el.hasAttribute('data-closing'); }
  function panelOpen(el) {
    var mid = el._anim ? box(el) : null;
    if (el._anim) el._anim.cancel();
    el.removeAttribute('data-closing');
    el.classList.remove('shut'); el.classList.add('open');
    if (on()) run(el, mid || NONE, box(el));
  }
  function panelClose(el) {
    var finish = function () { el.removeAttribute('data-closing'); el.classList.remove('open'); el.classList.add('shut'); };
    if (!on()) { finish(); return; }
    var from = box(el);
    el.setAttribute('data-closing', '');
    run(el, from, NONE, finish);
  }
  return { panelOpen: panelOpen, panelClose: panelClose, panelShown: panelShown };
})();

// Fold-away panels: a link to "#id" of a [data-panel] opens it, [data-close] closes its panel.
document.addEventListener('click', function (e) {
  var a = e.target.closest('a[href^="#"]');
  if (!a) return;
  if (a.hasAttribute('data-close')) {
    var open = a.closest('[data-panel]');
    if (open) { e.preventDefault(); motion.panelClose(open); }
    return;
  }
  var el = document.getElementById(a.getAttribute('href').slice(1));
  if (!el || !el.hasAttribute('data-panel')) return;
  e.preventDefault();
  if (motion.panelShown(el)) { motion.panelClose(el); return; }
  motion.panelOpen(el);
  var r = el.getBoundingClientRect();
  if (r.top < 0 || r.top > window.innerHeight - 80) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
  var first = el.querySelector('input:not([type=hidden]), select, textarea');
  if (first) first.focus({ preventScroll: true });
});

// Brackets: "By round" / "Full bracket" switch, round tabs and the swipe hints
// (templates/_bracket.html). The layout itself is CSS on html[data-bv], set in <head>.
var bracketView = (function () {
  var html = document.documentElement;
  var phone = window.matchMedia('(max-width: 767px)');
  function stored() { try { return localStorage.getItem('bracketView'); } catch (e) { return null; } }
  function mode() { return html.getAttribute('data-bv'); }

  function update(car) {
    var track = car.querySelector('[data-track]'), rounds = car.querySelectorAll('[data-round]');
    if (!rounds.length) return;
    var step = rounds.length > 1 ? rounds[1].offsetLeft - rounds[0].offsetLeft : 1;
    var i = Math.round(track.scrollLeft / step);
    if (track.scrollLeft + track.clientWidth >= track.scrollWidth - 4) i = rounds.length - 1;
    i = Math.max(0, Math.min(rounds.length - 1, i));
    var tabs = car.querySelectorAll('[data-tab]');
    tabs.forEach(function (t, k) { t.setAttribute('aria-selected', k === i ? 'true' : 'false'); });
    car.querySelectorAll('[data-dot]').forEach(function (d, k) { d.classList.toggle('on', k === i); });
    var hint = car.querySelector('[data-hint]');
    if (hint) {
      var next = tabs[i + 1] ? tabs[i + 1].firstChild.textContent.trim() : '';
      hint.textContent = 'Round ' + (i + 1) + ' of ' + rounds.length + (next ? ' · swipe for ' + next + ' →' : '');
    }
    var end = track.scrollLeft + track.clientWidth >= track.scrollWidth - 4;
    // By round: the strip is as tall as the round on screen, not the longest round.
    track.style.height = mode() === 'rounds' ? rounds[i].offsetHeight + 12 + 'px' : '';
    var r = car.querySelector('[data-fade="r"]'), l = car.querySelector('[data-fade="l"]');
    if (r) r.style.opacity = end ? 0 : 1;
    if (l) l.style.opacity = track.scrollLeft > 4 ? 1 : 0;
  }

  function go(car, k, smooth) {
    var track = car.querySelector('[data-track]'), round = car.querySelectorAll('[data-round]')[k];
    if (!round) return;
    track.scrollTo({ left: round.offsetLeft - round.parentNode.offsetLeft, behavior: smooth ? 'smooth' : 'auto' });
    update(car);
  }

  // Put every bracket on the page in the right state for the current layout.
  function arrange() {
    var rounds = mode() === 'rounds';
    document.querySelectorAll('[data-car]').forEach(function (car) {
      go(car, rounds ? +car.getAttribute('data-start') || 0 : 0, false);
    });
    // Round robin: finished rounds fold away when stacked; side by side they all show.
    document.querySelectorAll('[data-rr-round]').forEach(function (d) {
      d.open = !rounds || !d.getAttribute('data-done');
    });
  }

  function init() {
    document.querySelectorAll('[data-car]').forEach(function (car) {
      if (car.bvReady) return;
      car.bvReady = true;
      var track = car.querySelector('[data-track]');
      track.addEventListener('scroll', function () { update(car); }, { passive: true });
    });
    arrange();
  }

  function set(v) {
    if (v === mode()) return;
    html.setAttribute('data-bv', v);
    try { localStorage.setItem('bracketView', v); } catch (e) {}
    arrange();
  }

  document.addEventListener('click', function (e) {
    var b = e.target.closest('[data-bv-set]');
    if (b) { set(b.getAttribute('data-bv-set')); return; }
    var t = e.target.closest('[data-tab]');
    if (t) go(t.closest('[data-car]'), +t.getAttribute('data-tab'), true);
  });
  // Turning a tablet or resizing the window follows the screen until a choice is made.
  if (phone.addEventListener) phone.addEventListener('change', function () {
    var s = stored();
    if (s !== 'rounds' && s !== 'full') { html.setAttribute('data-bv', phone.matches ? 'rounds' : 'full'); arrange(); }
  });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
  return { init: init };
})();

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
      bracketView.init();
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
