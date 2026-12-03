(() => {
  const root = document.documentElement;
  const systemDark = matchMedia('(prefers-color-scheme: dark)');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const themeKey = 'marketplace-theme';
  let preference;

  try { preference = localStorage.getItem(themeKey); } catch {}
  const updateTheme = () => root.classList.toggle('dark', preference ? preference === 'dark' : systemDark.matches);
  updateTheme();

  document.addEventListener('DOMContentLoaded', () => {
    // Navigation, theme, and dismissible server messages.
    const theme = document.querySelector('[data-theme-toggle]');
    const header = document.querySelector('[data-header]');
    const nav = document.querySelector('#site-nav');
    const menu = document.querySelector('[data-nav-toggle]');
    const account = document.querySelector('[data-account]');
    const desktop = matchMedia('(min-width: 768px)');
    const setMenu = (open) => {
      nav.hidden = !desktop.matches && !open;
      menu.setAttribute('aria-expanded', String(open));
      if (!open && account) account.open = false;
    };
    const syncTheme = () => theme.setAttribute('aria-pressed', String(updateTheme()));
    theme.hidden = false;
    syncTheme();
    theme.addEventListener('click', () => {
      preference = root.classList.contains('dark') ? 'light' : 'dark';
      try { localStorage.setItem(themeKey, preference); } catch {}
      syncTheme();
    });
    systemDark.addEventListener('change', syncTheme);
    menu.hidden = false;
    setMenu(false);
    menu.addEventListener('click', () => setMenu(menu.getAttribute('aria-expanded') !== 'true'));
    desktop.addEventListener('change', () => setMenu(false));
    document.addEventListener('click', (event) => {
      if (account && !account.contains(event.target)) account.open = false;
      if (!header.contains(event.target)) setMenu(false);
    });
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      if (account?.open) {
        account.open = false;
        account.querySelector('summary').focus();
      } else if (menu.getAttribute('aria-expanded') === 'true') {
        setMenu(false);
        menu.focus();
      }
    });
    const compactHeader = () => {
      const compact = window.scrollY > 32;
      header.classList.toggle('py-2', compact);
      header.classList.toggle('py-3', !compact);
    };
    compactHeader();
    window.addEventListener('scroll', compactHeader, { passive: true });

    document.querySelectorAll('[data-dismiss]').forEach((button) => {
      button.hidden = false;
      button.addEventListener('click', () => {
        const toast = button.closest('.toast');
        const next = toast.parentElement.querySelector('.toast:not(:focus-within) [data-dismiss]');
        toast.remove();
        (next || document.querySelector('#main')).focus();
      });
    });

    // Enhance content only when it enters view. The HTML remains visible by default.
    const reveal = 'opacity-100 translate-y-0';
    const conceal = 'opacity-0 translate-y-4';
    const observer = !reduced.matches && 'IntersectionObserver' in window
      ? new IntersectionObserver((entries) => {
          entries.filter((entry) => entry.isIntersecting).forEach(({ target }, index) => {
            target.style.transitionDelay = Math.min(index, 4) * 35 + 'ms';
            target.classList.remove(...conceal.split(' '));
            target.classList.add(...reveal.split(' '));
            observer.unobserve(target);
          });
        })
      : null;
    function enhance(scope) {
      scope.querySelectorAll('[data-reveal]').forEach((element) => {
        if (!observer) return;
        element.classList.add(...conceal.split(' '), 'transition-[opacity,transform]', 'motion-reduce:transition-none', 'motion-reduce:opacity-100', 'motion-reduce:translate-y-0');
        element.addEventListener('focusin', () => {
          element.classList.remove(...conceal.split(' '));
          observer.unobserve(element);
        }, { once: true });
        observer.observe(element);
      });
      scope.querySelectorAll('[data-product-image]').forEach((image) => {
        const finish = () => {
          image.parentElement.querySelector('[data-skeleton]').hidden = true;
          if (!image.naturalWidth) image.hidden = true;
        };
        if (image.complete) finish();
        else {
          image.addEventListener('load', finish, { once: true });
          image.addEventListener('error', finish, { once: true });
        }
      });
    }
    enhance(document);

    // Native dialogs preserve keyboard focus and leave the confirmation URL usable without JavaScript.
    document.querySelectorAll('[data-archive-trigger]').forEach((trigger) => {
      const dialog = trigger.nextElementSibling;
      if (typeof dialog.showModal !== 'function') return;
      trigger.addEventListener('click', (event) => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        dialog.showModal();
      });
      dialog.querySelector('[data-archive-cancel]').addEventListener('click', () => dialog.close());
      dialog.addEventListener('close', () => trigger.focus());
    });

    // Update the catalog through the existing GET endpoint while keeping focus in the search field.
    const search = document.querySelector('#catalog-search');
    if (search) {
      const term = search.elements.q;
      const sort = search.elements.sort;
      const results = document.querySelector('#catalog-results');
      const count = document.querySelector('[data-result-count]');
      let timer, request;
      let renderedSort = sort.value;
      const cancel = () => {
        clearTimeout(timer);
        request?.abort();
        results.removeAttribute('aria-busy');
      };
      const refresh = async () => {
        cancel();
        const pending = new AbortController();
        request = pending;
        const url = new URL(search.action);
        url.search = new URLSearchParams(new FormData(search));
        results.setAttribute('aria-busy', 'true');
        try {
          const response = await fetch(url, { signal: pending.signal });
          if (!response.ok) throw new Error('Catalog request failed');
          const page = new DOMParser().parseFromString(await response.text(), 'text/html');
          const fresh = page.querySelector('#catalog-results');
          const freshCount = page.querySelector('[data-result-count]');
          if (pending.signal.aborted || !fresh || !freshCount) return;
          results.replaceChildren(...fresh.children);
          count.textContent = freshCount.textContent;
          renderedSort = sort.value;
          url.hash = location.hash;
          history.replaceState(history.state, '', url);
          enhance(results);
        } catch (error) {
          if (error.name !== 'AbortError') {
            sort.value = renderedSort;
            count.textContent = 'Could not update results. Select Search to try again.';
          }
        } finally {
          if (request === pending) results.removeAttribute('aria-busy');
        }
      };
      const schedule = () => {
        cancel();
        timer = setTimeout(refresh, 650);
      };
      term.addEventListener('input', (event) => { if (!event.isComposing) schedule(); });
      term.addEventListener('compositionend', schedule);
      sort.addEventListener('change', refresh);
      search.addEventListener('submit', cancel);
    }

    // Use the server-rendered amounts for count-up, ranking, and the optional chart.
    const amount = (element) => Number(element.textContent.replace(/[^0-9.-]/g, ''));
    const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
    if (!reduced.matches) document.querySelectorAll('[data-count]').forEach((element) => {
      const value = amount(element);
      if (value <= 0 || !Number.isSafeInteger(Math.round(value * 100))) return;
      const exact = element.textContent;
      const accessible = document.createElement('span');
      accessible.className = 'sr-only';
      accessible.textContent = exact;
      const animated = document.createElement('span');
      animated.setAttribute('aria-hidden', 'true');
      animated.textContent = exact;
      element.replaceChildren(accessible, animated);
      const start = performance.now();
      function frame(now) {
        const progress = Math.min((now - start) / 280, 1);
        animated.textContent = progress < 1 ? money.format(value * (1 - (1 - progress) ** 3)) : exact;
        if (progress < 1) requestAnimationFrame(frame);
      }
      requestAnimationFrame(frame);
    });
    const ranking = document.querySelector('[data-ranked-sales]');
    if (ranking) ranking.append(...Array.from(ranking.children).sort((a, b) => amount(b.querySelector('strong')) - amount(a.querySelector('strong'))));

    const canvas = document.querySelector('[data-sales-chart]');
    if (!canvas) return;
    const totals = new Map(Array.from(document.querySelectorAll('[data-daily-sales] li'), (row) =>
      [row.querySelector('time').dateTime, amount(row.querySelector('strong'))]));
    const day = 86400000;
    const today = Date.parse(canvas.dataset.today + 'T00:00:00Z');
    const dates = Array.from({ length: 31 }, (_, index) => new Date(today - (30 - index) * day).toISOString().slice(0, 10));
    const values = dates.map((date) => totals.get(date) ?? 0);
    const sum = (items) => items.reduce((total, value) => total + value, 0);
    const recent = sum(values.slice(-8, -1));
    const previous = sum(values.slice(-15, -8));
    if (previous > 0 || recent > 0) {
      const delta = document.querySelector('[data-week-delta]');
      const percentage = new Intl.NumberFormat('en-IN', { style: 'percent', signDisplay: 'exceptZero', maximumFractionDigits: 1 });
      delta.textContent = previous > 0
        ? percentage.format((recent - previous) / previous) + ' over the last 7 complete days vs. the prior 7'
        : money.format(recent) + ' over the last 7 complete days, with no revenue in the prior 7';
      delta.hidden = false;
    }
    if (typeof window.Chart !== 'function') return;
    const label = new Intl.DateTimeFormat('en-IN', { day: 'numeric', month: 'short', timeZone: 'UTC' });
    const compact = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', notation: 'compact' });
    const rgb = (token) => 'rgb(' + getComputedStyle(root).getPropertyValue('--' + token).trim() + ')';
    const chartFrame = document.querySelector('[data-chart-frame]');
    chartFrame.hidden = false;
    const chart = new window.Chart(canvas, {
      type: 'line',
      data: {
        labels: dates.map((date) => label.format(new Date(date))),
        datasets: [{
          label: 'Revenue', data: values, borderColor: rgb('accent'), fill: true,
          borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.25,
          backgroundColor: ({ chart }) => {
            if (!chart.chartArea) return rgb('accent-soft');
            const gradient = chart.ctx.createLinearGradient(0, chart.chartArea.top, 0, chart.chartArea.bottom);
            gradient.addColorStop(0, rgb('accent-soft'));
            gradient.addColorStop(1, rgb('surface'));
            return gradient;
          },
        }],
      },
      options: {
        responsive: true, maintainAspectRatio: false, animation: false,
        interaction: { mode: 'index', intersect: false },
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: ({ raw }) => money.format(raw) } } },
        scales: {
          x: { grid: { display: false }, ticks: { color: rgb('muted'), maxTicksLimit: 5, maxRotation: 0 } },
          y: { beginAtZero: true, grid: { color: rgb('border') }, ticks: { color: rgb('muted'), maxTicksLimit: 5, callback: (n) => compact.format(n) } },
        },
      },
    });
    document.querySelector('[data-daily-details]').open = false;
    new MutationObserver(() => {
      chart.data.datasets[0].borderColor = rgb('accent');
      chart.options.scales.x.ticks.color = rgb('muted');
      chart.options.scales.y.ticks.color = rgb('muted');
      chart.options.scales.y.grid.color = rgb('border');
      chart.update('none');
    }).observe(root, { attributeFilter: ['class'] });
  });
})();
