function loadRazorpay() {
  if (typeof window.Razorpay === 'function') return Promise.resolve(window.Razorpay);
  return new Promise((resolve, reject) => {
    const script = document.createElement('script');
    const timeout = setTimeout(failed, 10000);
    function failed() {
      clearTimeout(timeout);
      script.remove();
      reject(new Error('Checkout could not load. Please try again.'));
    }
    script.src = 'https://checkout.razorpay.com/v1/checkout.js';
    script.addEventListener('error', failed, {once: true});
    script.addEventListener('load', () => {
      if (typeof window.Razorpay !== 'function') {
        failed();
        return;
      }
      clearTimeout(timeout);
      resolve(window.Razorpay);
    }, {once: true});
    document.head.append(script);
  });
}

const checkout = document.getElementById('checkout-form');
const buyButton = checkout.querySelector('button');
const checkoutError = document.getElementById('checkout-error');
const csrfToken = checkout.querySelector('[name="csrfmiddlewaretoken"]').value;
let confirmingPayment = false;

async function confirmPayment(payment) {
  if (confirmingPayment) return;
  confirmingPayment = true;
  buyButton.disabled = true;
  checkoutError.textContent = 'Confirming your payment…';

  for (const delay of [0, 1000, 2000, 4000]) {
    if (delay) await new Promise(resolve => setTimeout(resolve, delay));
    const response = await fetch(checkout.dataset.verifyUrl, {
      method: 'POST',
      headers: {'Content-Type': 'application/json', 'X-CSRFToken': csrfToken},
      body: JSON.stringify(payment),
      signal: AbortSignal.timeout(10000)
    }).catch(() => null);

    if (!response || response.status === 202 || response.status >= 500) continue;
    if (response.status === 200) {
      const result = await response.json().catch(() => null);
      if (!result?.confirmation_url) continue;
      window.location.assign(result.confirmation_url);
    } else {
      window.location.assign(checkout.dataset.failedUrl);
    }
    return;
  }
  window.location.assign(checkout.dataset.pendingUrl);
}

checkout.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (buyButton.disabled) return;
  checkoutError.textContent = '';
  buyButton.disabled = true;
  try {
    const Razorpay = await loadRazorpay();
    const response = await fetch(checkout.dataset.orderUrl, {
      method: 'POST',
      headers: {'X-CSRFToken': csrfToken}
    });
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.error || 'Checkout could not start. Please try again.');
    }
    const order = await response.json();
    const gateway = new Razorpay({
      key: checkout.dataset.key,
      amount: order.amount,
      currency: order.currency,
      name: checkout.dataset.name,
      order_id: order.order_id,
      prefill: {email: checkout.dataset.email},
      handler: confirmPayment,
      modal: {
        ondismiss: () => {
          if (confirmingPayment) return;
          buyButton.disabled = false;
          checkoutError.textContent = 'Checkout closed. If you approved a payment, check its status in Purchases.';
          fetch(order.close_checkout_url, {
            method: 'POST',
            headers: {'X-CSRFToken': csrfToken},
            keepalive: true,
          }).catch(() => {});
        },
      },
      theme: {color: '#6245c4'}
    });
    gateway.on('payment.failed', (event) => {
      const reason = event?.error?.reason;
      const reference = typeof reason === 'string' && /^[a-z0-9_]{1,60}$/i.test(reason)
        ? ` Reason: ${reason}.`
        : '';
      checkoutError.textContent = 'Razorpay could not complete this attempt. Check the payment window for details or choose another available method.' + reference;
    });
    gateway.open();
  } catch (error) {
    checkoutError.textContent = error.message;
    buyButton.disabled = false;
  }
});
