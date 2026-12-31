// Moves between pages without reloading, so the 3D scene keeps running and the camera flies to each one.
// Pages are ordinary HTML from the server: with JavaScript off, links and forms still work.
import { createWorld } from './world.js';

const $ = (selector, root = document) => root.querySelector(selector);
const LEVELS = ['', 'Beginner', 'Intermediate', 'Advanced'];
const root = document.documentElement, parser = new DOMParser();

let world = null;
requestAnimationFrame(() => setTimeout(() => { // once the page itself is on screen
  try {
    world = createWorld($('#world'), $('#labels'), pick);
    enter();
  } catch (error) {
    root.classList.add('no-3d');
    console.warn('This browser can’t show the 3D bridge, so the flat one is used instead.', error);
  }
}));

function scroll() {
  if ($('main').dataset.view === 'home') world?.story(scrollY / Math.max(document.body.scrollHeight - innerHeight, 1));
}

function enter() {
  world?.show(JSON.parse($('#state').textContent));
  const one = $('main > [data-skill]'); // a page about one skill
  if (one) world?.focus(one.dataset.skill, Number(one.dataset.level));
  scroll();
}

function notice(text) {
  $('main .flash')?.remove();
  const box = Object.assign(document.createElement('p'), { className: 'flash error', textContent: `Problem: ${text}` });
  box.setAttribute('role', 'alert');
  $('main').prepend(box);
}

// Fetch a page. Returns null, and says so, if the server can't be reached.
async function load(url, options) {
  root.classList.add('loading');
  try {
    const response = await fetch(url, options);
    return { ok: response.ok, url: new URL(response.url), moved: response.redirected, page: parser.parseFromString(await response.text(), 'text/html') };
  } catch {
    notice("The site can't be reached. Check your connection and try again.");
    return null;
  } finally {
    root.classList.remove('loading');
  }
}

// The card beside the bridge follows the skill you choose. With none chosen it shows the next gap.
let chosen = '';
function choose(skill) {
  chosen = skill;
  const cards = [...document.querySelectorAll('.next')], card = cards.find(c => chosen && c.dataset.for === chosen) ?? cards[0];
  for (const c of cards) c.hidden = c !== card;
}

const address = () => location.pathname + location.search;
let shown = address();

function swap(page) {
  chosen = '';
  document.title = page.title;
  $('main', page).classList.toggle('same', $('main', page).dataset.view === $('main').dataset.view); // nothing slides in again
  $('header').replaceWith($('header', page));
  $('main').replaceWith($('main', page));
}

async function visit(url, options = {}, remember = true) {
  const result = await load(url, options);
  if (!result) return;
  if (!$('main', result.page)) { location.href = result.url; return; }
  swap(result.page);
  const hash = new URL(url, location).hash || result.url.hash;
  // A form that answers without redirecting has no address of its own to go back to.
  if (remember && (!options.method || result.moved)) {
    const next = result.url.pathname + result.url.search;
    if (next === shown) history.replaceState(history.state, '', next + hash);
    else history.pushState('inside', '', next + hash); // so "Go back" knows there is a page of ours to return to
  }
  shown = address();
  const target = hash && document.getElementById(hash.slice(1));
  if (target) target.scrollIntoView(); else scrollTo(0, 0);
  $('main').focus({ preventScroll: true });
  enter();
}

document.addEventListener('click', event => {
  const place = event.target.closest('#labels [data-job]')?.dataset.job; // a tower in the city, or its name
  if (place) {
    const listed = [...document.querySelectorAll('main [data-job]')].find(b => b.dataset.job === place);
    if (listed) listed.click(); else visit(`${$('.search').action}?q=${encodeURIComponent(place)}`);
  }
  const link = event.target.closest('a[href]'), skill = event.target.closest('main[data-view=bridge] form.skill');
  const back = event.target.closest('[data-choose]');
  if (back || (skill && !link)) {
    choose(back ? '' : skill.elements.name.value);
    world?.focus(chosen);
  }
  if (!link || event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  if (link.target || link.origin !== location.origin || (link.hash && link.pathname === location.pathname)) return;
  event.preventDefault();
  if ('back' in link.dataset && history.state === 'inside') history.back();
  else visit(link.href);
});

let sending = false;
document.addEventListener('submit', async event => {
  const form = event.target, file = $('input[type=file]', form)?.files[0];
  event.preventDefault();
  if (sending) return;
  if (file?.size > 5 * 1024 * 1024) { notice('That file is over 5 MB. Upload a smaller one.'); return; }
  sending = true;
  try {
    const data = new FormData(form, event.submitter);
    if (form.method === 'get') await visit(`${form.action}?${new URLSearchParams(data)}`);
    else await visit(form.action, { method: 'POST', body: data });
  } finally {
    sending = false;
  }
});

addEventListener('popstate', () => { if (address() !== shown) visit(location.href, {}, false); }); // not for #links
addEventListener('scroll', scroll, { passive: true });

// --- Level buttons: saved as you tap, updating only what changed

let queue = Promise.resolve();
document.addEventListener('change', event => {
  const form = event.target.closest('form[data-live]');
  if (!form) return;
  form.dataset.level = LEVELS.indexOf(event.target.value);
  choose(form.elements.name.value);
  world?.focus(chosen);
  const body = new FormData(form);
  queue = queue.then(async () => {
    const result = await load(form.action, { method: 'POST', body });
    if (!result) return;
    if (!result.ok || $('.flash.error', result.page)) { swap(result.page); enter(); return; } // it wasn't saved
    for (const part of document.querySelectorAll('[data-part]')) {
      const fresh = $(`[data-part="${part.dataset.part}"]`, result.page);
      if (fresh) part.replaceWith(fresh); else part.remove(); // the next gap has moved on, so its cards have too
    }
    for (const fresh of result.page.querySelectorAll('.next')) {
      if (!$(`[data-part="${fresh.dataset.part}"]`)) $('main').append(fresh);
    }
    choose(chosen);
    world?.show(JSON.parse($('#state').textContent));
  });
});

function pick(skill, level) { // a piece of the bridge was tapped
  const form = [...document.querySelectorAll('form[data-live]')].find(f => f.elements.name.value === skill);
  if (!form) return;
  form.elements.level.value = LEVELS[level];
  form.elements.level[level].dispatchEvent(new Event('change', { bubbles: true }));
  form.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

// --- Pointing at things lights them up in the scene

function point(event) {
  const course = event.target.closest?.('[data-skill]') ?? $('main > [data-skill]'), job = event.target.closest?.('[data-job]');
  if ($('main').dataset.view === 'courses') world?.focus(course?.dataset.skill, Number(course?.dataset.level));
  if ($('main').dataset.view === 'jobs' && event.target.id !== 'world') world?.destination(job?.dataset.job); // the scene knows its own towers
}
document.addEventListener('pointerover', point);
document.addEventListener('focusin', point);
