/* Desktop presentation only. The served workbench owns confirmation and commands. */
(() => {
  const sheet = document.createElement('style');
  sheet.textContent = `
    .workbench-dialog.desktop-ticket {
      --ticket-accent:var(--kstep-primary); --ticket-on-accent:var(--kstep-primary-ink);
      width:min(520px, calc(100vw - 32px)); box-sizing:border-box;
      padding:20px 24px; border-radius:10px; scrollbar-gutter:auto;
      box-shadow:0 12px 36px #11182722;
    }
    .desktop-ticket header {border-bottom:1px solid var(--line); padding-bottom:14px; margin-bottom:12px}
    .desktop-ticket h2 {font-size:20px; font-weight:600}
    .desktop-ticket .workbench-actions {justify-content:flex-end; gap:8px; flex-wrap:wrap}
    .desktop-ticket .workbench-actions button {margin:0; min-height:36px}
    .desktop-ticket [data-confirm-yes]:enabled {
      color:var(--ticket-on-accent)!important; background:var(--ticket-accent)!important;
      border-color:var(--ticket-accent)!important;
    }
    .desktop-ticket button:focus, .desktop-ticket button:focus-visible {outline:none}
    html[data-input=keyboard] .desktop-ticket button:focus-visible {outline:2px solid var(--ticket-accent); outline-offset:2px}
    .desktop-ticket [data-confirm-no], .desktop-ticket [data-confirm-yes] {min-width:104px}
    .desktop-ticket .ticket-identity {margin:0 0 10px; color:var(--muted); font-size:13px}
    .desktop-ticket .ticket-fields {margin:0 0 16px}
    .desktop-ticket .ticket-field {display:flex; justify-content:space-between; gap:16px;
      padding:10px 0; border-bottom:1px solid var(--line); font-size:14px}
    .desktop-ticket .ticket-field dt {color:var(--muted)}
    .desktop-ticket .ticket-field dd {margin:0; text-align:right; font-family:var(--kstep-numeric-font); font-variant-numeric:tabular-nums}
    .desktop-ticket #workbenchBody > form > label {gap:12px}
    .desktop-ticket #workbenchBody > form > label > :is(input, select, textarea) {width:60%; max-width:60%}
    .desktop-ticket .transfer-preview {min-height:0; padding:10px 12px; margin-bottom:0}
    .desktop-ticket[data-compact="true"] #workbenchBody > .workbench-actions {
      display:grid; grid-template-columns:1fr; justify-items:stretch
    }
    .desktop-ticket[data-compact="true"] #workbenchBody button {text-align:left}
  `;
  document.head.appendChild(sheet);

  function present(box) {
    if (box.classList.contains('operation-confirm')) {
      box.classList.add('desktop-ticket');
      const terms = box.querySelector('.operation-terms');
      const header = box.querySelector('h2');
      if (!terms || !header || box.dataset.ticketPresented) return;
      const match = /^确认实盘(买入开多|卖出开空|卖出平多|买入平空)[？?]\s*(?:([A-Z0-9]+USDT)\s*·\s*)?([\d.]+)\s+([A-Z0-9]+)\s*·\s*(市价|[\d.]+ USDT)$/u.exec(terms.textContent.trim());
      if (!match) return;
      box.dataset.ticketPresented = 'true';
      const [, action, contract, rawAmount, unit, rawPrice] = match;
      const amount = rawAmount.startsWith('.') ? '0' + rawAmount : rawAmount;
      const price = rawPrice.startsWith('.') ? '0' + rawPrice : rawPrice;
      header.textContent = '确认' + action;
      terms.hidden = true;
      terms.textContent = '实盘 · ' + (contract ? contract + ' · ' : '') + action + ' · ' + amount + ' ' + unit + ' · ' + price;
      const identity = document.createElement('div');
      identity.className = 'ticket-identity';
      identity.textContent = contract ? 'REAL 实盘 · ' + contract : 'REAL 实盘';
      const fields = document.createElement('dl');
      fields.className = 'ticket-fields';
      const rows = [['委托类型', price === '市价' ? '市价' : '限价'], ['数量', amount + ' ' + unit]];
      if (contract) rows.unshift(['合约', contract]);
      if (price !== '市价') rows.splice(contract ? 2 : 1, 0, ['价格', price]);
      for (const [label, value] of rows) {
        const row = document.createElement('div');
        row.className = 'ticket-field';
        const term = document.createElement('dt');
        const detail = document.createElement('dd');
        term.textContent = label;
        detail.textContent = value;
        row.append(term, detail);
        fields.append(row);
      }
      terms.after(identity, fields);
      box.querySelector('[data-confirm-yes]').textContent = '确认' + action;
      return;
    }
    if (box.id !== 'workbenchDialog') return;
    const form = box.querySelector('#transferForm, #marginForm, #accountSettings');
    box.classList.toggle('desktop-ticket', !!form || box.dataset.compact === 'true' ||
      !!box.querySelector('#realAccountSummary'));
  }

  // Observe only the dialog and body insertions. Market table updates do not
  // run this presenter or recreate any inputs and event listeners.
  function watch(box) {
    if (box.id === 'workbenchDialog') {
      new MutationObserver(() => present(box)).observe(box, {
        childList:true, subtree:true, attributes:true, attributeFilter:['open', 'data-compact'],
      });
    }
    present(box);
  }
  for (const box of document.querySelectorAll('body > .workbench-dialog')) watch(box);
  new MutationObserver(records => {
    for (const record of records) {
      for (const node of record.addedNodes) {
        if (node.matches?.('.workbench-dialog')) watch(node);
      }
    }
  }).observe(document.body, {childList:true});
})();
