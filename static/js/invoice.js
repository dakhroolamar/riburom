const editor = document.querySelector('.invoice-editor');
const { mode, reverse, discount_kind: discountKind, discount_value: discountInput } = editor.elements;
const gstComponents = { 'CGST + SGST': 2n, 'CGST + UTGST': 2n, IGST: 1n };
const currency = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const maximum = 999999999999n;

function decimalUnits(value) {
  if (!/^\d{1,10}(?:\.\d{1,2})?$/.test(value)) return 0n;
  const [whole, fraction = ''] = value.split('.');
  return BigInt(whole) * 100n + BigInt(fraction.padEnd(2, '0'));
}

function roundedDivide(value, divisor) {
  return (value * 2n + divisor) / (divisor * 2n);
}

function updateInvoice() {
  const components = gstComponents[mode.value] || 0n;
  const isTaxDocument = mode.value !== 'No GST';
  const hasDiscount = Boolean(discountKind.value);
  const rows = [...editor.querySelectorAll('#lines [data-row]')];
  const lines = rows.map(row => ({
    base: roundedDivide(decimalUnits(row.querySelector('[name=qty]').value) *
      decimalUnits(row.querySelector('[name=rate]').value), 100n),
    gst: decimalUnits(row.querySelector('[name=gst]').value),
  }));
  const subtotal = lines.reduce((sum, line) => sum + line.base, 0n);
  const discountValue = decimalUnits(discountInput.value);
  const discount = discountKind.value === 'percent'
    ? roundedDivide(subtotal * discountValue, 10000n)
    : hasDiscount ? discountValue : 0n;
  const validDiscount = discount <= subtotal && (discountKind.value !== 'percent' || discountValue <= 10000n);
  const appliedDiscount = validDiscount ? discount : 0n;

  for (const el of editor.querySelectorAll('[data-tax-document]')) el.hidden = !isTaxDocument;
  for (const el of editor.querySelectorAll('[data-gst-only]')) el.hidden = !components;
  for (const el of editor.querySelectorAll('[data-requires-tax-document]')) el.required = isTaxDocument;
  for (const el of editor.querySelectorAll('[data-requires-gst]')) el.required = Boolean(components);
  editor.querySelector('[name=supplier]').required = isTaxDocument;
  editor.querySelector('[data-discount-value]').hidden = !hasDiscount;
  discountInput.required = hasDiscount;
  discountInput.max = discountKind.value === 'percent' ? '100' : '9999999999.99';
  discountInput.setCustomValidity(validDiscount ? '' : 'Enter a discount within the invoice subtotal.');

  let cumulative = 0n;
  let allocated = 0n;
  let gst = 0n;
  rows.forEach((row, index) => {
    const { base, gst: rate } = lines[index];
    cumulative += base;
    const share = subtotal ? roundedDivide(appliedDiscount * cumulative, subtotal) : 0n;
    const taxable = base - (share - allocated);
    allocated = share;
    row.querySelector('[data-remove]').disabled = rows.length === 1;
    row.querySelector('[name=gst]').readOnly = !components;
    row.querySelector('[data-line-amount]').value = taxable <= maximum ? currency.format(Number(taxable) / 100) : '';
    if (components) gst += components * roundedDivide(taxable * rate, 10000n * components);
  });
  if (reverse.value === 'Yes') gst = 0n;
  const taxable = subtotal - appliedDiscount;
  const registeredRecipient = editor.elements.recipient_gstin.value.trim();
  editor.elements.recipient.required = isTaxDocument && (Boolean(registeredRecipient) || (components > 0n && taxable >= 5000000n));
  let additional = 0n;
  for (const field of editor.querySelectorAll('[name=tax_rate]')) {
    additional += roundedDivide(taxable * decimalUnits(field.value), 10000n);
  }
  const total = taxable + gst + additional;
  const display = { subtotal, discount: -appliedDiscount, taxable, gst, additional, total };
  for (const output of editor.querySelectorAll('[data-totals]')) {
    const amount = display[output.dataset.totals];
    output.textContent = subtotal <= maximum && total <= maximum ? currency.format(Number(amount) / 100) : '';
  }
}

editor.addEventListener('input', updateInvoice);
editor.addEventListener('click', event => {
  const action = event.target.closest('button');
  if (!action) return;
  if (action.dataset.add) {
    const group = document.getElementById(action.dataset.add);
    group.append(document.getElementById(group.id + '-template').content.cloneNode(true));
    group.lastElementChild.querySelector('input,textarea').focus();
  } else if (action.hasAttribute('data-remove')) {
    action.closest('[data-row]').remove();
  } else {
    return;
  }
  updateInvoice();
});
updateInvoice();
