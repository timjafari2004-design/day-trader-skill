'use strict';

const arrowIcon = '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true"><path d="M5 19 19 5M5 5h14v14"/></svg>';
const $ = (id) => document.getElementById(id);
const state = { data: null, source: 'paper', page: 'depot', importToken: null, fillId: null };
const titles = {
  depot: ['Dein Depot im Blick', 'Analysieren. Simulieren. Bewusst entscheiden.', 'Depotübersicht'],
  analysen: ['Jedes Signal braucht Kontext', 'Elf bewährte Werkzeuge. Ein klarer Weg zur Entscheidung.', 'Handelsanalysen'],
  simulation: ['Vorher wissen, was möglich ist', 'Eigene Annahmen testen. Risiken sichtbar machen.', 'Simulationen'],
  performance: ['Aus jedem Trade lernen', 'Ergebnisse nach Kosten. Entscheidungen nachvollziehbar.', 'Performance'],
  import: ['Verbinde deine Daten', 'Transaktionen prüfen und dein reales Depot nachvollziehen.', 'Daten importieren'],
};
const money = (v) => v === null || v === undefined || !Number.isFinite(Number(v)) ? '—' : new Intl.NumberFormat('de-DE', { style: 'currency', currency: 'EUR' }).format(Number(v));
const number = (v, digits = 4) => v === null || v === undefined || !Number.isFinite(Number(v)) ? '—' : new Intl.NumberFormat('de-DE', { maximumFractionDigits: digits }).format(Number(v));
const percent = (v) => v === null || v === undefined ? '—' : `${number(v, 2)} %`;
const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const signClass = (v) => Number(v) < 0 ? 'negative' : Number(v) > 0 ? 'positive' : '';
const dateText = (v) => { if (!v) return '—'; const d = new Date(v); return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString('de-DE', { dateStyle: 'short', timeStyle: 'short' }); };
const empty = (title, text, icon = '◇') => `<div class="empty"><span aria-hidden="true">${esc(icon)}</span><h3>${esc(title)}</h3><p>${esc(text)}</p></div>`;

