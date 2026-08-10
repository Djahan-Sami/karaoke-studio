const $ = (selector) => document.querySelector(selector);
const state = { project: null, polling: null, selectedVariant: 'clean', sourceMode: 'file' };

const welcomeView = $('#welcomeView');
const projectView = $('#projectView');
const uploadForm = $('#uploadForm');
const audioInput = $('#audioInput');
const dropZone = $('#dropZone');
const fileChoice = $('#fileChoice');
const audio = $('#karaokeAudio');

document.querySelectorAll('.source-tab').forEach(button => button.addEventListener('click', () => {
  state.sourceMode = button.dataset.sourceMode;
  document.querySelectorAll('.source-tab').forEach(item => item.classList.toggle('active', item === button));
  $('#fileImportPanel').classList.toggle('hidden', state.sourceMode !== 'file');
  $('#urlImportPanel').classList.toggle('hidden', state.sourceMode !== 'url');
  audioInput.required = state.sourceMode === 'file';
  $('#urlInput').required = state.sourceMode === 'url';
}));

function toast(message) {
  const element = $('#toast');
  element.textContent = message;
  element.classList.remove('hidden');
  setTimeout(() => element.classList.add('hidden'), 3500);
}

function formatTime(seconds) {
  if (!Number.isFinite(seconds)) return '00:00';
  const minutes = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  return `${String(minutes).padStart(2, '0')}:${String(secs).padStart(2, '0')}`;
}

async function api(url, options = {}) {
  const response = await fetch(url, options);
  if (!response.ok) {
    let message = 'Une erreur est survenue.';
    try { message = (await response.json()).detail || message; } catch (_) {}
    throw new Error(message);
  }
  return response.json();
}

async function checkEngine() {
  try {
    const health = await api('/api/health');
    const label = health.demucs && health.whisperx ? 'Moteur IA prêt' : 'Mode prototype';
    $('#engineStatus').classList.toggle('ready', health.ok);
    $('#engineStatus').lastChild.textContent = label;
  } catch (_) {
    $('#engineStatus').lastChild.textContent = 'Moteur indisponible';
  }
}

function showFile(file) {
  if (!file) return;
  fileChoice.textContent = `♪ ${file.name} · ${(file.size / 1024 / 1024).toFixed(1)} Mo`;
  fileChoice.classList.remove('hidden');
  if (!$('#titleInput').value) $('#titleInput').value = file.name.replace(/\.[^.]+$/, '');
}

audioInput.addEventListener('change', () => showFile(audioInput.files[0]));
['dragenter', 'dragover'].forEach(name => dropZone.addEventListener(name, event => {
  event.preventDefault(); dropZone.classList.add('dragging');
}));
['dragleave', 'drop'].forEach(name => dropZone.addEventListener(name, event => {
  event.preventDefault(); dropZone.classList.remove('dragging');
}));
dropZone.addEventListener('drop', event => {
  const files = event.dataTransfer.files;
  if (files.length) {
    audioInput.files = files;
    showFile(files[0]);
  }
});

uploadForm.addEventListener('submit', async event => {
  event.preventDefault();
  if (state.sourceMode === 'file' && !audioInput.files.length) return;
  if (state.sourceMode === 'url' && !$('#rightsInput').checked) {
    return toast('Confirmez que vous êtes autorisé à traiter ce contenu.');
  }
  const button = uploadForm.querySelector('button[type=submit]');
  button.disabled = true;
  button.querySelector('span').textContent = 'Import en cours…';
  try {
    if (state.sourceMode === 'url') {
      state.project = await api('/api/projects/from-url', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          url: $('#urlInput').value,
          title: $('#titleInput').value,
          language: $('#languageInput').value,
          rights_confirmed: $('#rightsInput').checked,
        }),
      });
    } else {
      state.project = await api('/api/projects', { method: 'POST', body: new FormData(uploadForm) });
    }
    history.replaceState({}, '', `/?project=${state.project.id}`);
    welcomeView.classList.add('hidden');
    projectView.classList.remove('hidden');
    renderProject();
    startPolling();
  } catch (error) {
    toast(error.message);
    button.disabled = false;
    button.querySelector('span').textContent = 'Créer mon karaoké';
  }
});

