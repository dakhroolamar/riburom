(() => {
  const form = document.getElementById('travel-enquiry-form');
  if (!form || !window.fetch) return;

  const submit = form.querySelector('[type="submit"]');
  const feedback = document.getElementById('travel-enquiry-feedback');
  const status = feedback.querySelector('[role="status"]');
  const dismiss = feedback.querySelector('.rb-enquiry-dismiss');
  const confetti = feedback.querySelector('.rb-enquiry-confetti');
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
  feedback.parentElement.classList.add('is-enhanced');
  dismiss.hidden = !feedback.dataset.state;

  function showFeedback(state, message = '') {
    feedback.dataset.state = state;
    status.textContent = message;
    dismiss.hidden = !state;
    confetti.replaceChildren();
  }

  function celebrate() {
    if (reducedMotion.matches) return;
    const colors = ['#15803d', '#d68920', '#2165aa', '#b83d64'];
    const width = Math.min(feedback.clientWidth * 0.44, 240);
    for (let index = 0; index < 24; index++) {
      const piece = document.createElement('span');
      const angle = index * Math.PI / 12;
      const distance = 0.6 + Math.random() * 0.4;
      piece.style.backgroundColor = colors[index % colors.length];
      piece.style.setProperty('--x', `${Math.cos(angle) * width * distance}px`);
      piece.style.setProperty('--y', `${Math.sin(angle) * 105 * distance}px`);
      piece.style.setProperty('--rotation', `${index % 2 ? 270 : -270}deg`);
      piece.addEventListener('animationend', () => piece.remove(), { once: true });
      confetti.append(piece);
    }
  }

  dismiss.addEventListener('click', () => {
    showFeedback('');
    submit.focus({ preventScroll: true });
  });

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    submit.disabled = true;
    showFeedback('');

    try {
      const response = await fetch(form.action, {
        method: 'POST',
        headers: { Accept: 'application/json' },
        body: new FormData(form),
        redirect: 'error',
      });
      if (response.status === 429) {
        showFeedback('error', 'Too many enquiries. Please wait a minute and try again.');
        return;
      }
      const { message } = await response.json();
      showFeedback(response.ok ? 'success' : 'error', message);
      if (response.ok) {
        form.reset();
        celebrate();
      }
    } catch {
      showFeedback('error', 'We couldn’t confirm your enquiry was sent. Please check your connection and try again.');
    } finally {
      submit.disabled = false;
    }
  });
})();
