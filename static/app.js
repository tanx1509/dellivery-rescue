const $ = (s) => document.querySelector(s);
let activeStatus = 'all';
let selectedId = null;
let toastTimer;
let activePage = 1;
let pageSize = 20;
let totalPages = 1;
let selectedBrand = '';

const safe = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
function showToast(text) { const el = $('#toast'); el.textContent = text; el.classList.add('show'); clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove('show'), 2400); }
async function api(url, opts = {}) { const response = await fetch(url, { headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) }, ...opts }); const payload = await response.json().catch(() => ({})); if (!response.ok) throw new Error(payload.detail || 'Request failed'); return payload; }
function prettyReason(s) { return (s || 'Delivery update').toLowerCase().replaceAll('_', ' ').replace(/^./, (x) => x.toUpperCase()); }
function statusLabel(s) { return ({ active: 'In progress', waiting: 'Waiting', handoff: 'Needs human', resolved: 'Resolved', closed: 'Closed' })[s] || s; }
function langLabel(s) { return ({ en: 'English', hi: 'Hindi (हिन्दी)', hinglish: 'Hinglish', ta: 'Tamil (தமிழ்)' })[s] || 'English'; }
function quickReplies(lang) {
  return ({
    hi: { tomorrowLabel: 'कल सुबह / Tomorrow morning', tomorrowText: 'हाँ, कल सुबह ठीक है', prepaidLabel: 'प्रीपेड करें / Switch to prepaid', prepaidText: 'कृपया प्रीपेड कर दें', humanLabel: 'व्यक्ति से बात करें / Talk to a person', humanText: 'मुझे किसी व्यक्ति से बात करनी है', replyPlaceholder: 'ग्राहक के रूप में जवाब दें / Reply as customer…', send: 'भेजें / Send', operatorSend: 'जवाब भेजें / Send reply' },
    ta: { tomorrowLabel: 'நாளை காலை / Tomorrow morning', tomorrowText: 'ஆம், நாளை காலை சரி', prepaidLabel: 'முன்பணம் மாற்றவும் / Switch to prepaid', prepaidText: 'முன்பணம் செலுத்தும் முறைக்கு மாற்றவும்', humanLabel: 'ஒரு நபரிடம் பேசுங்கள் / Talk to a person', humanText: 'ஒரு நபருடன் பேச வேண்டும்', replyPlaceholder: 'வாடிக்கையாளராக பதிலளிக்கவும் / Reply as customer…', send: 'அனுப்பவும் / Send', operatorSend: 'பதிலை அனுப்பவும் / Send reply' },
    hinglish: { tomorrowLabel: 'Kal morning / Tomorrow morning', tomorrowText: 'Haan, kal morning theek hai', prepaidLabel: 'Prepaid karein / Switch to prepaid', prepaidText: 'Please prepaid kar dein', humanLabel: 'Person se baat karein / Talk to a person', humanText: 'Mujhe kisi person se baat karni hai', replyPlaceholder: 'Customer bankar reply karein / Reply as customer…', send: 'Bhejein / Send', operatorSend: 'Reply bhejein / Send reply' },
  })[lang] || { tomorrowLabel: 'Tomorrow morning', tomorrowText: 'Yes, tomorrow morning works', prepaidLabel: 'Switch to prepaid', prepaidText: 'Please switch to prepaid', humanLabel: 'Human takeover', humanText: 'I need a person', replyPlaceholder: 'Reply as the customer…', send: 'Send' };
}
const brandDirectory = {
  boat: { label: 'boAt', domain: 'boat-lifestyle.com', contact: 'https://support.boat-lifestyle.com/' },
  sugar: { label: 'SUGAR Cosmetics', domain: 'sugarcosmetics.com', contact: 'https://www.sugarcosmetics.com/pages/contact-us' },
      'sugar cosmetics': { label: 'SUGAR Cosmetics', domain: 'sugarcosmetics.com', contact: 'https://www.sugarcosmetics.com/pages/contact-us' },
  'the souled store': { label: 'The Souled Store', domain: 'thesouledstore.com', contact: 'https://api.thesouledstore.com/contact-us' },
  mamaearth: { label: 'Mamaearth', domain: 'mamaearth.in', contact: 'https://mamaearth.in/policies/contact-information' },
  'lenskart lite': { label: 'Lenskart Lite', domain: 'lenskart.com', contact: 'https://www.lenskart.com/contact-us' },
  bewakoof: { label: 'Bewakoof', domain: 'bewakoof.com', contact: 'https://www.bewakoof.com/contact-us' },
  snitch: { label: 'Snitch', domain: 'snitch.co.in', contact: 'https://www.snitch.co.in/pages/contact-us' },
  plum: { label: 'Plum', domain: 'plumgoodness.com', contact: 'https://plumgoodness.com/pages/contact-us' },
  wakefit: { label: 'Wakefit', domain: 'wakefit.co', contact: 'https://www.wakefit.co/contact-us' },
  'bombay shaving co': { label: 'Bombay Shaving Company', domain: 'bombayshavingcompany.com', contact: 'https://www.bombayshavingcompany.com/pages/contact-us' },
};
function brandInfo(name) {
  const label = String(name || 'Dellivery brand');
  const key = label.toLowerCase().trim();
  const match = brandDirectory[key] || { label, domain: '', contact: '' };
  return { ...match, initials: label.split(/\s+/).map((part) => part[0]).join('').slice(0, 2).toUpperCase(), logo: match.domain ? `https://www.google.com/s2/favicons?domain=${match.domain}&sz=128` : '' };
}