function startPolling() {
  clearInterval(state.polling);
  state.polling = setInterval(loadProject, 1200);
  loadProject();
}

async function loadProject() {
  if (!state.project) return;
  try {
    state.project = await api(`/api/projects/${state.project.id}`);
    renderProject();
    const fidelityDone = !state.project.fidelity_status || ['ready', 'error'].includes(state.project.fidelity_status);
    if ((state.project.status === 'ready' || state.project.status === 'error') && fidelityDone) clearInterval(state.polling);
  } catch (error) { toast(error.message); }
}

const stageOrder = ['import', 'analyse', 'separation', 'transcription', 'subtitles', 'ready'];
function renderProject() {
  const project = state.project;
  $('#projectTitle').textContent = project.title;
  $('#progressMessage').textContent = project.message;
  $('#progressPercent').textContent = `${project.progress || 0}%`;
  $('#progressBar').style.width = `${project.progress || 0}%`;
  const activeIndex = stageOrder.indexOf(project.stage);
  document.querySelectorAll('.steps span').forEach((step, index) => {
    step.classList.toggle('active', index === activeIndex);
    step.classList.toggle('done', index < activeIndex || project.stage === 'ready');
  });

  const warnings = [...new Set(project.warnings || [])];
  $('#warningBox').classList.toggle('hidden', warnings.length === 0);
  $('#warningBox').innerHTML = warnings.map(item => `<div>⚠ ${escapeHtml(item)}</div>`).join('');

  if (project.status === 'ready' || project.status === 'rendering') {
    $('#workspace').classList.remove('hidden');
    const timingBlocked = ['version_mismatch', 'alignment_failed'].includes(project.lyrics_match?.status);
    $('#renderButton').disabled = project.status === 'rendering' || timingBlocked;
    $('#renderButton').title = timingBlocked ? 'Corrigez ou validez d’abord les paroles de cette version.' : '';
    bindMedia(project);
    renderEditor();
    updateKaraoke();
    renderFidelity(project);
  }
  if (project.status === 'error') {
    $('#warningBox').classList.remove('hidden');
    $('#warningBox').innerHTML = `✕ ${escapeHtml(project.message)}`;
  }
  const videoResult = $('#videoResult');
  videoResult.classList.toggle('hidden', !project.output_url);
  if (project.output_url) videoResult.href = project.output_url;
  else videoResult.removeAttribute('href');
}

function bindMedia(project) {
  const selectedSource = state.selectedVariant === 'fidelity'
    ? project.media?.instrumental_fidelity
    : project.media?.instrumental;
  if (selectedSource && audio.dataset.src !== selectedSource) {
    const currentTime = audio.currentTime || 0;
    const wasPlaying = !audio.paused;
    audio.src = selectedSource;
    audio.dataset.src = selectedSource;
    audio.addEventListener('loadedmetadata', () => {
      audio.currentTime = Math.min(currentTime, audio.duration || currentTime);
      if (wasPlaying) audio.play().catch(() => {});
    }, { once: true });
  }
  const links = [
    ['#instrumentalLink', selectedSource],
    ['#vocalsLink', project.media?.vocals],
    ['#srtLink', project.media?.srt],
  ];
  links.forEach(([selector, href]) => {
    const element = $(selector);
    element.classList.toggle('hidden', !href);
    if (href) element.href = href;
  });
  $('#instrumentalLink').textContent = state.selectedVariant === 'fidelity'
    ? 'Instrumental fidèle'
    : 'Instrumental propre';
}