async function api(path, body) {
  const options = body === undefined ? {} : { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': state.data?.csrf_token || '' }, body: JSON.stringify(body) };
  const response = await fetch(path, { ...options, credentials: 'same-origin', cache: 'no-store' });
  let data;
  try { data = await response.json(); } catch { throw new Error(`Der Server hat keine lesbare Antwort geliefert (${response.status}).`); }
  if (!response.ok) {
    const detail = data.error || data.message || `Anfrage fehlgeschlagen (${response.status}).`;
    throw new Error(typeof detail === 'string' ? detail : JSON.stringify(detail));
  }
  return data;
}
function feedback(id, text, type = '') {
  const el = $(id); el.textContent = text; el.className = `feedback ${type}`; el.hidden = false;
}
let toastTimer;
function toast(text) { $('toast').textContent = text; $('toast').hidden = false; clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('toast').hidden = true; }, 4500); }
async function busy(form, action, feedbackId) {
  const button = form.querySelector('button[type="submit"]');
  button.disabled = true; form.setAttribute('aria-busy', 'true');
  if (feedbackId) $(feedbackId).hidden = true;
  try { await action(); } catch (err) { if (feedbackId) feedback(feedbackId, err.message, 'error'); else { $('global-error').textContent = err.message; $('global-error').hidden = false; } }
  finally { button.disabled = false; form.removeAttribute('aria-busy'); }
}
function showPage(page, focus = false) {
  if (!titles[page]) page = 'depot';
  state.page = page;
  const [title, description, breadcrumb] = titles[page];
  $('page-title').replaceChildren(document.createTextNode(title), Object.assign(document.createElement('span'), { textContent: '.' }));
  $('page-description').textContent = description; $('breadcrumb').textContent = breadcrumb;
  document.querySelectorAll('.page').forEach((el) => { el.hidden = el.id !== `page-${page}` || !state.data; });
  document.querySelectorAll('.nav-item').forEach((button) => { const selected = button.dataset.page === page; button.classList.toggle('active', selected); if (selected) button.setAttribute('aria-current', 'page'); else button.removeAttribute('aria-current'); });
  if (focus) $('main').focus({ preventScroll: true });
}
function metric(label, value, note, extra = '') {
  return `<div class="metric"><div class="metric-label">${esc(label)}<span aria-hidden="true">${arrowIcon}</span></div><p class="metric-value ${esc(extra)}">${esc(value)}</p><p class="metric-note">${esc(note)}</p></div>`;
}
function positionsList(snapshot) {
  const rows = Array.isArray(snapshot.positions) ? snapshot.positions : [];
  $('position-count').textContent = `${rows.length} POSITION${rows.length === 1 ? '' : 'EN'}`;
  if (!rows.length) { $('positions').innerHTML = empty(state.source === 'paper' ? 'Platz für einen guten Plan.' : 'Noch keine importierten Positionen.', state.source === 'paper' ? 'Dein Paper-Depot startet ohne Positionen. Prüfe einen Vorschlag und simuliere deine erste Ausführung.' : 'Importiere deine Transaktionshistorie, um Bestände und Kostenbasis nachzuvollziehen.', '▦'); return; }
  $('positions').innerHTML = `<div class="table-scroll"><table class="data-table"><thead><tr><th>Wertpapier / ISIN</th><th>Stück</th><th>Kostenbasis</th><th>Kurs · EUR</th><th>Wert · EUR</th><th>Offenes Ergebnis</th></tr></thead><tbody>${rows.map((p) => { const name = p.name || p.isin || 'Wertpapier'; return `<tr><td><div class="security-name"><span class="security-icon" aria-hidden="true">${esc(name.slice(0, 2).toUpperCase())}</span><span><strong>${esc(name)}</strong><small>${esc(p.isin)}</small></span></div></td><td>${esc(number(p.quantity ?? p.shares))}</td><td>${esc(money(p.cost_basis ?? p.cost))}</td><td title="${esc(p.valuation_note || 'Historischer Ausführungskurs, kein Live-Kurs')}">${esc(money(p.price))}</td><td>${esc(money(p.value ?? p.market_value))}</td><td class="${signClass(p.unrealized_pnl)}">${esc(money(p.unrealized_pnl))}</td></tr>`; }).join('')}</tbody></table></div>`;
}
function renderDepot() {
  const snapshot = (state.source === 'paper' ? state.data.paper : state.data.depot) || {};
  const perf = snapshot.performance || snapshot;
  const positions = snapshot.positions || [];
  const cash = Number(snapshot.cash || 0);
  const basis = positions.reduce((total, p) => total + Number(p.cost_basis ?? p.cost ?? 0), 0);
  const priced = positions.every((p) => p.value !== undefined && p.value !== null || p.market_value !== undefined && p.market_value !== null);
  const invested = positions.reduce((total, p) => total + Number(p.value ?? p.market_value ?? p.cost_basis ?? p.cost ?? 0), 0);
  const equity = snapshot.equity ?? snapshot.total_value ?? (priced ? cash + invested : null);
  $('depot-metrics').innerHTML = metric('Depotwert', money(equity), priced ? 'Lokale Bewertung · keine Live-Kurse' : 'Marktwerte fehlen für offene Positionen') + metric('Verfügbares Guthaben', money(cash), state.source === 'paper' ? 'Virtuelles Kapital · keine Einzahlung' : 'Aus importierten Buchungen') + metric('Investiertes Kapital', money(basis), 'Kostenbasis inklusive Kaufgebühren') + metric('Gesamtergebnis', money(perf.total_pnl), state.source === 'paper' ? 'Realisiert + offen · nach Kosten' : 'Nur mit vollständiger Datenhistorie', signClass(perf.total_pnl));
  const total = Math.max(cash + invested, 0);
  const cashRatio = total ? Math.max(0, Math.min(100, cash / total * 100)) : 100;
  $('allocation').innerHTML = `<p class="allocation-total">${esc(money(priced ? equity : cash + basis))}</p><div class="allocation-bar" role="img" aria-label="Guthaben ${esc(percent(cashRatio))}, Positionen ${esc(percent(100 - cashRatio))}"><span class="cash" data-width="${cashRatio}"></span><span class="invested" data-width="${100 - cashRatio}"></span></div><div class="allocation-legend"><div><span><i></i>Guthaben</span><strong>${esc(money(cash))}</strong></div><div><span><i class="invested"></i>${priced ? 'Positionen' : 'Positionen · Kostenbasis'}</span><strong>${esc(money(invested))}</strong></div></div><p class="allocation-note">${priced ? 'Lokaler Datenstand; Positionen ggf. zum letzten Ausführungskurs. Keine Live-Bewertung.' : 'Ohne passende Kurse zeigt die Verteilung die Kostenbasis, keinen aktuellen Depotwert.'}</p>`;
  applyWidths($('allocation'));
  positionsList(snapshot);
  const market = state.data.market || {};
  $('market-title').textContent = market.open === true || market.is_open === true ? 'Handelsfenster geöffnet' : market.open === false || market.is_open === false ? 'Handelsfenster geschlossen' : 'Kurse bewusst prüfen';
  $('market-detail').textContent = market.reason || market.note || 'Manuelle Kurse sind keine Live-Kurse. Vor Ausführung Zeitpunkt, Handelsplatz und Spread prüfen.';
  $('snapshot-time').textContent = state.source === 'paper' ? 'EUR · lokale Paper-Bewertung' : 'EUR · importierte Transaktionshistorie';
  $('source-paper').classList.toggle('selected', state.source === 'paper'); $('source-depot').classList.toggle('selected', state.source === 'depot');
  $('source-paper').setAttribute('aria-pressed', String(state.source === 'paper')); $('source-depot').setAttribute('aria-pressed', String(state.source === 'depot'));
}
function renderProposals() {
  const proposals = Array.isArray(state.data.proposals) ? state.data.proposals : [];
  if (!proposals.length) { $('proposals').innerHTML = empty('Kein Trade ohne Plan.', 'Deine geprüften Vorschläge erscheinen hier. Jeder Paper-Trade braucht eine eigene Bestätigung.', '↗'); return; }
  $('proposals').innerHTML = proposals.map((p) => {
    const id = p.id || p.proposal_id; const source = p.order || p.payload || p;
    const filled = ['filled', 'executed'].includes(p.status) || p.filled === true;
    return `<article class="proposal"><div class="proposal-top"><div><strong>${esc(source.name || source.isin || 'Ordervorschlag')}</strong><small>${esc(source.isin || '')}</small></div><span class="tag">${filled ? 'SIMULIERT' : 'VORSCHLAG'}</span></div><p class="proposal-summary">${source.side === 'sell' ? 'Verkauf' : 'Kauf'} · ${esc(number(source.quantity))} Stück · ${esc(source.venue || 'XETRA')}</p><div class="proposal-details"><div>Ausführungskurs<strong>${esc(money(p.execution_price ?? p.price ?? (source.side === 'sell' ? source.bid : source.ask)))}</strong></div><div>Gebühr<strong>${esc(money(p.fee ?? source.fee))}</strong></div><div>Spread<strong>${esc(number(p.spread_bps, 2))} bp · ${esc(money(p.spread_cost))}</strong></div><div>Geplanter Verlust inkl. Kosten<strong>${esc(money(p.planned_loss))}</strong></div><div>Stop / Ziel<strong>${esc(money(source.stop))} / ${esc(money(source.target))}</strong></div><div>Cashänderung<strong>${esc(money(p.total_cost ?? p.total ?? p.cash_change ?? p.cash_effect ?? p.notional))}</strong></div></div><small>${esc(p.note || p.warning || 'Kurse, Kosten und Handelszeiten werden vor Paper-Ausführung erneut geprüft.')}</small><div class="proposal-actions"><button class="button secondary copy-proposal" data-id="${esc(id)}">Manuellen Vorschlag kopieren</button>${filled ? '' : `<button class="button primary fill-proposal" data-id="${esc(id)}">Paper-Ausführung ${arrowIcon}</button>`}</div></article>`;
  }).join('');
}
function renderPerformance() {
  const snapshot = state.data.paper || {}; const p = snapshot.performance || {};
  $('performance-metrics').innerHTML = metric('Realisiertes Ergebnis', money(p.realized_pnl), 'Verkaufsergebnisse nach Kosten', signClass(p.realized_pnl)) + metric('Offenes Ergebnis', money(p.unrealized_pnl), 'Mit verfügbaren lokalen Bewertungen', signClass(p.unrealized_pnl)) + metric('Transaktionskosten', money(p.fees), 'Gebühren aller Paper-Ausführungen') + metric('Rendite auf Einlagen', percent(p.return_on_contributions_pct), p.return_note || 'Keine zeitgewichtete Rendite', signClass(p.return_on_contributions_pct));
  const trades = snapshot.trades || [];
  $('trade-history').innerHTML = trades.length ? `<div class="table-scroll"><table class="data-table"><thead><tr><th>Zeitpunkt</th><th>Wertpapier / ISIN</th><th>Richtung</th><th>Stück</th><th>Kurs · EUR</th><th>Gebühr · EUR</th></tr></thead><tbody>${trades.slice().reverse().map((t) => `<tr><td>${esc(dateText(t.at || t.timestamp || t.created_at || t.executed_at))}</td><td>${esc(t.name || t.isin)}<br><small class="subtle">${esc(t.isin)}</small></td><td>${t.side === 'sell' ? 'Verkauf' : 'Kauf'}</td><td>${esc(number(t.quantity))}</td><td>${esc(money(t.price || t.execution_price))}</td><td>${esc(money(t.fee))}</td></tr>`).join('')}</tbody></table></div>` : empty('Dein Journal beginnt mit der ersten Ausführung.', 'Hier erscheinen ausschließlich simulierte Paper-Trades. Importierte echte Transaktionen bleiben im separaten Depot.', '↗');
}
function renderSkills() {
  const icons = ['⌁', '≋', '↗', '↘', '◈', '◇', '▥', '▤', '◷', '≡', '◎'];
  const skills = state.data.skills || [];
  $('skills').innerHTML = skills.map((s, i) => `<article class="panel skill"><div class="skill-top"><span aria-hidden="true">${i === 2 || i === 3 ? arrowIcon : icons[i % icons.length]}</span><small>${String(i + 1).padStart(2, '0')} / 11</small></div><h2>${esc(s.title || s.name)}</h2><p>${esc(s.description || '')}</p><code>${esc(s.command || `$${s.name}`)}</code><button class="button secondary copy-command" data-index="${i}">Befehl kopieren ${arrowIcon}</button></article>`).join('') || empty('Werkzeuge werden geladen.', 'Die elf ursprünglichen Skills sind im Projekt als Codex-Skills und Python-Werkzeuge verfügbar.');
}
async function load(announce = false) {
  $('refresh').disabled = true; $('global-error').hidden = true;
  try { state.data = await api('/api/dashboard'); renderDepot(); renderProposals(); renderPerformance(); renderSkills(); $('loading').hidden = true; $('data-mode').textContent = state.data.demo ? 'SYNTHETISCHE DEMO' : 'LOKALE DATEN'; showPage(state.page); if (announce) toast('Lokalen Datenstand aktualisiert.'); }
  catch (err) { $('loading').hidden = true; $('global-error').textContent = `Der Arbeitsbereich konnte nicht geladen werden. ${err.message}`; $('global-error').hidden = false; }
  finally { $('refresh').disabled = false; }
}
function formValues(form) { return Object.fromEntries(new FormData(form).entries()); }
async function copyText(text) { if (navigator.clipboard?.writeText) await navigator.clipboard.writeText(text); else { const area = document.createElement('textarea'); area.value = text; area.style.position = 'fixed'; area.style.opacity = '0'; document.body.append(area); area.select(); const copied = document.execCommand('copy'); area.remove(); if (!copied) throw new Error('Kopieren wird vom Browser nicht unterstützt.'); } toast('In die Zwischenablage kopiert.'); }
function applyWidths(root) { root.querySelectorAll('[data-width]').forEach((element) => { element.style.width = `${Math.max(0, Math.min(100, Number(element.dataset.width) || 0))}%`; }); }
function showSimulation(result, demo) {
  const value = (key) => result[key];
  const quantiles = [value('p05'), value('median'), value('p95')].map(Number);
  let chart = '';
  if (quantiles.every(Number.isFinite)) {
    const min = Math.min(0, ...quantiles); const max = Math.max(0, ...quantiles); const range = max - min || 1;
    const x = (v) => 48 + (v - min) / range * 324;
    chart = `<svg class="quantile-chart" viewBox="0 0 420 120" role="img" aria-label="Ergebnisbereich vom fünften bis zum fünfundneunzigsten Perzentil"><line x1="48" y1="45" x2="372" y2="45" stroke="#3c5662" stroke-width="2"/><line x1="${x(quantiles[0])}" y1="45" x2="${x(quantiles[2])}" y2="45" stroke="#c7f5b5" stroke-width="8"/><line x1="${x(0)}" y1="10" x2="${x(0)}" y2="64" stroke="#8ca1ab" stroke-dasharray="3 3"/><circle cx="${x(quantiles[1])}" cy="45" r="7" fill="#101c23" stroke="#c7f5b5" stroke-width="3"/><text x="48" y="85">P05</text><text x="210" y="85" text-anchor="middle">Median</text><text x="372" y="85" text-anchor="end">P95</text><text class="amount" x="48" y="105">${esc(money(quantiles[0]))}</text><text class="amount" x="210" y="105" text-anchor="middle">${esc(money(quantiles[1]))}</text><text class="amount" x="372" y="105" text-anchor="end">${esc(money(quantiles[2]))}</text></svg>`;
  }
  $('simulation-result').innerHTML = `${demo ? '<div class="notice">SYNTHETISCHE DEMO · Beispielrenditen, keine historischen Marktdaten.</div>' : ''}<p class="result-big ${signClass(value('mean_pnl'))}">${esc(money(value('mean_pnl')))}</p><p class="result-caption">Durchschnittliches Ergebnis nach Spread und Kosten</p>${chart}<div class="probability-row"><div><span>Pfade mit positivem Ergebnis</span><strong>${esc(percent(value('profit_probability_pct')))}</strong></div><div class="probability-track"><span data-width="${Math.max(0, Math.min(100, Number(value('profit_probability_pct') || 0)))}"></span></div></div><div class="proposal-details"><div>Pfade / Schritte<strong>${esc(number(result.paths, 0))} / ${esc(number(result.steps, 0))}</strong></div><div>Rendite-Beobachtungen<strong>${esc(number(result.sample_size, 0))}</strong></div><div>Anfänglicher Kapitalbedarf<strong>${esc(money(result.initial_cost))}</strong></div><div>Gebühren Kauf + Verkauf<strong>${esc(money(result.fee_round_trip))}</strong></div></div><div class="notice">${esc(result.note || 'Bootstrap-Modell: Vergangene oder synthetische Renditen bilden künftige Marktsituationen nicht vollständig ab. Keine Prognose.')}</div><p class="tiny">P05 und P95 begrenzen die mittleren 90 % der simulierten Ergebnisse. Verlust oberhalb dieser Modellspanne bleibt möglich. Seed: ${esc(result.seed)}.</p>`;
  applyWidths($('simulation-result'));
}
function renderImportPreview(result) {
  state.importToken = result.token || result.preview_id || null;
  const errors = result.errors || []; const rows = result.transactions || result.rows || [];
  const duplicates = Array.isArray(result.duplicates) ? result.duplicates.length : result.duplicates || 0;
  const canCommit = result.can_commit !== false && !errors.length && state.importToken;
  $('import-preview').hidden = false;
  $('import-preview').innerHTML = `<div class="panel-heading"><div><p class="eyebrow">VORSCHAU · NOCH NICHT GESPEICHERT</p><h2>${esc(number(rows.length, 0))} Transaktionen prüfen.</h2></div><span class="tag">${esc(duplicates)} DUPLIKATE</span></div>${errors.length ? `<div class="notice error">Die Datei enthält Fehler. Es werden keine Daten übernommen.<ul class="import-errors">${errors.map((e) => `<li>${esc(typeof e === 'string' ? e : JSON.stringify(e))}</li>`).join('')}</ul></div>` : ''}${rows.length ? `<div class="table-scroll"><table class="data-table"><thead><tr><th>Zeitpunkt</th><th>Typ</th><th>ISIN</th><th>Stück</th><th>Betrag · EUR</th><th>Gebühr · EUR</th></tr></thead><tbody>${rows.slice(0, 100).map((t) => `<tr><td>${esc(dateText(t.date || t.timestamp || t.at))}</td><td>${esc(t.type || t.kind)}</td><td>${esc(t.isin || '—')}</td><td>${esc(number(t.quantity))}</td><td>${esc(money(t.cash ?? t.amount ?? t.cash_amount))}</td><td>${esc(money(t.fees ?? t.fee))}</td></tr>`).join('')}</tbody></table></div>${rows.length > 100 ? '<p class="tiny">Die Vorschau zeigt die ersten 100 Zeilen.</p>' : ''}` : empty('Keine neuen Transaktionen.', 'Prüfe Dateiformat und Inhalt. Bereits importierte Transaktionen werden nicht erneut gespeichert.')}<div class="form-footer"><span class="tiny">Übernahme betrifft nur das importierte Depot. Kein Zugriff auf dein Broker-Konto.</span><button class="button primary" id="commit-import" ${canCommit ? '' : 'disabled'}>Geprüfte Daten übernehmen</button></div>`;
}