async function load() {
  try {
    const brandQuery = selectedBrand ? `&brand=${encodeURIComponent(selectedBrand)}` : '';
    const [data, summary] = await Promise.all([
      api(`/api/conversations?status=${activeStatus}&q=${encodeURIComponent($('#searchInput').value)}${brandQuery}&page=${activePage}&per_page=${pageSize}`),
      api('/api/metrics'),
    ]);
    activePage = data.page;
    totalPages = data.pages;
    draw(data);
    metrics(summary);
    updatePager();
  } catch (error) { showToast(error.message); }
}

async function loadBrands() {
  const data = await api('/api/brands');
  $('#brandFilter').innerHTML = '<option value="">All companies</option>' + data.items.map((item) => `<option value="${safe(item.brand)}">${safe(item.brand)}</option>`).join('');
  $('#brandFilter').value = selectedBrand;
}

function metrics(m) {
  $('#mContacted').textContent = m.contacted;
  $('#mTotal').textContent = m.total;
  $('#mRescued').textContent = m.rescued;
  $('#mCost').textContent = m.cost_per_rescue_inr == null ? '—' : `₹${m.cost_per_rescue_inr}`;
  $('#mHandoff').textContent = m.handoff;
  $('#mTime').textContent = m.median_minutes < 60 ? `${Math.round(m.median_minutes)}m` : `${(m.median_minutes / 60).toFixed(1)}h`;
  $('#coverageValue').textContent = `${m.rescue_rate}%`;
  $('#contactMeter').style.width = `${Math.min(100, m.total ? (m.contacted / m.total) * 100 : 0)}%`;
}

function draw(data) {
  const rows = data.items;
  $('#queueCount').textContent = data.total;
  $('#shownCount').textContent = rows.length;
  $('#totalCount').textContent = data.total;
  const body = $('#queueBody');
  body.innerHTML = rows.map((x) => `<tr data-id="${safe(x.id)}"><td><div class="shipment-id">${safe(x.awb)}</div><div class="brand-name">${safe(x.brand || '—')}</div></td><td><span class="reason-cell">${safe(prettyReason(x.reason))}</span></td><td><span class="lang-chip">${safe(langLabel(x.language))}</span></td><td><span class="status-chip ${safe(x.status)}">${safe(statusLabel(x.status))}</span></td><td><div class="last-message">${safe(x.last_text || 'Conversation opened')}</div></td><td><span class="open-arrow">›</span></td></tr>`).join('');
  $('#emptyState').classList.toggle('hidden', rows.length > 0);
  body.querySelectorAll('tr').forEach((row) => { row.onclick = () => openDrawer(row.dataset.id); });
}

function updatePager() { $('#pageLabel').textContent = `Page ${activePage} of ${totalPages}`; $('#prevPage').disabled = activePage <= 1; $('#nextPage').disabled = activePage >= totalPages; }

async function openDrawer(id) { selectedId = id; $('#drawer').classList.remove('hidden'); await refreshDrawer(); }