function renderFidelity(project) {
  const ready = Boolean(project.media?.instrumental_fidelity);
  const processing = project.fidelity_status === 'processing';
  const fidelityTab = document.querySelector('[data-variant="fidelity"]');
  fidelityTab.disabled = !ready;
  $('#fidelityBox').classList.toggle('hidden', ready);
  $('#fidelityButton').disabled = processing;
  $('#fidelityButton').textContent = processing
    ? `Analyse en cours… ${project.fidelity_progress || 0}%`
    : project.fidelity_status === 'error' ? 'Réessayer' : 'Générer la version fidèle';
  $('#fidelityMessage').textContent = processing
    ? (project.fidelity_message || 'Création de la version fidèle')
    : project.fidelity_status === 'error'
      ? (project.fidelity_message || 'La génération a échoué.')
      : 'Comparez avec une version qui préserve davantage le mix original.';
  $('#renderButton').textContent = state.selectedVariant === 'fidelity'
    ? 'Exporter la vidéo fidèle'
    : 'Exporter la vidéo';
}

document.querySelectorAll('.variant-button').forEach(button => button.addEventListener('click', () => {
  if (button.disabled) return;
  state.selectedVariant = button.dataset.variant;
  document.querySelectorAll('.variant-button').forEach(item => item.classList.toggle('active', item === button));
  bindMedia(state.project);
  renderFidelity(state.project);
  toast(state.selectedVariant === 'fidelity' ? 'Version fidèle sélectionnée.' : 'Suppression maximale sélectionnée.');
}));

$('#fidelityButton').addEventListener('click', async () => {
  try {
    await api(`/api/projects/${state.project.id}/fidelity`, { method: 'POST' });
    state.project.fidelity_status = 'processing';
    renderFidelity(state.project);
    startPolling();
  } catch (error) { toast(error.message); }
});

function escapeHtml(value) {
  const div = document.createElement('div');
  div.textContent = value ?? '';
  return div.innerHTML.replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}

function renderEditor() {
  const lines = state.project.lyrics || [];
  const match = state.project.lyrics_match || {};
  const matchStatus = $('#lyricsMatchStatus');
  matchStatus.textContent = match.message || 'Les paroles fiables fournissent le texte ; la transcription ne sert que de repère.';
  if (match.source_url) {
    const sourceLink = document.createElement('a');
    sourceLink.href = match.source_url;
    sourceLink.target = '_blank';
    sourceLink.rel = 'noopener noreferrer';
    sourceLink.textContent = 'Voir la source ↗';
    matchStatus.append(' ', sourceLink);
  }
  const suggestions = match.suggested_sources || [];
  $('#lyricsSourceLinks').classList.toggle('hidden', suggestions.length === 0);
  $('#lyricsSourceLinks').innerHTML = suggestions.length
    ? `<span>Ouvrir une source puis coller le texte :</span>${suggestions.map(source => `<a href="${escapeHtml(source.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(source.name)} ↗</a>`).join('')}`
    : '';
  const review = state.project.lyrics_alignment_review;
  const timingUnverified = ['version_mismatch', 'alignment_failed'].includes(match.status);
  $('#timingReviewBox').classList.toggle('hidden', !review);
  if (review) {
    $('#timingReviewSummary').textContent = `${review.matched_lines} ligne(s) retrouvée(s) sur ${review.total_lines}. Les lignes ci-dessous n’ont pas été forcées artificiellement dans l’audio.`;
    const unmatched = review.unmatched_lines || [];
    const remaining = Math.max(0, unmatched.length - 8);
    $('#timingReviewLines').innerHTML = unmatched.slice(0, 8).map(line => `<li>${escapeHtml(line)}</li>`).join('')
      + (remaining ? `<li class="more-lines">… et ${remaining} autre(s) ligne(s)</li>` : '');
  }
  $('#emptyLyrics').classList.toggle('hidden', lines.length > 0);
  $('#editorActions').classList.toggle('hidden', lines.length === 0);
  $('#lineCount').textContent = `${lines.length} ligne${lines.length > 1 ? 's' : ''}${timingUnverified ? ' · non vérifié' : ''}`;
  const editor = $('#lyricsEditor');
  if (editor.dataset.version === state.project.updated_at) return;
  editor.dataset.version = state.project.updated_at;
  editor.innerHTML = lines.map((line, index) => `
    <div class="lyric-row ${timingUnverified ? 'timing-unverified' : (line.timing_status === 'review' ? 'timing-review' : '')}" data-index="${index}" title="${timingUnverified ? 'Timing non vérifié pour cette version' : escapeHtml((line.timing_issues || []).join(' · '))}">
      <input class="time start" type="number" min="0" step="0.1" value="${Number(line.start || 0).toFixed(1)}" aria-label="Début">
      <input class="time end" type="number" min="0" step="0.1" value="${Number(line.end || 0).toFixed(1)}" aria-label="Fin">
      <input class="text" type="text" value="${escapeHtml(line.text)}" aria-label="Paroles">
      <button class="delete-line" title="Supprimer">×</button>
    </div>`).join('');
}

