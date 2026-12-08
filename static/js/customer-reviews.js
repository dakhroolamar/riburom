const reviewDialog = document.getElementById('write-review');
if (reviewDialog) {
  const trigger = document.querySelector('[data-open-review]');
  const openReview = () => {
    if (reviewDialog.open) return;
    reviewDialog.showModal();
    (reviewDialog.querySelector('[role=alert]') || reviewDialog.querySelector('[name=name]')).focus();
  };
  trigger.addEventListener('click', openReview);
  reviewDialog.querySelector('[data-close-review]').addEventListener('click', () => reviewDialog.close());
  reviewDialog.addEventListener('close', () => trigger.focus());
  if (reviewDialog.hasAttribute('data-open-on-load') || location.hash === '#write-review') openReview();

  const picker = reviewDialog.querySelector('input[type=file]');
  picker.addEventListener('change', () => {
    const files = Array.from(picker.files);
    const total = files.reduce((sum, file) => sum + file.size, 0);
    picker.setCustomValidity(files.length > 3 || total > 12 * 1024 * 1024
      ? 'Choose up to three files totalling 12 MB or less.' : '');
    if (!picker.validity.valid) picker.reportValidity();
  });
}
