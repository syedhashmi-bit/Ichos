// Only in the Windows app; build.py adds it to the page.
new EventSource('/api/alive');  // tells Ichos its window is still open
const el = id => document.getElementById(id);
async function post(url) {
  let res;
  try { res = await fetch(url, {method: 'POST'}); } catch { throw Error('Ichos has stopped. Close this window and open it again.'); }
  const body = res.status === 204 ? {} : await res.json();
  if (!res.ok) throw Error(body.detail);
  return body;
}
addEventListener('ichos-save', async e => {
  const [path, query] = e.detail.split('?');
  el('saved').hidden = false;
  el('savedt').textContent = 'Saving…';
  el('reveal').hidden = true;
  try {
    const s = await post(path.replace(/\/download$/, '').concat('/save', query ? '?' + query : ''));
    el('toast').textContent = '';
    el('savedt').textContent = `Saved ${s.name} in ${s.folder}.`;
    el('reveal').hidden = false;
  } catch (err) { el('savedt').textContent = err.message; }
});
el('reveal').addEventListener('click', () => post('/api/reveal').catch(err => el('savedt').textContent = err.message));
el('upd').addEventListener('click', async () => {
  if (el('upd').dataset.ready) return post('/api/update/open').catch(() => {});
  el('updt').textContent = 'Checking…';
  try {
    const u = await post('/api/update');
    el('updt').textContent = u.newer ? `Version ${u.latest} is available.` : 'You have the latest version.';
    if (u.newer) { el('upd').dataset.ready = '1'; el('upd').textContent = 'Get it'; }
  } catch (err) { el('updt').textContent = err.message; }
});