function readEditor() {
  return [...document.querySelectorAll('.lyric-row')].map(row => {
    const start = Number(row.querySelector('.start').value);
    const end = Number(row.querySelector('.end').value);
    const text = row.querySelector('.text').value.trim();
    const original = state.project?.lyrics?.[Number(row.dataset.index)];
    let words = [];
    if (original?.text === text && original.words?.length) {
      const originalStart = Number(original.start || 0);
      const originalEnd = Number(original.end || originalStart + .1);
      const scale = Math.max(.01, end - start) / Math.max(.01, originalEnd - originalStart);
      words = original.words.map(word => ({
        ...word,
        start: Number((start + (Number(word.start) - originalStart) * scale).toFixed(3)),
        end: Number((start + (Number(word.end) - originalStart) * scale).toFixed(3)),
      }));
    }
    return { start, end, text, words };
  }).filter(line => line.text);
}

$('#lyricsEditor').addEventListener('click', event => {
  if (event.target.classList.contains('delete-line')) event.target.closest('.lyric-row').remove();
});

$('#addLineButton').addEventListener('click', () => {
  const lines = readEditor();
  const start = lines.length ? lines.at(-1).end : audio.currentTime;
  state.project.lyrics = [...lines, { start, end: start + 3, text: '', words: [] }];
  $('#lyricsEditor').dataset.version = '';
  renderEditor();
  $('#lyricsEditor').lastElementChild.querySelector('.text').focus();
});

async function saveLyrics(lines = readEditor(), validateTiming = false, updateInterface = true) {
  try {
    state.project = await api(`/api/projects/${state.project.id}/lyrics`, {
      method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ lines, validate_timing: validateTiming }),
    });
    if (updateInterface) renderProject();
    toast('Paroles enregistrées.');
    return true;
  } catch (error) {
    toast(error.message);
    return false;
  }
}

$('#saveLyricsButton').addEventListener('click', () => saveLyrics());
$('#onlineLyricsButton').addEventListener('click', async () => {
  const button = $('#onlineLyricsButton');
  button.disabled = true;
  button.textContent = 'Recherche…';
  try {
    state.project = await api(`/api/projects/${state.project.id}/lyrics/online`, { method: 'POST' });
    $('#lyricsEditor').dataset.version = '';
    renderProject();
    const match = state.project.lyrics_match || {};
    toast(match.message || 'Recherche terminée.');
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; button.textContent = 'Chercher en ligne'; }
});