async function refreshDrawer() {
  if (!selectedId) return;
  const x = await api(`/api/conversations/${selectedId}`);
  const c = x.conversation;
  const quick = quickReplies(c.language);
  const automationPaused = ['handoff', 'closed', 'resolved'].includes(c.status);
  const brand = brandInfo(c.brand);
  const brandLogo = brand.contact ? `<a class="brand-logo-link" href="${brand.contact}" target="_blank" rel="noopener noreferrer" title="Open ${safe(brand.label)} contact page"><span class="brand-logo"><img src="${brand.logo}" alt="${safe(brand.label)} logo"><b>${safe(brand.initials)}</b></span></a>` : `<span class="brand-logo"><b>${safe(brand.initials)}</b></span>`;
  const brandContact = brand.contact ? `<a class="brand-contact-link" href="${brand.contact}" target="_blank" rel="noopener noreferrer">Contact & support ↗</a>` : '<span class="brand-contact-link muted">Brand contact unavailable</span>';
  const disabled = c.status === 'closed' || c.status === 'resolved' ? 'disabled aria-disabled="true"' : '';
  const ownerAction = c.status === 'handoff' ? '<button class="outline-btn assigned" id="takeoverBtn" disabled>✓ Conversation assigned to you</button>' : c.status === 'resolved' || c.status === 'closed' ? '<button class="outline-btn assigned" id="takeoverBtn" disabled>Conversation closed</button>' : '<button class="outline-btn" id="takeoverBtn">↗ Take over conversation</button>';
  const automationNote = automationPaused ? '<div class="automation-note">Automation is paused. This case is assigned to you; reply to the customer from the chat above.</div>' : '';
  const operatorMode = c.status === 'handoff';
  $('#drawerContent').innerHTML = `<div class="drawer-top"><div class="drawer-brand-head">${brandLogo}<div><div class="drawer-awb">${safe(c.awb)}</div><div class="drawer-title">${safe(brand.label)}</div>${brandContact}</div></div><button id="drawerClose" aria-label="Close conversation">×</button></div><div class="drawer-body"><div class="drawer-meta">${safe(prettyReason(c.reason))} · ${safe(langLabel(c.language))} · <span class="status-chip ${safe(c.status)}">${safe(statusLabel(c.status))}</span></div><div class="chat-card"><div class="chat-head"><div class="chat-icon">✦</div><div><b>Customer conversation</b><small>WhatsApp-style web chat · ${safe(langLabel(c.language))}</small></div></div><div class="chat-messages">${x.messages.map((m) => `<div class="bubble ${safe(m.direction)}">${safe(m.text)}</div>`).join('')}</div><form class="chat-form" id="chatForm"><input id="chatInput" placeholder="${operatorMode ? 'Reply to the customer…' : safe(quick.replyPlaceholder)}" autocomplete="off" ${c.opted_out || c.status === 'closed' || c.status === 'resolved' ? 'disabled' : ''}><button ${c.opted_out || c.status === 'closed' || c.status === 'resolved' ? 'disabled' : ''}>${operatorMode ? safe(quick.operatorSend || 'Send reply') : safe(quick.send)}</button></form><div class="action-row"><button class="outline-btn quick" data-action="reattempt_tomorrow" ${disabled}>${safe(quick.tomorrowLabel)}</button><button class="outline-btn quick" data-action="prepaid" ${disabled}>${safe(quick.prepaidLabel)}</button><button class="outline-btn quick" data-action="human">${safe(quick.humanLabel)}</button><a class="outline-btn" href="/chat/${safe(c.id)}" target="_blank" rel="noopener">↗ Open customer view</a></div></div><div class="action-row">${ownerAction}${c.status === 'active' && !c.reminder_sent ? '<button class="outline-btn" id="reminderBtn">◷ Send one reminder</button>' : ''}</div>${automationNote}<div class="timeline"><h4>Shipment timeline</h4>${x.timeline.length ? x.timeline.map((t) => `<div class="time-item"><i></i><div>${safe(t.detail)}<time>${new Date(t.created_at).toLocaleString()}</time></div></div>`).join('') : '<div class="time-item"><i></i><div>Conversation created<time>Just now</time></div></div>'}</div></div>`;

  $('#drawerClose').onclick = closeDrawer;
  $('#chatForm').onsubmit = async (event) => {
    event.preventDefault();
    const text = $('#chatInput').value.trim();
    if (!text) return;
    try { await api(`/api/conversations/${selectedId}/${operatorMode ? 'operator-messages' : 'messages'}`, { method: 'POST', body: JSON.stringify({ text }) }); await refreshDrawer(); await load(); } catch (error) { showToast(error.message); }
  };
  document.querySelectorAll('.quick').forEach((button) => { button.onclick = async () => { try { if (button.dataset.action === 'human') { await api(`/api/conversations/${selectedId}/takeover`, { method: 'POST', body: JSON.stringify({ note: 'Operator requested human takeover' }) }); showToast('Conversation assigned to you'); } else { await api(`/api/conversations/${selectedId}/operator-actions`, { method: 'POST', body: JSON.stringify({ action: button.dataset.action }) }); showToast('Confirmation sent to customer'); } await refreshDrawer(); await load(); } catch (error) { showToast(error.message); } }; });
  if (!automationPaused) $('#takeoverBtn').onclick = async () => { try { await api(`/api/conversations/${selectedId}/takeover`, { method: 'POST', body: JSON.stringify({ note: 'Ops desk took over from console' }) }); showToast('Conversation assigned to you'); await refreshDrawer(); await load(); } catch (error) { showToast(error.message); } };
  const reminderButton = $('#reminderBtn');
  if (reminderButton) reminderButton.onclick = async () => { try { const result = await api(`/api/conversations/${selectedId}/reminder`, { method: 'POST' }); showToast(result.sent ? 'Reminder sent; conversation moved to ops' : 'Reminder already sent or unavailable'); await refreshDrawer(); await load(); } catch (error) { showToast(error.message); } };
}

