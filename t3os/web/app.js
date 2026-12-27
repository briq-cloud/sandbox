import RFB from '/_t3os/novnc/core/rfb.js';

const viewOnly = document.documentElement.dataset.mode === 'view';
const main = document.querySelector('main');
const template = document.querySelector('template');
const setup = document.querySelector('.setup');
const t3 = document.querySelector('.t3');
const tiles = new Map();
let held = null;

document.querySelector('.mode').hidden = !viewOnly;
t3.hidden = viewOnly;

function connect(tile) {
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  const rfb = new RFB(tile.view, `${scheme}://${location.host}/_t3os/vnc/${tile.id}`, {
    wsProtocols: ['binary'],
  });
  rfb.scaleViewport = true;
  rfb.background = 'transparent';
  rfb.viewOnly = held !== tile;
  rfb.focusOnClick = held === tile;
  tile.element.classList.remove('live');
  rfb.addEventListener('connect', () => tile.element.classList.add('live'));
  rfb.addEventListener('disconnect', () => {
    tile.element.classList.remove('live');
    setTimeout(() => {
      if (tiles.get(tile.id) === tile && tile.rfb === rfb) connect(tile);
    }, 2000);
  });
  tile.rfb = rfb;
}

function hold(tile) {
  if (held) release();
  held = tile;
  tile.element.classList.add('held');
  tile.button.textContent = 'Release';
  if (tile.rfb) {
    tile.rfb.viewOnly = false;
    tile.rfb.focusOnClick = true;
    tile.rfb.focus();
  }
}

function release() {
  if (!held) return;
  held.element.classList.remove('held');
  held.button.textContent = 'Take over';
  if (held.rfb) {
    held.rfb.viewOnly = true;
    held.rfb.focusOnClick = false;
    held.rfb.blur();
  }
  held = null;
}

function add(screen) {
  const element = template.content.firstElementChild.cloneNode(true);
  const tile = {
    id: screen.id,
    element,
    view: element.querySelector('.view'),
    button: element.querySelector('.take'),
  };
  tile.button.hidden = viewOnly;
  tile.button.addEventListener('click', () => (held === tile ? release() : hold(tile)));
  if (!viewOnly) tile.view.addEventListener('dblclick', () => held !== tile && hold(tile));
  tiles.set(screen.id, tile);
  main.append(element);
  connect(tile);
  return tile;
}

function remove(tile) {
  if (held === tile) release();
  tiles.delete(tile.id);
  tile.rfb?.disconnect();
  tile.element.remove();
}

async function refresh() {
  try {
    const response = await fetch('/_t3os/api/state', { cache: 'no-store' });
    if (!response.ok) return;
    const state = await response.json();
    const ids = new Set(state.screens.map((s) => s.id));
    for (const tile of [...tiles.values()]) if (!ids.has(tile.id)) remove(tile);
    for (const screen of state.screens) {
      const tile = tiles.get(screen.id) ?? add(screen);
      const label = screen.id === 'main' ? screen.label : `${screen.label} · screen ${screen.id}`;
      tile.element.querySelector('h2').textContent = label;
    }
    document.querySelector('.waiting').hidden = state.screens.length > 1;
    t3.querySelector('button').disabled = state.steps['T3 Code'] !== 'ready';
    const open = Object.entries(state.steps).filter(([, status]) => status !== 'ready');
    setup.hidden = open.length === 0;
    setup.replaceChildren(
      ...open.map(([name, status]) => {
        const item = document.createElement('li');
        item.textContent = `${name}: ${status}`;
        item.classList.toggle('failed', status === 'failed');
        return item;
      }),
    );
  } catch {
    // the briq is asleep or waking: the next round asks again
  }
}

await refresh();
setInterval(() => document.visibilityState === 'visible' && refresh(), 2000);
