const $ = i => document.getElementById(i);
const esc = s => String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const MAX_MB = Number(document.body.dataset.maxMb);
const MAX_FILES = Number(document.body.dataset.maxFiles);
const PARALLEL = 2;
const SIGNED_OUT = 'You have been signed out. Reload the page to sign in again.';
const F = {
  mp3: {n: 'MP3', c: 'libmp3lame', br: 1, sub: 'anywhere'},
  m4a: {n: 'M4A', c: 'aac', br: 1, sub: 'Apple'},
  wav: {n: 'WAV', c: 'pcm_s16le', sub: 'editing'},
  flac: {n: 'FLAC', c: 'flac', sub: 'lossless'},
  ogg: {n: 'OGG', c: 'libvorbis', br: 1, sub: 'open'},
  opus: {n: 'Opus', c: 'libopus', br: 1, sub: 'tiny'},
};
const RATES = [['', 'Original', ''], ['8000', '8 kHz', 'phone'], ['22050', '22.05 kHz', 'small'], ['44100', '44.1 kHz', 'CD'], ['48000', '48 kHz', 'video']];
const CHANS = [['', 'Original', ''], ['2', 'Stereo', ''], ['1', 'Mono', '']];
const SETS = {'Phone system': {fmt: 'wav', sr: '8000', ch: '1'}, 'Send to anyone': {fmt: 'mp3', br: '192', sr: '', ch: ''}};
const ticks = (name, list) => list.map(([v, t, d]) => `<label class="tick" for="${name}-${v}"><input type="radio" name="${name}" id="${name}-${v}" value="${v}"><span><b>${t}</b>${d ? ` <span>${d}</span>` : ''}</span></label>`).join('');
$('fmts').innerHTML = ticks('fmt', Object.entries(F).map(([k, f]) => [k, f.n, f.sub]));
$('srs').innerHTML = ticks('sr', RATES);
$('chs').innerHTML = ticks('ch', CHANS);
$('brs').innerHTML = ticks('br', [96, 128, 192, 256, 320].map(b => [b, b, '']));
$('sets').innerHTML = Object.keys(SETS).map(n => `<button type="button" data-set="${n}">${n}</button>`).join('');

// ---------- settings ----------
let S = {fmt: 'mp3', br: '192', sr: '', ch: ''};
try { Object.assign(S, JSON.parse(localStorage.getItem('ichos-settings') || '{}')); } catch {}
const DEF = {...S, fmt: 'mp3', br: '192', sr: '', ch: ''};
function applyUI() {
  for (const n of ['fmt', 'br', 'sr', 'ch']) ($(`${n}-${S[n]}`) || $(`${n}-${DEF[n]}`)).checked = true;
}
function readUI() {
  for (const n of ['fmt', 'br', 'sr', 'ch']) S[n] = document.querySelector(`[name=${n}]:checked`).value;
  delete S.ss; delete S.to;  // trim times saved by an older version
  try { localStorage.setItem('ichos-settings', JSON.stringify(S)); } catch {}
}
function params() {
  return {format: S.fmt, bitrate: F[S.fmt].br ? S.br : '192', sample_rate: S.fmt === 'opus' ? '' : S.sr,
          channels: S.ch};
}
const keyOf = p => JSON.stringify(p);
const outName = n => {
  const m = n.match(/^(.+)\.([^.]+)$/) || [, n, ''];
  return m[1] + (m[2].toLowerCase() === S.fmt ? '-converted' : '') + '.' + S.fmt;
};
// PowerShell, the terminal Windows opens; single quotes keep $ and ` in names literal.
const ps = s => `'${s.replaceAll("'", "''")}'`;
const EXTS = '*.mp3,*.wav,*.m4a,*.flac,*.ogg,*.opus,*.aac,*.wma,*.aiff,*.amr,*.mp4,*.mov,*.mkv,*.webm';
let many = false;
function settings() {
  const a = ['-vn', '-c:a', F[S.fmt].c];
  if (F[S.fmt].br) a.push('-b:a', S.br + 'k');
  if (S.fmt === 'opus') a.push('-ar', '48000'); else if (S.sr) a.push('-ar', S.sr);
  if (S.ch) a.push('-ac', S.ch);
  return a.join(' ');
}
function command(name) {
  if (many) return `New-Item -ItemType Directory -Force converted | Out-Null; Get-ChildItem * -File -Include ${EXTS} | ForEach-Object { ffmpeg -hide_banner -loglevel error -n -i $_.FullName ${settings()} "converted\\$($_.BaseName).${S.fmt}" }`;
  return `ffmpeg -i ${ps(name)} ${settings()} ${ps(outName(name))}`;
}
const BIG = ` <a href="${document.getElementById('dl').href}">Get the Windows app</a> to convert it on your PC.`;
const size = b => b < 1e6 ? Math.max(1, b / 1e3).toFixed(0) + ' KB' : (b / 1e6).toFixed(b < 1e8 ? 1 : 0) + ' MB';

