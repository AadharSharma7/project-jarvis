const usd = new Intl.NumberFormat('en-US', {
  style: 'currency', currency: 'USD', maximumFractionDigits: 10
});
export function costLabel(knownCost, unknown, count) {
  let total = usd.format(knownCost);
  if (unknown === count && unknown > 0) total = 'Unknown';
  else if (unknown) total += ` known + ${unknown} unpriced`;
  return total;
}

export function costBreakdown(calls, knownCost) {
  const details = document.createElement('details');
  details.className = 'turn-cost';
  const summary = document.createElement('summary');
  const unknown = calls.filter(call => call.calculated_usd === null).length;
  summary.textContent = `Turn cost · ${costLabel(knownCost, unknown, calls.length)}`;
  details.append(summary);
  if (!calls.length) {
    const note = document.createElement('small');
    note.textContent = 'No provider calls';
    details.append(note);
    return details;
  }
  const list = document.createElement('dl');
  for (const call of calls) {
    const label = document.createElement('dt');
    label.textContent = call.stage;
    const model = document.createElement('small');
    model.textContent = call.model;
    label.append(model);
    const amount = document.createElement('dd');
    amount.textContent = call.calculated_usd === null ? 'Unknown' : usd.format(call.calculated_usd);
    list.append(label, amount);
  }
  details.append(list);
  return details;
}