document.querySelectorAll('.nav-item').forEach((button) => button.addEventListener('click', () => { location.hash = button.dataset.page; showPage(button.dataset.page, true); }));
window.addEventListener('hashchange', () => showPage(location.hash.slice(1)));
$('refresh').addEventListener('click', () => load(true));
$('source-paper').addEventListener('click', () => { state.source = 'paper'; renderDepot(); });
$('source-depot').addEventListener('click', () => { state.source = 'depot'; renderDepot(); });
$('proposal-form').addEventListener('submit', (event) => {
  event.preventDefault(); busy(event.currentTarget, async () => {
    const payload = formValues($('proposal-form')); payload.currency = 'EUR'; payload.quote_at = new Date(payload.quote_at).toISOString();
    const result = await api('/api/proposals', payload); await load();
    feedback('proposal-feedback', result.message || 'Vorschlag geprüft und gespeichert. Es wurde keine Order ausgeführt.', 'success');
  }, 'proposal-feedback');
});
$('proposals').addEventListener('click', async (event) => {
  const button = event.target.closest('button'); if (!button) return;
  const proposal = (state.data.proposals || []).find((p) => String(p.id || p.proposal_id) === button.dataset.id); if (!proposal) return;
  if (button.classList.contains('copy-proposal')) { try { await copyText(`MANUELLER ORDERVORSCHLAG · KEINE AUSFÜHRUNG\n${JSON.stringify(proposal, null, 2)}\nKurse, Währung, Handelsplatz, Kosten und Limits beim Broker prüfen.`); } catch (err) { toast(err.message); } }
  if (button.classList.contains('fill-proposal')) { state.fillId = button.dataset.id; const p = proposal.order || proposal.payload || proposal; $('fill-dialog-detail').textContent = `${p.side === 'sell' ? 'Verkauf' : 'Kauf'} von ${number(p.quantity)} Stück ${p.name || p.isin}. ${p.isin || ''}`; $('fill-dialog').showModal(); $('fill-cancel').focus(); }
});
$('fill-cancel').addEventListener('click', () => $('fill-dialog').close());
$('fill-confirm').addEventListener('click', async () => { const button = $('fill-confirm'); button.disabled = true; try { await api('/api/paper/fill', { proposal_id: state.fillId }); $('fill-dialog').close(); await load(); toast('Nur im Paper-Depot ausgeführt.'); } catch (err) { $('fill-dialog').close(); feedback('proposal-feedback', err.message, 'error'); } finally { button.disabled = false; } });
$('skills').addEventListener('click', async (event) => { const button = event.target.closest('.copy-command'); if (!button) return; const s = state.data.skills[Number(button.dataset.index)]; try { await copyText(s.command || `$${s.name}`); } catch (err) { toast(err.message); } });
$('simulation-form').addEventListener('submit', (event) => { event.preventDefault(); busy(event.currentTarget, async () => { const payload = formValues($('simulation-form')); payload.returns = payload.returns.split(/[\s,;]+/).filter(Boolean).map((v) => Number(v)); if (!payload.returns.length || payload.returns.some((n) => !Number.isFinite(n))) throw new Error('Bitte gültige Renditen mit Dezimalpunkt und Komma als Trennzeichen eingeben.'); payload.currency = 'EUR'; payload.paths = Number(payload.paths); payload.steps = Number(payload.steps); payload.seed = Number(payload.seed); const demo = $('simulation-form').elements.demo.checked; payload.demo = demo; const result = await api('/api/simulate', payload); showSimulation(result, demo); }, null); });
$('analysis-form').addEventListener('submit', (event) => { event.preventDefault(); busy(event.currentTarget, async () => { const result = await api('/api/analyze', formValues($('analysis-form'))); const plan = result.plan || {}; const entry = result.entry || {}; $('analysis-result').innerHTML = `<div class="notice"><strong>TSLA · ${esc(result.date)} · USD · America/New_York</strong>${esc(result.note || result.source || 'Historische Offline-Testdaten. Kein aktuelles Handelssignal.')}</div><div class="proposal-details"><div>Status<strong>${esc(entry.status || '—')}</strong></div><div>Einstieg · USD<strong>${esc(number(plan.entry ?? entry.trigger?.price ?? entry.price, 2))}</strong></div><div>Stop · USD<strong>${esc(number(plan.stop, 2))}</strong></div><div>Ziel · USD<strong>${esc(number(plan.target, 2))}</strong></div></div><details><summary class="subtle">Vollständige Analyse und Simulation anzeigen</summary><pre class="result-json">${esc(JSON.stringify(result, null, 2))}</pre></details>`; }); });
$('import-file').addEventListener('change', async (event) => { const file = event.target.files[0]; if (!file) return; if (file.size > 2 * 1024 * 1024) { feedback('import-feedback', 'Die Datei ist größer als 2 MB. Bitte einen kleineren Export verwenden.', 'error'); event.target.value = ''; return; } try { $('import-content').value = await file.text(); $('import-filename').value = file.name; state.importToken = null; $('import-preview').hidden = true; } catch { feedback('import-feedback', 'Die Datei konnte nicht gelesen werden.', 'error'); } });
$('import-content').addEventListener('input', () => { state.importToken = null; $('import-preview').hidden = true; });
$('import-form').addEventListener('submit', (event) => { event.preventDefault(); busy(event.currentTarget, async () => { state.importToken = null; $('import-preview').hidden = true; const result = await api('/api/import/preview', { filename: $('import-filename').value, content: $('import-content').value, timezone: $('import-timezone').value, decimal_locale: $('import-locale').value, assume_eur: $('import-eur').checked }); renderImportPreview(result); }, 'import-feedback'); });
$('import-preview').addEventListener('click', async (event) => { const button = event.target.closest('#commit-import'); if (!button || !state.importToken) return; button.disabled = true; try { const result = await api('/api/import/commit', { token: state.importToken }); state.importToken = null; $('import-preview').hidden = true; feedback('import-feedback', `${result.imported ?? 'Neue'} Transaktionen übernommen. Das importierte Depot wurde aktualisiert.`, 'success'); await load(); } catch (err) { feedback('import-feedback', err.message, 'error'); button.disabled = false; } });
const now = new Date(); const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000); $('proposal-form').elements.quote_at.value = local.toISOString().slice(0, 19);
showPage(location.hash.slice(1) || 'depot'); load();
