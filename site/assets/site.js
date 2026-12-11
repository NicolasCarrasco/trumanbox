/* trumanbox landing. No dependencies, no network calls. */
(function () {
  'use strict';

  var doc = document, root = doc.documentElement;

  /* syntax tint for shell commands (text content stays identical, so copy is unaffected) */
  var esc = function (t) { return t.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;'); };
  doc.querySelectorAll('.code .pl, .code .ps').forEach(function (el) {
    var first = true;
    el.innerHTML = el.textContent.split(/(\s+|"[^"]*")/).map(function (tok) {
      if (!tok || /^\s+$/.test(tok)) return tok;
      var c = '';
      if (first) { c = 'k'; first = false; }
      else if (tok.charAt(0) === '"') c = 's';
      else if (tok === '\\') c = 'bs';
      else if (/^--?[A-Za-z]/.test(tok)) c = 'f';
      return c ? '<span class="' + c + '">' + esc(tok) + '</span>' : esc(tok);
    }).join('');
  });

  /* theme toggle */
  var tbtn = doc.querySelector('.theme-toggle');
  if (tbtn) tbtn.addEventListener('click', function () {
    var cur = root.getAttribute('data-theme') ||
      (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
    var next = cur === 'light' ? 'dark' : 'light';
    root.setAttribute('data-theme', next);
    try { localStorage.setItem('trumanbox-theme', next); } catch (e) {}
  });

  /* copy buttons */
  doc.querySelectorAll('.copy').forEach(function (b) {
    b.addEventListener('click', function () {
      var pre = b.parentNode.querySelector('pre');
      var text = b.getAttribute('data-copy') || Array.prototype.map.call(pre.querySelectorAll('.pl, .ps'), function (l) { return l.textContent; }).join('\n') || pre.textContent;
      text = text.replace(/\s+$/, '');
      var ok = function () { b.classList.add('done'); setTimeout(function () { b.classList.remove('done'); }, 1600); };
      if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(ok, fallback);
      else fallback();
      function fallback() {
        var ta = doc.createElement('textarea'); ta.value = text; ta.setAttribute('readonly', '');
        ta.style.cssText = 'position:fixed;opacity:0;top:0;left:0'; doc.body.appendChild(ta); ta.select();
        try { doc.execCommand('copy'); ok(); } catch (e) {}
        doc.body.removeChild(ta);
      }
    });
  });

  /* install tabs: Assistant, Terminal, Docker. Every block on the page moves together;
     the choice and the system (Linux / macOS or Windows) are remembered. */
  var blocks = Array.prototype.slice.call(doc.querySelectorAll('[data-itabs]'));
  if (blocks.length) {
    var store = function (k, v) { try { if (v === undefined) return localStorage.getItem(k); localStorage.setItem(k, v); } catch (e) {} return null; };
    var setTab = function (name, focusIn) {
      blocks.forEach(function (bl) {
        var hit = bl.querySelector('[role="tab"][data-tab="' + name + '"]:not([aria-disabled="true"])');
        if (!hit) return;
        bl.querySelectorAll('[role="tab"]').forEach(function (o) {
          var on = o === hit, pn = o.getAttribute('aria-controls');
          o.setAttribute('aria-selected', on ? 'true' : 'false');
          o.tabIndex = on ? 0 : -1;
          if (pn) doc.getElementById(pn).hidden = !on;
        });
        if (bl === focusIn) { hit.focus(); if (hit.scrollIntoView) hit.scrollIntoView({ block: 'nearest', inline: 'nearest' }); }
      });
    };
    var setOs = function (os) {
      blocks.forEach(function (bl) {
        bl.setAttribute('data-os', os);
        bl.querySelectorAll('.os-sw button').forEach(function (o) { o.setAttribute('aria-pressed', o.getAttribute('data-os') === os ? 'true' : 'false'); });
      });
    };
    blocks.forEach(function (bl) {
      var tabs = Array.prototype.slice.call(bl.querySelectorAll('[role="tab"]:not([aria-disabled="true"])'));
      tabs.forEach(function (t, i) {
        var name = t.getAttribute('data-tab');
        t.addEventListener('click', function () { setTab(name); store('trumanbox-install-tab', name); });
        t.addEventListener('keydown', function (e) {
          var j = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : -2;
          if (j === -2) return;
          e.preventDefault();
          var n = tabs[(j + tabs.length) % tabs.length].getAttribute('data-tab');
          setTab(n, bl); store('trumanbox-install-tab', n);
        });
      });
      bl.querySelectorAll('.os-sw button').forEach(function (o) {
        o.addEventListener('click', function () { var os = o.getAttribute('data-os'); setOs(os); store('trumanbox-install-os', os); });
      });
    });
    var savedOs = store('trumanbox-install-os');
    setOs(savedOs === 'win' || savedOs === 'unix' ? savedOs : /Windows/.test(navigator.userAgent || '') ? 'win' : 'unix');
    var savedTab = store('trumanbox-install-tab'); if (savedTab) setTab(savedTab);
  }

  /* "Docker, by hand" is collapsed on the install page: links to it open it */
  var diy = doc.getElementById('diy');
  if (diy) {
    var openDiy = function () { if (location.hash === '#diy') diy.open = true; };
    window.addEventListener('hashchange', openDiy); openDiy();
  }

  var reduced = matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* reveal on scroll, once */
  if (!reduced && 'IntersectionObserver' in window) {
    var ro = new IntersectionObserver(function (es) {
      es.forEach(function (e) { if (e.isIntersecting) { e.target.classList.add('in'); ro.unobserve(e.target); } });
    }, { rootMargin: '0px 0px -8% 0px' });
    doc.querySelectorAll('main > section:not(.hero) > .wrap > *').forEach(function (el) { el.classList.add('rv'); ro.observe(el); });
  }

  /* pause the handoff loop when it is off screen */
  var ho = doc.querySelector('.handoff');
  if (ho && 'IntersectionObserver' in window) {
    new IntersectionObserver(function (es) { ho.classList.toggle('paused', !es[0].isIntersecting); }).observe(ho);
  }

  /* ------------------------------------------------------------------
     Hero: the bay. A clock that only runs while the bay is visible
     walks a list of steps. Every step only adds classes, shows terminal
     lines or moves cursors; CSS does the drawing.
     ------------------------------------------------------------------ */
  var bay = doc.querySelector('.bay');
  if (!bay) return;

  var body = bay.querySelector('.term-body');
  var lines = {}, curs = {};
  bay.querySelectorAll('.ln[data-l]').forEach(function (l) { lines[l.getAttribute('data-l')] = l; });
  bay.querySelectorAll('.cur[data-c]').forEach(function (c) { curs[c.getAttribute('data-c')] = c; });

  /* cursor targets: [x%, y%] of the box screen, or a selector inside that screen */
  var HOME = { ads: [62, 80], you: [97, 97], work: [72, 74], qa: [28, 42] };
  var TYPE = 1300, LOOP = 17200 + TYPE, STILL_AT = 9300;
  var STEPS = [
    { t: 500,   l: ['1'],  c: { work: '.mrow.hit' } },
    { t: 1400,  l: ['1r'], k: 's-row', click: 'work' },
    { t: 2100,  k: 's-tab', c: { work: '.doc .tbl .sk.v' } },
    { t: 2500,  l: ['2'],  c: { qa: '.buy' } },
    { t: 3400,  l: ['2r'], k: 's-buy', click: 'qa' },
    { t: 4000,  l: ['3'],  c: { ads: '.side .sk:nth-child(3)' } },
    { t: 4900,  l: ['3r'], k: 's-login s-need', click: 'ads' },
    { t: 5700,  l: ['4', '4r'], k: 's-wait', c: { work: '.doc .tbl .sk.v:last-child', qa: '.form .in' } },
    { t: 6500,  k: 's-sum', click: 'work' },
    { t: 7300,  l: ['5'],  k: 's-human', c: { you: '.code-f' } },
    { t: 8300,  k: 's-focus d1', click: 'you' },
    { t: 8480,  k: 'd2' }, { t: 8660, k: 'd3' }, { t: 8840, k: 'd4' }, { t: 9020, k: 'd5' }, { t: 9200, k: 'd6' },
    { t: 9600,  c: { you: '.go', qa: '.shot' } },
    { t: 10400, k: 's-press', click: 'you' },
    { t: 10900, l: ['5r'], k: 's-back s-resume', c: { you: [99, 30], ads: '.chart' } },
    { t: 11900, l: ['6'],  k: 's-end', c: { ads: '.trow.target .tog' } },
    { t: 12900, l: ['6r'], k: 's-paused', click: 'ads' },
    { t: 13700, l: ['7'],  k: 's-done s-end', c: { ads: '.kpi:nth-child(2)', work: '.doc .sk' } }
  ];

  STEPS.forEach(function (s) { s.t += TYPE; });
  var ty = bay.querySelector('.ty'), tyText = ty ? ty.textContent : '';
  function type(n) { if (ty) ty.textContent = n >= tyText.length ? tyText : tyText.slice(0, n); }

  function place(name, to) {
    var c = curs[name]; if (!c) return;
    if (typeof to === 'string') {
      var scr = c.parentNode, el = scr.querySelector(to); if (!el) return;
      var s = scr.getBoundingClientRect(), e = el.getBoundingClientRect();
      if (!s.width || !s.height) return;
      to = [(e.left + e.width * 0.62 - s.left) / s.width * 100, (e.top + e.height * 0.55 - s.top) / s.height * 100];
    }
    c.style.setProperty('--x', to[0].toFixed(2)); c.style.setProperty('--y', to[1].toFixed(2));
  }
  function reset() {
    bay.className = bay.className.split(/\s+/).filter(function (k) { return !/^(s-|d\d)/.test(k); }).join(' ');
    Object.keys(lines).forEach(function (k) { lines[k].classList.remove('on'); });
    Object.keys(HOME).forEach(function (k) { place(k, HOME[k]); });
    bay.classList.remove('typed'); type(0);
    body.scrollTop = 0;
  }
  function run(s, quiet) {
    if (s.k) s.k.split(' ').forEach(function (k) { bay.classList.add(k); });
    if (s.l) s.l.forEach(function (k) { if (lines[k]) lines[k].classList.add('on'); });
    if (s.c) Object.keys(s.c).forEach(function (k) { place(k, s.c[k]); });
    if (s.click && !quiet) {
      var c = curs[s.click];
      if (c) { c.classList.remove('click'); void c.offsetWidth; c.classList.add('click'); }
    }
    body.scrollTop = body.scrollHeight;
  }

  /* a still frame: the handoff moment. Used for reduced motion and as a poster. */
  function still() {
    bay.classList.add('still');
    reset();
    type(1e9);
    STEPS.forEach(function (s) { if (s.t - TYPE <= STILL_AT) run(s, true); });
    body.scrollTop = body.scrollHeight;
  }

  /* ?still (or ?still=<ms>) freezes the bay on one frame: handy for thumbnails. */
  var q = /[?&]still(?:=(\d+))?/.exec(location.search);
  if (q && q[1]) STILL_AT = +q[1];
  if (reduced || q) { still(); return; }

  var clock = 0, last = 0, idx = 0, visible = false, raf = 0, fading = false;
  reset();
  function frame(now) {
    raf = 0;
    if (!visible) return;
    if (last) clock += Math.min(now - last, 120);
    last = now;
    if (clock < TYPE) type(Math.floor(clock / (TYPE - 200) * tyText.length));
    else if (!bay.classList.contains('typed')) { type(1e9); bay.classList.add('typed'); }
    while (idx < STEPS.length && STEPS[idx].t <= clock) run(STEPS[idx++]);
    if (clock >= LOOP - 450 && !fading) { fading = true; bay.classList.add('fade'); }
    if (clock >= LOOP) { clock = 0; idx = 0; fading = false; reset(); bay.classList.remove('fade'); }
    raf = requestAnimationFrame(frame);
  }
  function setVisible(v) {
    visible = v && !doc.hidden;
    bay.classList.toggle('paused', !visible);
    last = 0;
    if (visible && !raf) raf = requestAnimationFrame(frame);
  }
  var onScreen = true;
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(function (es) { onScreen = es[0].isIntersecting; setVisible(onScreen); }, { threshold: 0.12 }).observe(bay);
  } else setVisible(true);
  doc.addEventListener('visibilitychange', function () { setVisible(onScreen); });
})();