$('#pasteMatchButton').addEventListener('click', () => {
  $('#pasteMatchBox').classList.remove('hidden');
  $('#pasteMatchButton').setAttribute('aria-expanded', 'true');
  $('#trustedLyricsInput').focus();
});
$('#lyricsSettingsButton').addEventListener('click', async () => {
  $('#lyricsSettingsBox').classList.remove('hidden');
  $('#musixmatchKeyInput').value = '';
  try {
    const settings = await api('/api/lyrics/settings');
    $('#musixmatchSettingsStatus').textContent = settings.musixmatch_configured
      ? `Musixmatch est configuré (${settings.musixmatch_key_hint}). Collez une nouvelle clé pour la remplacer.`
      : 'Musixmatch n’est pas encore configuré. La clé restera dans votre profil Windows local.';
  } catch (error) { toast(error.message); }
});
$('#cancelLyricsSettingsButton').addEventListener('click', () => $('#lyricsSettingsBox').classList.add('hidden'));
$('#saveLyricsSettingsButton').addEventListener('click', async () => {
  const key = $('#musixmatchKeyInput').value.trim();
  if (!key) return toast('Collez une clé Musixmatch.');
  const button = $('#saveLyricsSettingsButton');
  button.disabled = true;
  try {
    const settings = await api('/api/lyrics/settings', {
      method: 'PUT', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ musixmatch_api_key: key }),
    });
    $('#lyricsSettingsBox').classList.add('hidden');
    toast(`Musixmatch configuré (${settings.musixmatch_key_hint}).`);
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
});
$('#cancelMatchButton').addEventListener('click', () => {
  $('#pasteMatchBox').classList.add('hidden');
  $('#pasteMatchButton').setAttribute('aria-expanded', 'false');
});
$('#reviewLyricsButton').addEventListener('click', () => {
  $('#trustedLyricsInput').value = state.project.trusted_lyrics_text || '';
  $('#pasteMatchBox').classList.remove('hidden');
  $('#pasteMatchButton').setAttribute('aria-expanded', 'true');
  $('#trustedLyricsInput').focus();
});
$('#validateTimingButton').addEventListener('click', async () => {
  const button = $('#validateTimingButton');
  button.disabled = true;
  try {
    await saveLyrics(readEditor(), true);
    toast('Timing validé manuellement. L’export est maintenant disponible.');
  } finally { button.disabled = false; }
});
$('#applyMatchButton').addEventListener('click', async () => {
  const text = $('#trustedLyricsInput').value.trim();
  if (!text) return toast('Collez d’abord les paroles exactes de cette version.');
  const button = $('#applyMatchButton');
  const idleLabel = button.textContent;
  button.disabled = true;
  button.textContent = 'Analyse globale en cours…';
  try {
    state.project = await api(`/api/projects/${state.project.id}/lyrics/match`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
    });
    $('#lyricsEditor').dataset.version = '';
    $('#pasteMatchBox').classList.add('hidden');
    $('#pasteMatchButton').setAttribute('aria-expanded', 'false');
    renderProject();
    toast(state.project.lyrics_match?.message || 'Paroles réalignées.');
  } catch (error) { toast(error.message); }
  finally {
    button.disabled = false;
    button.textContent = idleLabel;
  }
});
$('#distributeButton').addEventListener('click', () => {
  const texts = $('#pasteLyrics').value.split(/\r?\n/).map(line => line.trim()).filter(Boolean);
  if (!texts.length) return toast('Collez au moins une ligne de paroles.');
  const duration = state.project.audio?.duration || audio.duration || texts.length * 4;
  const intro = Math.min(8, duration * .08);
  const available = Math.max(texts.length * 2, duration - intro - 3);
  const slot = available / texts.length;
  const lines = texts.map((text, index) => ({
    text, start: Number((intro + index * slot).toFixed(2)),
    end: Number((intro + (index + 1) * slot - .15).toFixed(2)), words: [],
  }));
  saveLyrics(lines);
});

