import { costBreakdown, costLabel } from './cost.js';

const el = id => document.getElementById(id);
const filters = el('filters');
const dateTime = new Intl.DateTimeFormat(undefined, {dateStyle: 'medium', timeStyle: 'short'});
let activeRequest;
let page = 0;
let pageCursors = [null];
let applied = new URLSearchParams();

function node(tag, text, className) {
  const item = document.createElement(tag);
  item.textContent = text;
  if (className) item.className = className;
  return item;
}

function amount(row) {
  return costLabel(row.known_usd, row.unpriced_calls, row.calls);
}

function description(row) {
  const mode = row.mode === 'simulator' ? 'Simulator' : 'Live';
  return [dateTime.format(new Date(row.started_at)), mode, row.model, row.turns + (row.turns === 1 ? ' turn' : ' turns')].join(' · ');
}

function sessionRow(row) {
  const link = document.createElement('a');
  link.className = 'history-row';
  link.href = '#analytics/' + row.id;
  const info = document.createElement('div');
  info.append(node('b', row.title || 'Untitled conversation'), node('small', description(row)),
              node('code', row.id));
  link.append(info, node('span', amount(row), 'row-amount'));
  return link;
}

function showDetail(data) {
  const session = data.session;
  const content = document.createDocumentFragment();
  content.append(node('h2', session.title || 'Untitled conversation'),
    node('small', description(session)), node('code', session.id));
  for (const turn of data.turns) {
    const entry = node('article', '', 'history-turn');
    entry.append(node('b', 'You'), node('p', turn.user_text || 'Transcript unavailable'),
      node('b', 'Jarvis'), node('p', turn.assistant_text || 'No reply recorded'));
    if (turn.status !== 'completed') entry.append(node('small', 'Turn status · ' + turn.status));
    entry.append(costBreakdown(turn.calls, turn.turn_known_usd));
    content.append(entry);
  }
  if (!data.turns.length) content.append(node('p', 'No turns in this conversation.'));
  el('overall-cost').textContent = amount(session);
  el('transcript').replaceChildren(content);
}

async function load(targetPage = page) {
  activeRequest?.abort();
  const controller = activeRequest = new AbortController();
  const sessionId = location.hash.slice('#analytics/'.length);
  const status = el(sessionId ? 'transcript' : 'list-status');
  const pager = el('history-pages');
  const previous = el('previous-page');
  const next = el('next-page');
  previous.disabled = true;
  next.disabled = true;
  status.textContent = 'Loading…';
  try {
    const query = new URLSearchParams(applied);
    if (pageCursors[targetPage]) query.set('cursor', pageCursors[targetPage]);
    const path = sessionId ? '/' + encodeURIComponent(sessionId) : '?' + query;
    const response = await fetch('/api/analytics/sessions' + path, {signal: controller.signal, cache: 'no-store'});
    if (!response.ok) throw Error(response.status === 404 ? 'Conversation not found.' : 'Could not load conversation history.');
    const data = await response.json();
    if (controller.signal.aborted) return;
    if (sessionId) {
      showDetail(data);
    } else {
      el('overall-cost').textContent = amount(data.overall);
      el('session-list').replaceChildren(...data.sessions.map(sessionRow));
      page = targetPage;
      pageCursors.length = page + 1;
      if (data.has_more) pageCursors.push(data.sessions.at(-1).id);
      status.textContent = data.sessions.length ? '' : 'No conversations match these filters.';
      el('page-label').textContent = data.total_pages ? `Page ${page + 1} of ${data.total_pages}` : '';
      pager.hidden = !data.sessions.length && page === 0;
    }
  } catch (error) {
    if (controller.signal.aborted) return;
    status.textContent = error.message;
  } finally {
    if (!controller.signal.aborted) {
      previous.disabled = page === 0;
      next.disabled = page + 1 >= pageCursors.length;
    }
  }
}

function route() {
  const history = location.hash === '#analytics' || location.hash.startsWith('#analytics/');
  el('analytics').hidden = !history;
  el('conversation').hidden = history;
  el(history ? 'nav-conversation' : 'nav-analytics').removeAttribute('aria-current');
  el(history ? 'nav-analytics' : 'nav-conversation').setAttribute('aria-current', 'page');
  if (!history) { activeRequest?.abort(); return; }
  const detail = location.hash.startsWith('#analytics/') && location.hash.length > '#analytics/'.length;
  el('history-list').hidden = detail;
  el('history-detail').hidden = !detail;
  el('spend-label').textContent = detail ? 'Estimated session cost' : 'All-time estimated spend';
  el('overall-cost').textContent = '—';
  load();
}

filters.oninput = () => filters.elements.through.setCustomValidity('');
filters.onsubmit = event => {
  event.preventDefault();
  const {mode, from, through, session_id} = filters.elements;
  if (from.value && through.value && from.value > through.value) {
    through.setCustomValidity('Choose an end date on or after the start date.');
    through.reportValidity();
    return;
  }
  applied = new URLSearchParams();
  if (mode.value) applied.set('mode', mode.value);
  if (session_id.value) applied.set('session_id', session_id.value.trim());
  if (from.value) applied.set('start', new Date(from.value + 'T00:00:00').toISOString());
  if (through.value) {
    const end = new Date(through.value + 'T00:00:00');
    end.setDate(end.getDate() + 1);
    applied.set('before', end.toISOString());
  }
  page = 0;
  pageCursors = [null];
  el('session-list').replaceChildren();
  el('history-pages').hidden = true;
  load();
};
el('previous-page').onclick = () => load(page - 1);
el('next-page').onclick = () => load(page + 1);
window.addEventListener('hashchange', route);
route();