// ---------- file list ----------
// row: {id, file, status: ready|waiting|uploading|queued|converting|done|error, pct, key, job, err, xhr}
let rows = [], nid = 0, busy = false, playing = null;
const audio = new Audio();
audio.onended = () => { playing = null; render(); };
const active = r => ['waiting', 'uploading', 'queued', 'converting'].includes(r.status);

function meta(r, stale) {
  if (r.status === 'error') return `<span class="fm e">${esc(r.err)}${r.big ? BIG : ''}</span>`;
  if (r.status === 'done') return `<span class="fm">${esc(r.job.name)} · ${size(r.file.size)} → ${size(r.job.size)}${stale ? ' · settings changed' : ''}${r.job.note ? '<br>' + esc(r.job.note) : ''}</span>`;
  const pct = r.pct == null ? '' : ` ${Math.round(r.pct)}%`;
  return `<span class="fm" id="m${r.id}">${{ready: size(r.file.size) + ' · ready', waiting: 'Waiting…', uploading: 'Uploading…' + pct,
    queued: 'Waiting for a free slot…', converting: 'Converting…' + pct}[r.status]}</span>`;
}
function render() {
  const k = keyOf(params()), todo = rows.filter(r => !active(r) && !r.fixed && r.key !== k).length;
  const focus = document.activeElement?.dataset?.a && {...document.activeElement.dataset};
  $('list').innerHTML = rows.map(r => {
    const done = r.status === 'done';
    return `<li><div><div class="fn">${esc(r.file.name)}</div>${meta(r, r.key !== k)}</div><div class="row">${done ?
      `<button type="button" data-a="play" data-id="${r.id}">${playing === r.id ? 'Pause' : 'Play'}</button><button type="button" class="dark" data-a="save" data-id="${r.id}">Save</button>` : ''
    }<button type="button" class="x" data-a="rm" data-id="${r.id}" aria-label="Remove ${esc(r.file.name)}">×</button></div>${active(r) ?
      `<div class="prog ${r.status === 'uploading' ? 'up' : ''} ${r.status === 'converting' && r.pct == null ? 'wait' : ''}"><b ${r.pct == null ? '' : `style="width:${r.pct}%"`} id="p${r.id}"></b></div>` : ''}</li>`;
  }).join('');
  if (focus) document.querySelector(`[data-a="${focus.a}"][data-id="${focus.id}"]`)?.focus();
  $('empty').hidden = rows.length > 0;
  $('go').disabled = busy || !todo;
  $('go').textContent = busy ? 'Converting…' : todo ? `Convert ${todo} file${todo > 1 ? 's' : ''}` : 'Convert';
  $('all').hidden = rows.filter(r => r.status === 'done').length < 2;
  $('clr').hidden = !rows.length;
  $('cmdt').textContent = command(rows[0]?.file.name || 'input.wav');
  $('cmdh').textContent = many ? `Converts every audio and video file in the folder into a new folder called converted. Existing files there are kept.`
    : rows[0] ? `For ${rows[0].file.name}, with your settings. Change the name if needed.` : 'With your settings. Change input.wav to your file\'s name.';
  const opus = S.fmt === 'opus';
  $('qual').hidden = !F[S.fmt].br;
  $('rates').disabled = opus;
  $('rates').title = opus ? 'Opus is always 48 kHz' : '';
  const label = (list, v) => v ? ' ' + list.find(x => x[0] === v)[1] : '';
  $('spine').textContent = `${rows.length ? `${rows.length} recording${rows.length > 1 ? 's' : ''}, ` : ''}${F[S.fmt].n}${label(RATES, opus ? '48000' : S.sr)}${label(CHANS, S.ch).toLowerCase()}`;
  for (const b of $('sets').children) {
    const on = Object.entries(SETS[b.dataset.set]).every(([k, v]) => S[k] === v);
    b.classList.toggle('dark', on);
    b.setAttribute('aria-pressed', on);
  }
  document.body.classList.toggle('busy', rows.some(r => r.status === 'converting'));
}
function toast(t) {
  $('toast').textContent = t;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => $('toast').textContent = '', 6000);
}
function add(files) {
  const room = Math.max(0, MAX_FILES - rows.length), extra = files.length - room;
  if (extra > 0) toast(`Only ${MAX_FILES} files at a time, so ${extra} ${extra > 1 ? 'were' : 'was'} not added. Remove some or press Clear first.`);
  for (const file of [...files].slice(0, room)) {
    const r = {id: ++nid, file, status: 'ready', pct: 0, key: null};
    if (!file.size) Object.assign(r, {status: 'error', err: 'That file is empty.'});
    else if (file.size > MAX_MB * 1048576) Object.assign(r, {status: 'error', err: `Too big to upload: the limit is ${MAX_MB} MB.`, big: true});
    r.fixed = r.status === 'error';  // converting again can't help
    rows.push(r);
  }
  render();
}