audio.addEventListener('timeupdate', updateKaraoke);
audio.addEventListener('loadedmetadata', updateKaraoke);
let karaokeAnimationFrame = null;
function stopKaraokeAnimation() {
  if (karaokeAnimationFrame) cancelAnimationFrame(karaokeAnimationFrame);
  karaokeAnimationFrame = null;
}
function startKaraokeAnimation() {
  stopKaraokeAnimation();
  const tick = () => {
    updateKaraoke();
    if (!audio.paused && !audio.ended) karaokeAnimationFrame = requestAnimationFrame(tick);
  };
  tick();
}
audio.addEventListener('play', startKaraokeAnimation);
audio.addEventListener('pause', stopKaraokeAnimation);
audio.addEventListener('ended', stopKaraokeAnimation);
function updateKaraoke() {
  const lines = state.project?.lyrics || [];
  const time = audio.currentTime;
  const index = lines.findIndex(line => time >= line.start && time < line.end);
  const currentIndex = index >= 0 ? index : lines.findLastIndex(line => line.start <= time);
  const current = lines[currentIndex];
  const next = lines[currentIndex + 1];
  $('#previousLine').textContent = lines[currentIndex - 1]?.text || '';
  const nextLine = $('#nextLine');
  nextLine.textContent = next?.text || '';
  const secondsUntilNext = next ? Number(next.start) - time : Infinity;
  const cueProgress = Math.max(0, Math.min(1, 1 - secondsUntilNext / 2));
  nextLine.classList.toggle('cueing', secondsUntilNext >= 0 && secondsUntilNext <= 2);
  nextLine.style.setProperty('--cue-progress', `${cueProgress * 100}%`);
  if (current) {
    if (current.words?.length) {
      $('#currentLine').innerHTML = current.words.map(word => {
        const progress = Math.max(0, Math.min(1, (time - Number(word.start)) / Math.max(.03, Number(word.end) - Number(word.start))));
        return `<span class="word" style="--word-progress:${progress * 100}%">${escapeHtml(word.text)}</span>`;
      }).join(' ');
    } else {
      const progress = Math.max(0, Math.min(1, (time - current.start) / Math.max(.1, current.end - current.start)));
      $('#currentLine').innerHTML = `<span style="background:linear-gradient(90deg,var(--yellow) ${progress * 100}%,#e4e7ef ${progress * 100}%);background-clip:text;-webkit-background-clip:text;color:transparent">${escapeHtml(current.text)}</span>`;
    }
  } else $('#currentLine').textContent = lines.length ? '♪ ♪ ♪' : 'Ajoutez des paroles pour commencer';
  $('#timeDisplay').textContent = `${formatTime(time)} / ${formatTime(audio.duration)}`;
  document.querySelectorAll('.lyric-row').forEach((row, rowIndex) => row.classList.toggle('active', rowIndex === currentIndex));
}

$('#renderButton').addEventListener('click', async () => {
  if (['version_mismatch', 'alignment_failed'].includes(state.project.lyrics_match?.status)) {
    return toast('Corrigez ou validez d’abord les paroles de cette version.');
  }
  const renderButton = $('#renderButton');
  renderButton.disabled = true;
  $('#videoResult').classList.add('hidden');
  $('#videoResult').removeAttribute('href');
  try {
    const saved = await saveLyrics(readEditor(), false, false);
    if (!saved) {
      renderButton.disabled = false;
      return;
    }
    renderButton.disabled = true;
    $('#videoResult').classList.add('hidden');
    $('#videoResult').removeAttribute('href');
    await api(`/api/projects/${state.project.id}/render?variant=${state.selectedVariant}`, { method: 'POST' });
    startPolling();
    toast('Export vidéo lancé.');
  } catch (error) {
    renderButton.disabled = false;
    toast(error.message);
  }
});

$('#newProjectButton').addEventListener('click', () => { window.location.href = '/'; });

async function restoreProjectFromUrl() {
  const projectId = new URLSearchParams(window.location.search).get('project');
  if (!projectId) return;
  try {
    state.project = await api(`/api/projects/${projectId}`);
    welcomeView.classList.add('hidden');
    projectView.classList.remove('hidden');
    renderProject();
    const fidelityDone = !state.project.fidelity_status || ['ready', 'error'].includes(state.project.fidelity_status);
    if (state.project.status !== 'ready' || !fidelityDone) startPolling();
  } catch (error) {
    history.replaceState({}, '', '/');
    toast(error.message);
  }
}

checkEngine();
restoreProjectFromUrl();
