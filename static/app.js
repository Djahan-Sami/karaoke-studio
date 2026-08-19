const $ = (selector) => document.querySelector(selector);
const state = {
  project: null,
  polling: null,
  batchProjects: [],
  batchId: null,
  batchPolling: null,
  selectedVariant: 'clean',
  sourceMode: 'file',
  aiSettings: null,
};

const welcomeView = $('#welcomeView');
const projectView = $('#projectView');
const batchView = $('#batchView');
const uploadForm = $('#uploadForm');
const audioInput = $('#audioInput');
const dropZone = $('#dropZone');
const fileChoice = $('#fileChoice');
const audio = $('#karaokeAudio');

function renumberUrlRows() {
  const rows = [...document.querySelectorAll('.url-song-row')];
  rows.forEach((row, index) => {
    row.querySelector('.url-song-number').textContent = `Musique ${index + 1}`;
    row.querySelector('.remove-url-row').classList.toggle('hidden', rows.length === 1);
  });
  const label = state.sourceMode === 'url' && rows.length > 1
    ? `Créer mes ${rows.length} karaokés`
    : 'Créer mon karaoké';
  uploadForm.querySelector('button[type=submit] span').textContent = label;
}

function addUrlRow(values = {}) {
  const row = document.createElement('div');
  row.className = 'url-song-row';
  row.innerHTML = `
    <div class="url-song-heading">
      <strong class="url-song-number"></strong>
      <button class="remove-url-row ghost-button" type="button" aria-label="Retirer cette musique">× Retirer</button>
    </div>
    <div class="url-song-grid">
      <label>Lien YouTube
        <input class="queue-url" type="url" inputmode="url" placeholder="https://www.youtube.com/watch?v=…">
      </label>
      <label>Titre <small>recommandé</small>
        <input class="queue-title" type="text" placeholder="Ex. La cage">
      </label>
      <label>Artiste <small>recommandé</small>
        <input class="queue-artist" type="text" placeholder="Ex. Hugo TSR">
      </label>
    </div>`;
  row.querySelector('.queue-url').value = values.url || '';
  row.querySelector('.queue-title').value = values.title || '';
  row.querySelector('.queue-artist').value = values.artist || '';
  $('#urlQueue').append(row);
  renumberUrlRows();
  if (state.sourceMode === 'url') row.querySelector('.queue-url').focus();
}

$('#addUrlRowButton').addEventListener('click', () => {
  addUrlRow();
});
$('#urlQueue').addEventListener('click', event => {
  const button = event.target.closest('.remove-url-row');
  if (!button) return;
  button.closest('.url-song-row').remove();
  renumberUrlRows();
});
addUrlRow();