function closeDrawer() { $('#drawer').classList.add('hidden'); selectedId = null; }

$('#drawerShade').onclick = closeDrawer;
$('#settingsBtn').onclick = async () => { $('#brandModal').classList.remove('hidden'); $('#brandConfigError').textContent=''; const data=await api('/api/brands'); $('#configBrand').innerHTML=data.items.map(b=>`<option value="${safe(b.brand)}">${safe(b.brand)}</option>`).join(''); if(data.items.length) await loadBrandConfig(); };
$('#brandClose').onclick=()=>$('#brandModal').classList.add('hidden');
$('#configBrand').onchange=loadBrandConfig;
async function loadBrandConfig(){const brand=$('#configBrand').value;if(!brand)return;const c=await api(`/api/brands/${encodeURIComponent(brand)}/config`);$('#configTone').value=c.tone;for(const id of ['configLanguages','configActions']){const key=id==='configLanguages'?'languages':'allowed_actions';Array.from($(`#${id}`).options).forEach(o=>o.selected=c[key].includes(o.value));}}
$('#saveBrandConfig').onclick=async()=>{try{const brand=$('#configBrand').value;if(!brand)throw Error('Sync TMS or load a company first.');const config={tone:$('#configTone').value,languages:Array.from($('#configLanguages').selectedOptions,o=>o.value),allowed_actions:Array.from($('#configActions').selectedOptions,o=>o.value)};await api(`/api/brands/${encodeURIComponent(brand)}/config`,{method:'PUT',body:JSON.stringify(config)});showToast('Brand policy saved');$('#brandModal').classList.add('hidden');}catch(e){$('#brandConfigError').textContent=e.message;}};
$('#closeModal').onclick = () => $('#modal').classList.add('hidden');
$('#newChatBtn').onclick = () => { $('#modal').classList.remove('hidden'); $('#awbInput').focus(); };
$('#startBtn').onclick = async () => {
  const awb = $('#awbInput').value.trim();
  const key = $('#keyInput').value.trim();
  $('#modalError').textContent = '';
  if (!awb || !key) { $('#modalError').textContent = 'Enter both the AWB and sandbox key.'; return; }
  try { const result = await api('/api/eval/conversations', { method: 'POST', body: JSON.stringify({ awb, tms_api_key: key }) }); $('#modal').classList.add('hidden'); await load(); await openDrawer(result.conversation_id); showToast('Customer conversation opened'); } catch (error) { $('#modalError').textContent = error.message; }
};
$('#pollBtn').onclick = async () => {
  try { const key = $('#keyInput').value.trim(); const result = await api('/api/poll', { method: 'POST', headers: key ? { Authorization: `Bearer ${key}` } : {}, body: '{}' }); showToast(result.status === 'started' ? 'TMS sync started · queue will update shortly' : result.status === 'running' ? 'TMS sync already running' : `Sync complete · ${result.created} new conversations`); load(); } catch (error) { showToast(error.message); }
};
document.querySelectorAll('.tab').forEach((button) => { button.onclick = () => { document.querySelectorAll('.tab').forEach((tab) => tab.classList.remove('selected')); button.classList.add('selected'); activeStatus = button.dataset.status; activePage = 1; load(); }; });
let searchTimer;
$('#searchInput').oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => { activePage = 1; load(); }, 220); };
$('#pageSize').onchange = () => { pageSize = Number($('#pageSize').value); activePage = 1; load(); };
$('#brandFilter').onchange = () => { selectedBrand = $('#brandFilter').value; activePage = 1; load(); };
$('#prevPage').onclick = () => { if (activePage > 1) { activePage -= 1; load(); } };
$('#nextPage').onclick = () => { if (activePage < totalPages) { activePage += 1; load(); } };
$('#todayLabel').textContent = new Intl.DateTimeFormat('en-IN', { weekday: 'long', day: 'numeric', month: 'short', timeZone: 'Asia/Kolkata' }).format(new Date()).toUpperCase();
loadBrands().catch((error) => showToast(error.message));
load();
setInterval(load, 12000);