// ---------- server ----------
const drop = job => { if (job) fetch('/api/jobs/' + job.id, {method: 'DELETE', keepalive: true}).catch(() => {}); };
function upload(r, p) {
  return new Promise((ok, fail) => {
    const x = r.xhr = new XMLHttpRequest();
    x.open('POST', '/api/jobs?' + new URLSearchParams({name: r.file.name, ...p}));
    x.setRequestHeader('Content-Type', 'application/octet-stream');
    x.upload.onprogress = e => { r.pct = e.loaded / e.total * 100; tick(r, 'Uploading…'); };
    x.onload = () => {
      if (x.status === 401) return fail(new Error(SIGNED_OUT));
      let d = {};
      try { d = JSON.parse(x.responseText); } catch {}
      x.status === 201 ? ok(d) : fail(new Error(typeof d.detail === 'string' ? d.detail : `The upload failed (${x.status}).`));
    };
    x.onerror = () => fail(new Error('The upload failed. Check your connection and try again.'));
    x.onabort = () => fail(new Error('Cancelled.'));
    x.send(r.file);
  });
}
function tick(r, label) {
  const b = $('p' + r.id), m = $('m' + r.id);
  if (b) b.style.width = r.pct + '%';
  if (m) m.textContent = `${label} ${Math.round(r.pct)}%`;
}
async function convert(r, p) {
  drop(r.job);
  Object.assign(r, {job: null, status: 'uploading', pct: 0});
  render();
  try {
    r.job = await upload(r, p);
    let misses = 0;
    for (;;) {
      if (!rows.includes(r)) return drop(r.job);
      const {status, percent} = r.job;
      if (status === 'failed') throw new Error(r.job.error);
      if (status === 'done') { r.status = 'done'; break; }
      if (r.status !== status || (r.pct == null) !== (percent == null)) { r.status = status; r.pct = percent; render(); }
      else if (percent != null && status === 'converting') { r.pct = percent; tick(r, 'Converting…'); }
      await new Promise(s => setTimeout(s, 400));
      try {
        const res = await fetch('/api/jobs/' + r.job.id);
        if (res.status === 404) throw Object.assign(new Error('The server restarted. Convert this file again.'), {final: true});
        if (res.status === 401) throw Object.assign(new Error(SIGNED_OUT), {final: true});
        if (!res.ok) throw new Error('The server is not answering.');
        r.job = await res.json();
        misses = 0;
      } catch (e) { if (e.final || ++misses > 10) throw e; }
    }
  } catch (e) {
    r.status = 'error';
    r.err = e.message;
    drop(r.job);
    r.job = null;
  }
}
async function convertAll() {
  if (busy) return;
  busy = true;
  const p = params(), k = keyOf(p), todo = rows.filter(r => !r.fixed && r.key !== k), queue = [...todo];
  if (todo.some(r => r.id === playing)) { audio.pause(); playing = null; }
  for (const r of todo) Object.assign(r, {status: 'waiting', pct: 0});
  render();
  await Promise.all(Array.from({length: PARALLEL}, async () => {
    for (let r; (r = queue.shift());) {
      if (!rows.includes(r)) continue;
      await convert(r, p);
      r.key = r.status === 'done' ? k : null;  // failed files can be tried again
      render();
    }
  }));
  busy = false;
  render();
  const n = todo.filter(r => r.status === 'done' && rows.includes(r)).length;
  if (n) toast(`Converted ${n} file${n > 1 ? 's' : ''}. Press Save to keep ${n > 1 ? 'them' : 'it'}.`);
}
/** Results expire on the server; find out before handing the browser a dead link. */
async function alive(list) {
  const gone = (await Promise.all(list.map(async r => (await fetch('/api/jobs/' + r.job.id)).status === 404 && r))).filter(Boolean);
  for (const r of gone) Object.assign(r, {status: 'ready', key: null, job: null});
  if (gone.length) { render(); toast('Some results have expired on the server. Convert them again.'); }
  return !gone.length;
}
function go(url) {
  const a = document.createElement('a');
  a.href = url;
  a.download = '';
  a.click();
}
async function play(r) {
  if (playing === r.id) { audio.pause(); playing = null; return render(); }
  if (!await alive([r])) return;
  audio.src = `/api/jobs/${r.job.id}/download?inline=1`;
  try { await audio.play(); playing = r.id; } catch { playing = null; toast(`This browser can't play ${F[r.job.name.split('.').pop()].n} here. You can still save it.`); }
  render();
}
function forget(list) {
  for (const r of list) {
    if (playing === r.id) { audio.pause(); playing = null; }
    if (r.status === 'uploading') r.xhr?.abort();
    drop(r.job);
  }
  rows = rows.filter(r => !list.includes(r));
  render();
}