document.querySelectorAll('.source-tab').forEach(button => button.addEventListener('click', () => {
  state.sourceMode = button.dataset.sourceMode;
  document.querySelectorAll('.source-tab').forEach(item => item.classList.toggle('active', item === button));
  $('#fileImportPanel').classList.toggle('hidden', state.sourceMode !== 'file');
  $('#urlImportPanel').classList.toggle('hidden', state.sourceMode !== 'url');
  document.querySelectorAll('.single-song-identity').forEach(label => label.classList.toggle('hidden', state.sourceMode === 'url'));
  uploadForm.classList.toggle('url-mode', state.sourceMode === 'url');
  audioInput.required = state.sourceMode === 'file';
  document.querySelectorAll('.queue-url').forEach(input => { input.required = state.sourceMode === 'url'; });
  renumberUrlRows();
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

function friendlyProjectMessage(message) {
  const value = String(message || '');
  if (/WinError\s*5|PermissionError|Accès refusé/i.test(value)) {
    return 'La sauvegarde a été interrompue par Windows. Vous pouvez relancer cette chanson.';
  }
  if (/HTTPSConnectionPool|Read timed out|timed out/i.test(value)) {
    return 'YouTube n’a pas répondu à temps. Vous pouvez relancer l’import.';
  }
  if (/HTTP Error 403|403:\s*Forbidden/i.test(value)) {
    return 'YouTube a refusé temporairement l’accès à cette vidéo. Réessayez plus tard ou avec une autre version.';
  }
  return value;
}

function counted(count, singular, plural = `${singular}s`) {
  return `${count} ${count > 1 ? plural : singular}`;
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

function renderAiPrivacy() {
  const settings = state.aiSettings;
  const externalAudio = settings?.enabled && settings.speech_provider !== 'local';
  $('#privacyNote').textContent = externalAudio
    ? '⌘ Traitement local, sauf le contrôle IA : la voix isolée est envoyée au fournisseur choisi'
    : '⌘ Traitement local — votre musique ne quitte pas cet ordinateur';
}

function toggleAiProviderFields() {
  const speech = $('#aiSpeechProviderInput').value;
  const analysis = $('#aiAnalysisProviderInput').value;
  $('#openAiSettingsFields').classList.toggle('hidden', speech !== 'openai');
  $('#compatibleSettingsFields').classList.toggle('hidden', speech !== 'compatible');
  $('#anthropicSettingsFields').classList.toggle('hidden', analysis !== 'anthropic');
}

function fillAiSettingsForm(settings) {
  $('#aiEnabledInput').checked = Boolean(settings.enabled);
  $('#aiAutomaticInput').checked = Boolean(settings.automatic);
  $('#aiSpeechProviderInput').value = settings.speech_provider || 'openai';
  $('#aiSpeechModelInput').value = settings.speech_model || 'gpt-4o-mini-transcribe';
  $('#aiAnalysisProviderInput').value = settings.analysis_provider || 'local';
  $('#aiAnalysisModelInput').value = settings.analysis_model || 'claude-haiku-4-5';
  $('#compatibleBaseUrlInput').value = settings.compatible_base_url || '';
  $('#compatibleModelInput').value = settings.compatible_model || '';
  $('#aiBudgetInput').value = Number(settings.monthly_budget_usd || 5);
  $('#openAiKeyState').textContent = settings.keys?.openai ? '· clé enregistrée' : '· aucune clé';
  $('#anthropicKeyState').textContent = settings.keys?.anthropic ? '· clé enregistrée' : '· aucune clé';
  $('#compatibleKeyState').textContent = settings.keys?.compatible ? '· clé enregistrée' : '· aucune clé';
  $('#openAiKeyInput').value = '';
  $('#anthropicKeyInput').value = '';
  $('#compatibleKeyInput').value = '';
  const used = Number(settings.usage?.estimated_cost_usd || 0);
  $('#aiUsageStatus').textContent = `${used.toFixed(3)} $ estimé ce mois-ci sur ${Number(settings.monthly_budget_usd || 5).toFixed(2)} $.`;
  toggleAiProviderFields();
}

async function loadAiSettings() {
  try {
    state.aiSettings = await api('/api/ai/settings');
    renderAiPrivacy();
    if (state.project) renderAiReview(state.project);
    return state.aiSettings;
  } catch (_) {
    state.aiSettings = null;
    renderAiPrivacy();
    return null;
  }
}

function readAiSettingsForm() {
  return {
    enabled: $('#aiEnabledInput').checked,
    automatic: $('#aiAutomaticInput').checked,
    speech_provider: $('#aiSpeechProviderInput').value,
    speech_model: $('#aiSpeechModelInput').value,
    analysis_provider: $('#aiAnalysisProviderInput').value,
    analysis_model: $('#aiAnalysisModelInput').value.trim() || 'claude-haiku-4-5',
    compatible_base_url: $('#compatibleBaseUrlInput').value.trim(),
    compatible_model: $('#compatibleModelInput').value.trim(),
    monthly_budget_usd: Number($('#aiBudgetInput').value || 5),
    openai_api_key: $('#openAiKeyInput').value.trim(),
    anthropic_api_key: $('#anthropicKeyInput').value.trim(),
    compatible_api_key: $('#compatibleKeyInput').value.trim(),
  };
}

async function saveAiSettings(closeDialog = true) {
  state.aiSettings = await api('/api/ai/settings', {
    method: 'PUT',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(readAiSettingsForm()),
  });
  fillAiSettingsForm(state.aiSettings);
  renderAiPrivacy();
  if (state.project) renderAiReview(state.project);
  if (closeDialog) $('#aiSettingsDialog').close();
  return state.aiSettings;
}

$('#aiSettingsButton').addEventListener('click', async () => {
  const settings = await loadAiSettings();
  if (!settings) return toast('Les réglages IA sont momentanément indisponibles.');
  fillAiSettingsForm(settings);
  $('#aiSettingsDialog').showModal();
});
$('#closeAiSettingsButton').addEventListener('click', () => $('#aiSettingsDialog').close());
$('#cancelAiSettingsButton').addEventListener('click', () => $('#aiSettingsDialog').close());
$('#aiSpeechProviderInput').addEventListener('change', toggleAiProviderFields);
$('#aiAnalysisProviderInput').addEventListener('change', toggleAiProviderFields);
$('#aiSettingsForm').addEventListener('submit', async event => {
  event.preventDefault();
  const button = $('#saveAiSettingsButton');
  button.disabled = true;
  try {
    await saveAiSettings(true);
    toast('Réglages du contrôle IA enregistrés.');
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
});
document.querySelectorAll('.test-ai-provider').forEach(button => button.addEventListener('click', async () => {
  button.disabled = true;
  const label = button.textContent;
  button.textContent = 'Test…';
  try {
    await saveAiSettings(false);
    const result = await api('/api/ai/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ provider: button.dataset.provider }),
    });
    toast(`${result.provider} répond correctement.`);
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; button.textContent = label; }
}));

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

async function loadOutputFolder() {
  try {
    const result = await api('/api/outputs');
    $('#exportsPath').textContent = result.path;
  } catch (_) {
    $('#exportsPath').textContent = 'Dossier Exports de Karaoke Studio';
  }
}

document.querySelectorAll('[data-open-exports]').forEach(button => button.addEventListener('click', async () => {
  try {
    await api('/api/outputs/open', { method: 'POST' });
  } catch (error) {
    toast(error.message);
  }
}));

async function loadActiveBatches() {
  try {
    const result = await api('/api/batches?active_only=true');
    const batches = result.batches || [];
    $('#activeBatchesPanel').classList.toggle('hidden', batches.length === 0);
    $('#activeBatchCount').textContent = `${batches.length} file${batches.length > 1 ? 's' : ''}`;
    $('#activeBatchesList').innerHTML = batches.map(batch => {
      const attention = batch.status === 'attention';
      const status = attention
        ? [
            batch.errors ? counted(batch.errors, 'erreur') : '',
            batch.needs_review ? `${counted(batch.needs_review, 'projet')} à vérifier` : '',
          ].filter(Boolean).join(' · ')
        : batch.active_title
          ? `${batch.active_title} · ${Number(batch.active_progress || 0)}%`
          : 'Traitement en cours';
      return `<a class="active-batch-card" href="/?batch=${escapeHtml(batch.id)}">
        <div>
          <strong>${attention ? 'File à vérifier' : 'File en cours'}</strong>
          <small>${escapeHtml(status)} · ${batch.completed}/${batch.total} MP4 prêt(s)</small>
        </div>
        <span>Reprendre la file →</span>
      </a>`;
    }).join('');
  } catch (_) {
    $('#activeBatchesPanel').classList.add('hidden');
  }
}

async function loadRecentProjects() {
  try {
    const result = await api('/api/projects?limit=12');
    const projects = result.projects || [];
    $('#recentProjectsPanel').classList.toggle('hidden', projects.length === 0);
    $('#recentProjectCount').textContent = `${projects.length} récent${projects.length > 1 ? 's' : ''}`;
    $('#recentProjectsList').innerHTML = projects.map(project => {
      const active = (!project.batch_id && Boolean(project.pending_action))
        || ['queued', 'importing', 'processing', 'rendering'].includes(project.status)
        || ['queued', 'processing', 'rendering'].includes(project.batch_status);
      const status = project.output_url ? 'MP4 prêt'
        : active ? `${project.message || 'Traitement en cours'} · ${Number(project.progress || 0)}%`
        : project.status === 'error' ? (project.batch_id ? 'Import interrompu · ouvrir pour les détails' : 'Import interrompu · nouvelle tentative possible')
        : project.export_quality?.ready ? 'Prêt à exporter'
        : 'À vérifier avant export';
      return `<div class="active-batch-card recent-project-card">
        <a class="recent-project-main" href="/?project=${escapeHtml(project.id)}" title="${escapeHtml(friendlyProjectMessage(project.message) || project.title)}">
          <strong>${escapeHtml(project.title)}</strong>
          <small>${escapeHtml(status)}</small>
        </a>
        ${project.status === 'error' && !project.batch_id
          ? `<button class="mini-button retry-project" data-project-id="${escapeHtml(project.id)}">Réessayer</button>`
          : `<a class="recent-project-open" href="/?project=${escapeHtml(project.id)}">Ouvrir →</a>`}
      </div>`;
    }).join('');
  } catch (_) {
    $('#recentProjectsPanel').classList.add('hidden');
  }
}

$('#recentProjectsList').addEventListener('click', async event => {
  const button = event.target.closest('.retry-project');
  if (!button) return;
  button.disabled = true;
  try {
    await api(`/api/projects/${button.dataset.projectId}/retry`, { method: 'POST' });
    toast('Nouvelle tentative ajoutée à la file.');
    loadRecentProjects();
  } catch (error) {
    button.disabled = false;
    toast(error.message);
  }
});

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
      const songs = [...document.querySelectorAll('.url-song-row')].map(row => ({
        url: row.querySelector('.queue-url').value.trim(),
        title: row.querySelector('.queue-title').value.trim(),
        artist: row.querySelector('.queue-artist').value.trim(),
      }));
      if (songs.some(song => !song.url)) throw new Error('Ajoutez un lien YouTube pour chaque musique.');
      const endpoint = songs.length > 1 ? '/api/projects/from-urls' : '/api/projects/from-url';
      const payload = songs.length > 1
        ? {
            songs,
            language: $('#languageInput').value,
            rights_confirmed: $('#rightsInput').checked,
          }
        : {
            ...songs[0],
            language: $('#languageInput').value,
            rights_confirmed: $('#rightsInput').checked,
          };
      const result = await api(endpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (songs.length > 1) {
        state.batchId = result.id;
        state.batchProjects = result.projects;
        history.replaceState({}, '', `/?batch=${state.batchId}`);
        welcomeView.classList.add('hidden');
        projectView.classList.add('hidden');
        batchView.classList.remove('hidden');
        renderBatch();
        startBatchPolling();
        return;
      }
      state.project = result;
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
    renumberUrlRows();
  }
});

function startPolling() {
  clearInterval(state.polling);
  state.polling = setInterval(loadProject, 1200);
  loadProject();
}

function batchFinished(project) {
  return Boolean(project.output_url) || ['error', 'needs_review'].includes(project.batch_status);
}

function startBatchPolling() {
  clearInterval(state.batchPolling);
  state.batchPolling = setInterval(loadBatchProjects, 1500);
  loadBatchProjects();
}

async function loadBatchProjects() {
  if (!state.batchId && !state.batchProjects.length) return;
  try {
    if (state.batchId) {
      const batch = await api(`/api/batches/${state.batchId}`);
      state.batchProjects = batch.projects;
    } else {
      state.batchProjects = await Promise.all(
        state.batchProjects.map(project => api(`/api/projects/${project.id}`)),
      );
    }
    renderBatch();
    if (state.batchProjects.every(batchFinished)) clearInterval(state.batchPolling);
  } catch (error) { toast(error.message); }
}

function renderBatch() {
  const projects = state.batchProjects;
  const completed = projects.filter(project => project.output_url).length;
  const errors = projects.filter(project => project.batch_status === 'error').length;
  const reviews = projects.filter(project => project.batch_status === 'needs_review').length;
  const active = projects.find(project => ['queued', 'processing', 'rendering'].includes(project.batch_status));
  $('#retryBatchButton').classList.toggle('hidden', errors === 0 || Boolean(active));
  $('#retryBatchButton').disabled = false;
  $('#batchSummary').textContent = active
    ? `${completed}/${projects.length} MP4 prêt${completed > 1 ? 's' : ''} · ${active.title} est en cours`
    : completed === projects.length
      ? `${counted(completed, 'vidéo')} MP4 prête${completed > 1 ? 's' : ''}`
      : [
          `${completed}/${projects.length} MP4 prêt${completed > 1 ? 's' : ''}`,
          errors ? counted(errors, 'erreur') : '',
          reviews ? `${reviews} à vérifier` : '',
        ].filter(Boolean).join(' · ');
  $('#batchList').innerHTML = projects.map(project => {
    const status = project.output_url ? 'MP4 prêt'
      : project.batch_status === 'queued' ? `En attente · position ${project.queue_position || '?'}`
      : project.batch_status === 'rendering' ? 'Export MP4 en cours'
      : project.batch_status === 'needs_review' ? 'Paroles à vérifier'
      : project.batch_status === 'error' ? 'Erreur'
      : 'Traitement en cours';
    const statusClass = project.output_url ? 'complete'
      : project.batch_status === 'error' ? 'error'
      : project.batch_status === 'needs_review' ? 'review'
      : project.batch_status === 'queued' ? 'queued' : 'active';
    const title = project.title === 'Import YouTube' ? `Musique ${project.batch_index}` : project.title;
    const progress = project.output_url ? 100 : Number(project.progress || 0);
    return `<article class="batch-card ${statusClass}">
      <div class="batch-card-top">
        <div><small>Chanson ${project.batch_index} sur ${project.batch_total}</small><h3>${escapeHtml(title)}</h3></div>
        <span class="batch-status">${escapeHtml(status)}</span>
      </div>
      <p>${escapeHtml(friendlyProjectMessage(project.message) || 'En attente')}</p>
      <div class="batch-progress"><span style="width:${progress}%"></span></div>
      <div class="batch-actions">
        ${project.output_url ? `<a class="batch-download" href="${escapeHtml(project.output_url)}" download>Télécharger le MP4 ↓</a>` : ''}
        ${project.batch_status !== 'queued' ? `<a class="batch-open" href="/?project=${project.id}">Ouvrir le projet</a>` : ''}
      </div>
    </article>`;
  }).join('');
}

$('#retryBatchButton').addEventListener('click', async () => {
  if (!state.batchId) return;
  const button = $('#retryBatchButton');
  button.disabled = true;
  button.textContent = 'Relance en cours…';
  try {
    const result = await api(`/api/batches/${state.batchId}/retry`, { method: 'POST' });
    toast(`${counted(result.retried, 'chanson')} relancée${result.retried > 1 ? 's' : ''}.`);
    button.textContent = 'Réessayer les erreurs';
    await loadBatchProjects();
    startBatchPolling();
  } catch (error) {
    button.disabled = false;
    button.textContent = 'Réessayer les erreurs';
    toast(error.message);
  }
});

async function loadProject() {
  if (!state.project) return;
  try {
    state.project = await api(`/api/projects/${state.project.id}`);
    renderProject();
    const fidelityDone = !state.project.fidelity_status || ['ready', 'error'].includes(state.project.fidelity_status);
    const aiDone = !['queued', 'processing'].includes(state.project.ai_review?.status)
      && state.project.pending_action !== 'ai_review';
    if ((state.project.status === 'ready' || state.project.status === 'error') && fidelityDone && aiDone) clearInterval(state.polling);
  } catch (error) { toast(error.message); }
}

const stageOrder = ['import', 'analyse', 'separation', 'transcription', 'subtitles', 'ready'];
function renderProject() {
  const project = state.project;
  $('#newProjectButton').textContent = project.batch_id ? '← Retour à la file' : '← Nouvelle chanson';
  $('#projectTitle').textContent = project.title;
  $('#progressMessage').textContent = friendlyProjectMessage(project.message);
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
    const exportQuality = project.export_quality || { ready: false, blockers: ['Qualité non vérifiée.'] };
    $('#renderButton').disabled = project.status === 'rendering' || !exportQuality.ready;
    $('#renderButton').title = exportQuality.ready ? '' : exportQuality.blockers.join(' ');
    bindMedia(project);
    renderEditor();
    renderAiReview(project);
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

function renderAiReview(project) {
  const review = project.ai_review || {};
  const settings = state.aiSettings;
  const enabled = Boolean(settings?.enabled);
  const running = ['queued', 'processing'].includes(review.status) || project.pending_action === 'ai_review';
  const button = $('#runAiReviewButton');
  button.disabled = running;
  button.textContent = running ? 'Contrôle en cours…' : enabled ? (review.status ? 'Relancer le contrôle' : 'Contrôler maintenant') : 'Configurer';

  const status = $('#aiReviewStatus');
  const details = $('#aiReviewDetails');
  if (running) {
    status.textContent = review.message || 'Comparaison des pistes en cours…';
    details.classList.add('hidden');
    return;
  }
  if (review.status === 'error') {
    status.textContent = `Contrôle interrompu : ${review.message || 'erreur inconnue'}`;
    details.classList.add('hidden');
    return;
  }
  if (review.status === 'stale') {
    status.textContent = review.message || 'Les paroles ont changé depuis le dernier contrôle.';
  } else if (review.status === 'confirmed') {
    status.textContent = review.message || 'Le contrôle externe concorde avec l’alignement local.';
  } else if (review.status === 'attention') {
    status.textContent = review.message || 'Certains passages méritent encore une écoute.';
  } else {
    status.textContent = enabled
      ? 'Prêt — le contrôle compare une seconde écoute avec les repères locaux.'
      : 'Facultatif — configurez un fournisseur pour obtenir un deuxième avis.';
  }

  const report = review.report;
  if (!report || !['confirmed', 'attention', 'stale'].includes(review.status)) {
    details.classList.add('hidden');
    return;
  }
  const cost = Number(review.usage?.estimated_cost_usd || 0);
  const realignment = review.realignment?.applied ? 'Améliorés' : review.realignment?.attempted ? 'Conservés' : 'Non modifiés';
  const external = review.independent_audio ? review.acoustic_provider : 'Aucune écoute externe';
  const summary = review.analysis?.summary || '';
  details.classList.remove('hidden');
  details.innerHTML = `
    <span><b>${report.confirmed_lines}/${report.line_count}</b><small>lignes reconnues</small></span>
    <span><b>${realignment}</b><small>timings</small></span>
    <span><b>${cost ? `${cost.toFixed(3)} $` : '0 $'}</b><small>coût estimé</small></span>
    <div class="ai-review-summary">${escapeHtml(external)}. ${escapeHtml(summary)}</div>`;
}

$('#runAiReviewButton').addEventListener('click', async () => {
  if (!state.aiSettings?.enabled) {
    $('#aiSettingsButton').click();
    return;
  }
  const button = $('#runAiReviewButton');
  button.disabled = true;
  try {
    await api(`/api/projects/${state.project.id}/ai-review`, { method: 'POST' });
    state.project.ai_review = { status: 'queued', message: 'Contrôle IA ajouté à la file' };
    renderAiReview(state.project);
    startPolling();
    toast('Contrôle IA lancé. Vous pouvez suivre son avancement ici.');
  } catch (error) {
    button.disabled = false;
    toast(error.message);
  }
});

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
  const suggestions = state.project.lyrics_sources || match.suggested_sources || [];
  $('#lyricsSourceLinks').classList.toggle('hidden', suggestions.length === 0);
  $('#lyricsSourceLinks').innerHTML = suggestions.length
    ? `<span>Vérifier les paroles :</span>${suggestions.map(source => `<a href="${escapeHtml(source.url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(source.name)} ↗</a>`).join('')}`
    : '';
  const review = state.project.lyrics_alignment_review;
  const exportQuality = state.project.export_quality || {};
  const timingReport = exportQuality.timing || match.quality || {};
  const globalTimingUnverified = !exportQuality.ready && !exportQuality.manual_validation;
  const timingNeedsReview = globalTimingUnverified && (
    review || Number(timingReport.unreliable_count || 0) || Number(timingReport.review_count || 0)
    || ['version_mismatch', 'alignment_failed', 'low_confidence', 'not_found', 'error', 'manual_review'].includes(match.status)
  );
  const reviewItems = exportQuality.review_items || [];
  const issueByIndex = new Map(reviewItems.map(item => [Number(item.index), item]));
  const unreliableCount = Number(timingReport.unreliable_count || 0);
  const softReviewCount = Number(timingReport.review_count || 0);
  $('#timingReviewBox').classList.toggle('hidden', !timingNeedsReview);
  $('#validateTimingsButton').disabled = !exportQuality.manual_validation_allowed;
  $('#validateTimingsButton').title = exportQuality.manual_validation_allowed
    ? 'À utiliser uniquement après écoute complète des passages signalés.'
    : 'Corrigez d’abord les durées invalides et les chevauchements entre lignes.';
  if (timingNeedsReview) {
    $('#timingReviewTitle').textContent = reviewItems.length
      ? `${reviewItems.length} passage${reviewItems.length > 1 ? 's' : ''} demande${reviewItems.length > 1 ? 'nt' : ''} votre attention`
      : 'Les paroles doivent être vérifiées avant l’export';
    $('#timingReviewBadges').innerHTML = [
      unreliableCount ? `<span class="unreliable-count">${unreliableCount} à corriger</span>` : '',
      softReviewCount ? `<span class="review-count">${softReviewCount} à écouter</span>` : '',
    ].join('');
    $('#timingReviewSummary').textContent = unreliableCount
      ? 'Les passages rouges n’ont pas été localisés avec assez de certitude. L’export reste bloqué pour éviter un karaoké décalé.'
      : softReviewCount
        ? 'Les passages orange ont un repère plausible, mais une écoute rapide est recommandée avant l’export.'
        : (exportQuality.blockers || []).join(' ');
    $('#timingReviewLines').innerHTML = reviewItems.map(item => {
      const repeated = Number(item.section_repeat_count || 1) > 1
        ? ` · ${escapeHtml(item.section || 'Section')} ${item.section_repeat}/${item.section_repeat_count}`
        : item.section ? ` · ${escapeHtml(item.section)}` : '';
      const label = item.status === 'unreliable' ? 'À corriger' : 'À écouter';
      return `<li><button class="timing-review-item ${item.status}" data-line-index="${item.index}">
        <i class="signal-dot" aria-hidden="true"></i>
        <span class="timing-review-copy">
          <strong>Ligne ${item.line_number}${repeated} · ${label}</strong>
          <span>${escapeHtml(item.text)}</span>
          <small>${escapeHtml(item.reason)} ${escapeHtml(item.action)}</small>
        </span>
        <em class="timing-review-jump">Écouter →</em>
      </button></li>`;
    }).join('');
  }
  $('#emptyLyrics').classList.toggle('hidden', lines.length > 0);
  $('#lyricsEditorHead').classList.toggle('hidden', lines.length === 0);
  $('#editorActions').classList.toggle('hidden', lines.length === 0);
  const attentionLabel = [
    unreliableCount ? `${unreliableCount} à corriger` : '',
    softReviewCount ? `${softReviewCount} à écouter` : '',
  ].filter(Boolean).join(' · ');
  $('#lineCount').textContent = `${lines.length} ligne${lines.length > 1 ? 's' : ''}${attentionLabel ? ` · ${attentionLabel}` : (globalTimingUnverified ? ' · vérification requise' : '')}`;
  const editor = $('#lyricsEditor');
  if (editor.dataset.version === state.project.updated_at) return;
  editor.dataset.version = state.project.updated_at;
  editor.innerHTML = lines.map((line, index) => {
    const item = issueByIndex.get(index);
    const status = item?.status || line.timing_status || '';
    const rowClass = status === 'unreliable' ? 'timing-unreliable'
      : status === 'review' ? 'timing-review'
      : globalTimingUnverified && ['version_mismatch', 'alignment_failed', 'low_confidence'].includes(match.status) ? 'timing-unverified'
      : '';
    const flag = status === 'unreliable' ? 'À corriger' : status === 'review' ? 'À écouter' : 'OK';
    const detail = item ? `${item.reason} ${item.action}` : (line.timing_issues || []).join(' · ');
    return `
    <div class="lyric-row ${rowClass}" data-index="${index}" title="${escapeHtml(detail)}">
      <input class="time start" type="number" min="0" step="0.1" value="${Number(line.start || 0).toFixed(1)}" aria-label="Début">
      <input class="time end" type="number" min="0" step="0.1" value="${Number(line.end || 0).toFixed(1)}" aria-label="Fin">
      <input class="text" type="text" value="${escapeHtml(line.text)}" aria-label="Paroles">
      <button class="timing-flag ${status}" data-line-index="${index}" title="${escapeHtml(detail)}">${flag}</button>
      <button class="delete-line" title="Supprimer">×</button>
    </div>`;
  }).join('');
}

function jumpToTimingLine(index) {
  const line = state.project?.lyrics?.[index];
  const row = document.querySelector(`.lyric-row[data-index="${index}"]`);
  if (!line || !row) return;
  row.scrollIntoView({ behavior: 'smooth', block: 'center' });
  audio.currentTime = Math.max(0, Number(line.start || 0) - 2);
  audio.play().catch(() => {});
  window.setTimeout(() => row.querySelector('.start')?.focus(), 250);
}

$('#timingReviewLines').addEventListener('click', event => {
  const button = event.target.closest('.timing-review-item');
  if (button) jumpToTimingLine(Number(button.dataset.lineIndex));
});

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
  const flag = event.target.closest('.timing-flag.review, .timing-flag.unreliable');
  if (flag) jumpToTimingLine(Number(flag.dataset.lineIndex));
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
$('#validateTimingsButton').addEventListener('click', async () => {
  const confirmed = window.confirm(
    'Validez uniquement après avoir écouté les passages signalés. Confirmez-vous que chaque ligne commence et se termine au bon moment ?',
  );
  if (!confirmed) return;
  const saved = await saveLyrics(readEditor(), true);
  if (saved) toast('Timings validés. L’export est maintenant autorisé.');
});
let alignmentClock = null;
function startAlignmentProgress(title, button) {
  const startedAt = Date.now();
  const progress = $('#alignmentProgress');
  const update = () => {
    const elapsed = Math.floor((Date.now() - startedAt) / 1000);
    const label = formatTime(elapsed);
    $('#alignmentProgressTitle').textContent = title;
    $('#alignmentProgressTime').textContent = `${label} écoulée · durée habituelle : 2 à 4 min`;
    button.textContent = `Synchronisation… ${label}`;
  };
  progress.classList.remove('hidden');
  update();
  alignmentClock = setInterval(update, 1000);
  return startedAt;
}

function stopAlignmentProgress() {
  clearInterval(alignmentClock);
  alignmentClock = null;
  $('#alignmentProgress').classList.add('hidden');
}

$('#onlineLyricsButton').addEventListener('click', async () => {
  const button = $('#onlineLyricsButton');
  const idleLabel = button.textContent;
  button.disabled = true;
  const startedAt = startAlignmentProgress('Recherche des paroles et synchronisation', button);
  try {
    state.project = await api(`/api/projects/${state.project.id}/lyrics/online`, { method: 'POST' });
    $('#lyricsEditor').dataset.version = '';
    renderProject();
    const match = state.project.lyrics_match || {};
    const elapsed = formatTime(Math.floor((Date.now() - startedAt) / 1000));
    toast(`${match.message || 'Recherche terminée.'} (${elapsed})`);
  } catch (error) { toast(error.message); }
  finally {
    stopAlignmentProgress();
    button.disabled = false;
    button.textContent = idleLabel;
  }
});

$('#pasteMatchButton').addEventListener('click', () => {
  $('#pasteMatchBox').classList.remove('hidden');
  $('#pasteMatchButton').setAttribute('aria-expanded', 'true');
  $('#trustedLyricsInput').focus();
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
$('#applyMatchButton').addEventListener('click', async () => {
  const text = $('#trustedLyricsInput').value.trim();
  if (!text) return toast('Collez d’abord les paroles exactes de cette version.');
  const button = $('#applyMatchButton');
  const idleLabel = button.textContent;
  button.disabled = true;
  const startedAt = startAlignmentProgress('Synchronisation avec cette version de l’audio', button);
  try {
    state.project = await api(`/api/projects/${state.project.id}/lyrics/match`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
    });
    $('#lyricsEditor').dataset.version = '';
    $('#pasteMatchBox').classList.add('hidden');
    $('#pasteMatchButton').setAttribute('aria-expanded', 'false');
    renderProject();
    const elapsed = formatTime(Math.floor((Date.now() - startedAt) / 1000));
    toast(`${state.project.lyrics_match?.message || 'Paroles synchronisées.'} (${elapsed})`);
  } catch (error) { toast(error.message); }
  finally {
    stopAlignmentProgress();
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
function karaokeWrappedRows(text, width = 44) {
  const words = String(text || '').trim().split(/\s+/).filter(Boolean);
  if (!words.length) return 1;
  let rows = 1;
  let characters = 0;
  words.forEach(word => {
    const required = word.length + (characters ? 1 : 0);
    if (characters && characters + required > width) {
      rows += 1;
      characters = word.length;
    } else characters += required;
  });
  return rows;
}

function buildKaraokePages(lines) {
  const pages = [];
  let entries = [];
  let rows = 0;
  lines.forEach((line, index) => {
    if (!String(line.text || '').trim()) return;
    const lineRows = karaokeWrappedRows(line.text);
    if (entries.length && (entries.length >= 3 || rows + lineRows > 3)) {
      pages.push({ entries });
      entries = [];
      rows = 0;
    }
    entries.push({ line, index });
    rows += lineRows;
  });
  if (entries.length) pages.push({ entries });
  pages.forEach((page, index) => {
    const firstStart = Number(page.entries[0].line.start || 0);
    const previousEnd = index
      ? Number(pages[index - 1].entries.at(-1).line.end || 0)
      : 0;
    page.start = Math.max(0, firstStart - 2, previousEnd);
  });
  pages.forEach((page, index) => {
    const last = page.entries.at(-1).line;
    page.end = pages[index + 1]?.start ?? Number(last.end || last.start || 0) + 1;
  });
  return pages;
}

function updateKaraoke() {
  const lines = state.project?.lyrics || [];
  const time = audio.currentTime;
  const activeIndex = lines.findIndex(line => time >= Number(line.start) && time < Number(line.end));
  const page = buildKaraokePages(lines).find(item => time >= item.start && time < item.end);
  const slots = [...document.querySelectorAll('.karaoke-slot')];
  slots.forEach((slot, slotIndex) => {
    const entry = page?.entries[slotIndex];
    slot.className = 'lyric karaoke-slot';
    slot.style.removeProperty('--cue-progress');
    if (!entry) {
      slot.classList.add('hidden');
      slot.textContent = slotIndex === 0 && !lines.length ? 'Ajoutez des paroles pour commencer' : '';
      return;
    }
    const { line } = entry;
    const start = Number(line.start);
    const end = Number(line.end);
    const active = time >= start && time < end;
    const done = time >= end;
    slot.classList.toggle('active', active);
    slot.classList.toggle('done', done);
    if (active && line.words?.length) {
      slot.innerHTML = line.words.map(word => {
        const progress = Math.max(0, Math.min(1, (time - Number(word.start)) / Math.max(.03, Number(word.end) - Number(word.start))));
        return `<span class="word" style="--word-progress:${progress * 100}%">${escapeHtml(word.text)}</span>`;
      }).join(' ');
    } else if (active) {
      const progress = Math.max(0, Math.min(1, (time - start) / Math.max(.1, end - start)));
      slot.innerHTML = `<span class="word" style="--word-progress:${progress * 100}%">${escapeHtml(line.text)}</span>`;
    } else slot.textContent = line.text;
    const secondsUntilStart = start - time;
    const cueProgress = Math.max(0, Math.min(1, 1 - secondsUntilStart / 2));
    slot.classList.toggle('cueing', secondsUntilStart >= 0 && secondsUntilStart <= 2);
    slot.style.setProperty('--cue-progress', `${cueProgress * 100}%`);
  });
  $('#timeDisplay').textContent = `${formatTime(time)} / ${formatTime(audio.duration)}`;
  document.querySelectorAll('.lyric-row').forEach((row, rowIndex) => row.classList.toggle('active', rowIndex === activeIndex));
}

$('#renderButton').addEventListener('click', async () => {
  if (!state.project.export_quality?.ready) {
    return toast(state.project.export_quality?.blockers?.[0] || 'Vérifiez d’abord les paroles et leurs timings.');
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

$('#newProjectButton').addEventListener('click', () => {
  window.location.href = state.project?.batch_id ? `/?batch=${state.project.batch_id}` : '/';
});
$('#newBatchButton').addEventListener('click', () => { window.location.href = '/'; });

async function restoreBatchFromUrl() {
  const batchId = new URLSearchParams(window.location.search).get('batch')?.trim();
  if (!batchId) return false;
  try {
    if (batchId.includes(',')) {
      const legacyIds = batchId.split(',').map(value => value.trim()).filter(Boolean);
      state.batchProjects = await Promise.all(legacyIds.map(id => api(`/api/projects/${id}`)));
      state.batchId = null;
    } else {
      const batch = await api(`/api/batches/${batchId}`);
      state.batchId = batch.id;
      state.batchProjects = batch.projects;
    }
    welcomeView.classList.add('hidden');
    projectView.classList.add('hidden');
    batchView.classList.remove('hidden');
    renderBatch();
    if (!state.batchProjects.every(batchFinished)) startBatchPolling();
    return true;
  } catch (error) {
    history.replaceState({}, '', '/');
    toast(error.message);
    return false;
  }
}

async function restoreProjectFromUrl() {
  const projectId = new URLSearchParams(window.location.search).get('project');
  if (!projectId) return;
  try {
    state.project = await api(`/api/projects/${projectId}`);
    welcomeView.classList.add('hidden');
    projectView.classList.remove('hidden');
    renderProject();
    const fidelityDone = !state.project.fidelity_status || ['ready', 'error'].includes(state.project.fidelity_status);
    const aiDone = !['queued', 'processing'].includes(state.project.ai_review?.status)
      && state.project.pending_action !== 'ai_review';
    if (state.project.status !== 'ready' || !fidelityDone || !aiDone) startPolling();
  } catch (error) {
    history.replaceState({}, '', '/');
    toast(error.message);
  }
}

checkEngine();
loadAiSettings();
loadOutputFolder();
loadActiveBatches();
loadRecentProjects();
setInterval(loadActiveBatches, 5000);
setInterval(loadRecentProjects, 5000);
restoreBatchFromUrl().then(restored => { if (!restored) restoreProjectFromUrl(); });