// a short chime made in the page
function sampleWav() {
  const sr = 44100, n = sr * 6, buf = new ArrayBuffer(44 + n * 4), v = new DataView(buf);
  const w = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  w(0, 'RIFF'); v.setUint32(4, 36 + n * 4, true); w(8, 'WAVEfmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 2, true);
  v.setUint32(24, sr, true); v.setUint32(28, sr * 4, true); v.setUint16(32, 4, true); v.setUint16(34, 16, true); w(36, 'data'); v.setUint32(40, n * 4, true);
  for (let i = 0; i < n; i++) {
    const t = i / sr;
    let s = 0;
    [523.25, 659.25, 783.99, 1046.5].forEach((f, j) => { const d = t - j * .9; if (d > 0) s += Math.sin(2 * Math.PI * f * d) * Math.exp(-d * 1.6) * .22; });
    const x = Math.max(-1, Math.min(1, s)) * 32767;
    v.setInt16(44 + i * 4, x, true); v.setInt16(46 + i * 4, x * .9, true);
  }
  return new File([buf], 'sample-chime.wav', {type: 'audio/wav'});
}

// ---------- events ----------
applyUI(); readUI(); render();
$('opts').addEventListener('input', () => { readUI(); render(); });
$('sets').addEventListener('click', e => {
  const set = SETS[e.target.dataset.set];
  if (!set) return;
  Object.assign(S, set);
  applyUI(); readUI(); render();
});
$('pick').addEventListener('change', e => { add(e.target.files); e.target.value = ''; });
$('sample').addEventListener('click', () => add([sampleWav()]));
$('go').addEventListener('click', convertAll);
$('clr').addEventListener('click', () => forget([...rows]));
$('all').addEventListener('click', async () => {
  const d = rows.filter(r => r.status === 'done');
  if (await alive(d)) go('/api/jobs/zip?ids=' + d.map(r => r.job.id).join(','));
});
$('list').addEventListener('click', async e => {
  const b = e.target.closest('button[data-a]'), r = b && rows.find(x => x.id == b.dataset.id);
  if (!r) return;
  if (b.dataset.a === 'rm') forget([r]);
  else if (b.dataset.a === 'play') play(r);
  else if (await alive([r])) go(`/api/jobs/${r.job.id}/download`);
});
for (const [id, on] of [['one', false], ['many', true]]) $(id).addEventListener('click', () => {
  many = on; $('one').setAttribute('aria-pressed', !on); $('many').setAttribute('aria-pressed', on); render();
});
if (!/Windows/.test(navigator.userAgent)) $('app').hidden = true;  // the app is Windows only
$('copy').addEventListener('click', async () => {
  try { await navigator.clipboard.writeText($('cmdt').textContent); $('copyn').textContent = 'Copied.'; }
  catch { $('copyn').textContent = 'Select the text and copy it.'; }
  setTimeout(() => $('copyn').textContent = '', 3000);
});
// Only present when the site runs behind its sign-in service.
fetch('/auth/me').then(r => r.ok && r.json()).then(d => {
  if (d) { $('who').textContent = d.email; $('user').hidden = false; }
}).catch(() => {});
$('out').addEventListener('click', async () => {
  forget([...rows]);
  await fetch('/auth/logout', {method: 'POST'}).catch(() => {});
  location.href = '/auth/login';
});
const dz = document.body;
addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('over'); });
addEventListener('dragleave', e => { if (!e.relatedTarget) dz.classList.remove('over'); });
addEventListener('drop', e => { e.preventDefault(); dz.classList.remove('over'); add(e.dataTransfer.files); });
