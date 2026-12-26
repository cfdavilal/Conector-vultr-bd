'use strict';

const byId = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="panel-token"]').content;
const targetName = byId('target-name');
const existing = byId('existing-mode');
const confirmation = byId('confirmation');
const setup = byId('setup');
const folderPicker = byId('folder-picker');
const folderPath = byId('folder-path');
const statusLabels = { en_curso: 'En curso', correcto: 'Completada', error: 'Falló' };
const stageLabels = {
  preparar: 'Preparando la operación',
  descargar: 'Descargando el respaldo por VPN',
  validar: 'Validando el archivo SQL',
  respaldar: 'Guardando el respaldo de la base local',
  reemplazar: 'Recreando la base local',
  crear: 'Creando la base local',
  importar: 'Enviando el archivo SQL a MySQL',
  finalizar: 'Esperando la confirmación de MySQL',
};
const dateFormat = new Intl.DateTimeFormat('es', { dateStyle: 'short', timeStyle: 'short' });
const numberFormat = new Intl.NumberFormat('es', { maximumFractionDigits: 1 });
let state;
let wizard;
let folderView;
let busyAction = false;
let connecting = false;
let changingFolder = false;
let browsing = false;
let browseGeneration = 0;
let timer;
let requestNumber = 0;

class SearchPicker {
  constructor(prefix, labels, onSelect) {
    this.root = byId(prefix + '-picker');
    this.trigger = byId(prefix + '-trigger');
    this.label = byId(prefix + '-value');
    this.details = byId(prefix + '-details');
    this.menu = byId(prefix + '-menu');
    this.search = byId(prefix + '-search');
    this.list = byId(prefix + '-options');
    this.result = byId(prefix + '-result');
    this.labels = labels;
    this.onSelect = onSelect;
    this.options = null;
    this.matches = [];
    this.value = '';
    this.activeIndex = -1;

    this.trigger.addEventListener('click', () => {
      if (this.menu.hidden) this.open();
      else this.close();
    });
    this.trigger.addEventListener('keydown', (event) => {
      if (!['ArrowDown', 'ArrowUp'].includes(event.key)) return;
      event.preventDefault();
      this.open(event.key === 'ArrowUp');
    });
    this.search.addEventListener('input', () => this.renderOptions());
    this.search.addEventListener('keydown', (event) => this.handleKey(event));
    this.list.addEventListener('mousedown', (event) => {
      if (event.target.closest('[role="option"]')) event.preventDefault();
    });
    this.list.addEventListener('click', (event) => {
      const option = event.target.closest('[role="option"]');
      if (option) this.select(Number(option.dataset.index));
    });
    const dismiss = (event) => {
      if (!this.root.contains(event.target)) this.close();
    };
    document.addEventListener('pointerdown', dismiss);
    document.addEventListener('focusin', dismiss);
    const reposition = () => {
      if (!this.menu.hidden) this.position();
    };
    window.addEventListener('resize', reposition);
    window.addEventListener('scroll', reposition, { passive: true });
    window.visualViewport?.addEventListener('resize', reposition);
    window.visualViewport?.addEventListener('scroll', reposition);
  }

  setOptions(options, preserveSelection = true) {
    this.options = options;
    const selected = preserveSelection ? options?.find((option) => option.value === this.value) : undefined;
    this.updateSelection(selected);
    if (!options?.length) this.close();
    else if (!this.menu.hidden) this.renderOptions(true);
  }

  setDisabled(disabled) {
    this.trigger.disabled = disabled || !this.options?.length;
    if (this.trigger.disabled) this.close();
  }

  updateSelection(selected) {
    const { initial, placeholder, empty } = this.labels;
    this.value = selected?.value ?? '';
    this.label.textContent = this.value || (this.options ? (this.options.length ? placeholder : empty) : initial);
    this.label.title = this.value;
    if (this.details) {
      this.details.textContent = selected?.details ?? '';
      this.details.hidden = !selected?.details;
    }
    this.trigger.classList.toggle('has-value', Boolean(this.value));
  }

  open(fromEnd = false) {
    if (this.trigger.disabled || !this.menu.hidden) return;
    this.search.value = '';
    this.menu.hidden = false;
    this.root.classList.add('is-open');
    this.trigger.setAttribute('aria-expanded', 'true');
    this.search.setAttribute('aria-expanded', 'true');
    this.renderOptions(true, fromEnd);
    this.search.focus({ preventScroll: true });
  }

  close(returnFocus = false) {
    if (this.menu.hidden) return;
    this.menu.hidden = true;
    this.root.classList.remove('is-open');
    this.trigger.setAttribute('aria-expanded', 'false');
    this.search.setAttribute('aria-expanded', 'false');
    this.search.removeAttribute('aria-activedescendant');
    if (returnFocus) this.trigger.focus({ preventScroll: true });
  }

  position() {
    const trigger = this.trigger.getBoundingClientRect();
    const viewport = window.visualViewport;
    const top = viewport?.offsetTop ?? 0;
    const bottom = top + (viewport?.height ?? window.innerHeight);
    const above = trigger.top - top;
    const below = bottom - trigger.bottom;
    const menuPadding = this.menu.offsetHeight - this.list.offsetHeight + 12;
    const preferredHeight = Math.min(220, this.list.scrollHeight);
    const useAbove = below < menuPadding + preferredHeight && above > below;
    const available = useAbove ? above : below;
    this.root.classList.toggle('opens-above', useAbove);
    this.menu.style.setProperty('--options-height', Math.max(42, Math.min(220, available - menuPadding)) + 'px');
  }

  renderOptions(preferSelection = false, fromEnd = false) {
    const query = this.search.value.trim().toLowerCase();
    this.matches = this.options.filter((option) => option.value.toLowerCase().includes(query));
    const rows = document.createDocumentFragment();
    for (const [index, option] of this.matches.entries()) {
      const row = document.createElement('li');
      row.id = this.list.id + '-' + index;
      row.dataset.index = index;
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', String(option.value === this.value));
      row.textContent = option.value;
      if (option.details) {
        const details = document.createElement('small');
        details.className = 'picker-details';
        details.textContent = option.details;
        row.append(details);
      }
      rows.append(row);
    }
    if (!this.matches.length) {
      const empty = document.createElement('li');
      empty.className = 'database-empty';
      empty.setAttribute('role', 'presentation');
      empty.textContent = this.labels.noMatches;
      rows.append(empty);
    }
    this.result.textContent = query
      ? this.matches.length + ' de ' + this.options.length + ' ' + this.labels.plural
      : this.options.length + (this.options.length === 1 ? ' ' + this.labels.singular + ' disponible' : ' ' + this.labels.plural + ' disponibles');
    this.list.replaceChildren(rows);
    this.list.scrollTop = 0;
    this.activeIndex = -1;
    this.position();
    const selected = preferSelection ? this.matches.findIndex((option) => option.value === this.value) : -1;
    this.activate(selected >= 0 ? selected : (fromEnd ? this.matches.length - 1 : 0));
  }

  activate(index) {
    if (!this.matches.length) {
      this.search.removeAttribute('aria-activedescendant');
      return;
    }
    this.list.children[this.activeIndex]?.classList.remove('is-active');
    this.activeIndex = Math.max(0, Math.min(index, this.matches.length - 1));
    const option = this.list.children[this.activeIndex];
    option.classList.add('is-active');
    this.search.setAttribute('aria-activedescendant', option.id);
    const viewport = this.list.getBoundingClientRect();
    const row = option.getBoundingClientRect();
    if (row.top < viewport.top) this.list.scrollTop += row.top - viewport.top;
    else if (row.bottom > viewport.bottom) this.list.scrollTop += row.bottom - viewport.bottom;
  }

  handleKey(event) {
    if (event.isComposing) return;
    switch (event.key) {
      case 'ArrowDown':
      case 'ArrowUp':
        event.preventDefault();
        this.activate(this.activeIndex + (event.key === 'ArrowDown' ? 1 : -1));
        break;
      case 'Enter':
        event.preventDefault();
        this.select(this.activeIndex);
        break;
      case 'Escape':
        event.preventDefault();
        this.close(true);
        break;
    }
  }

  select(index) {
    const option = this.matches[index];
    if (!option) return;
    this.updateSelection(option);
    this.close(true);
    this.onSelect();
  }
}

const databaseLabels = {
  placeholder: 'Selecciona una base',
  empty: 'Sin bases disponibles',
  noMatches: 'No se encontraron bases',
  singular: 'base',
  plural: 'bases',
};
const source = new SearchPicker('source', { ...databaseLabels, initial: 'Conecta con el servidor de pruebas' }, updateControls);
const target = new SearchPicker('target', { ...databaseLabels, initial: 'Conecta con MySQL local' }, () => {
  updateConfirmation();
  updateControls();
});
const backup = new SearchPicker('backup', {
  initial: 'Selecciona un archivo SQL',
  placeholder: 'Selecciona un archivo SQL',
  empty: 'No hay archivos SQL en esta carpeta',
  noMatches: 'No se encontraron archivos SQL',
  singular: 'archivo SQL',
  plural: 'archivos SQL',
}, updateControls);

async function request(path, options) {
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'No se pudo completar la solicitud.');
  return data;
}

function post(path, data) {
  return request(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'X-Panel-Token': token },
    body: JSON.stringify(data),
  });
}

function message(element, text, error = false) {
  element.textContent = text;
  element.hidden = !text;
  element.classList.toggle('error', error);
}

function setOptions(select, rows, placeholder) {
  const previous = select.value;
  select.replaceChildren(new Option(placeholder, ''));
  for (const [value, label] of rows) select.add(new Option(label, value));
  if (rows.some(([value]) => value === previous)) select.value = previous;
}

function sameList(a, b) {
  return a === b || (a != null && b != null && JSON.stringify(a) === JSON.stringify(b));
}

function renderDatabaseHint(connection) {
  const remote = connection === 'remota';
  const names = state.bases[connection];
  const hint = byId(remote ? 'remote-hint' : 'local-hint');
  if (!remote && !existing.checked) {
    hint.textContent = names ? '' : 'Conecta con MySQL local para habilitar la restauración.';
  } else if (!names) {
    hint.textContent = 'Las bases aparecerán al verificar la conexión.';
  } else if (!names.length) {
    hint.textContent = 'La cuenta no tiene acceso a bases compatibles con el panel.';
  } else {
    hint.textContent = '';
  }
  hint.hidden = !hint.textContent;
}

function panelBusy() {
  return busyAction || connecting || changingFolder || state?.tarea?.estado === 'en_curso';
}

function updateControls() {
  const config = state?.configuracion;
  const disabled = !config || panelBusy();
  const remoteReady = Array.isArray(state?.bases.remota);
  const localReady = Array.isArray(state?.bases.local);
  const replace = existing.checked;

  byId('setup-button').disabled = disabled;
  byId('remote-connect').disabled = disabled;
  byId('local-connect').disabled = disabled;
  byId('choose-folder').disabled = disabled;
  byId('refresh').disabled = disabled;
  source.setDisabled(disabled);
  target.setDisabled(disabled || !replace);
  backup.setDisabled(disabled);
  byId('new-mode').disabled = disabled;
  existing.disabled = disabled;
  targetName.disabled = disabled || replace;
  confirmation.disabled = disabled || !replace || !target.value;
  byId('backup-before').disabled = disabled || !replace;
  byId('download-button').disabled = disabled || !config?.powerShellListo || !config?.dumpListo || !remoteReady || !source.value;
  byId('restore-button').disabled = disabled || !config?.powerShellListo || !localReady || !backup.value ||
    (replace ? !target.value || confirmation.value !== target.value : !targetName.value.trim());

  if (wizard) {
    const available = config?.mysqlListo;
    byId('setup-host').disabled = connecting || wizard.connection !== 'remota';
    byId('setup-submit').disabled = !available || connecting;
    byId('saved-profile').disabled = !available || connecting;
    for (const id of ['setup-user', 'setup-password']) byId(id).disabled = connecting || wizard.useDefault;
    for (const id of ['setup-skip', 'close-setup']) byId(id).disabled = connecting;
    byId('setup-submit').textContent = connecting ? 'Conectando…' : (wizard.sequence ? 'Conectar y continuar' : 'Conectar');
  }
  const folderBusy = changingFolder || browsing;
  byId('parent-folder').disabled = folderBusy || !folderView?.padre;
  byId('folder-drives').disabled = folderBusy || byId('folder-drives').options.length <= 1;
  byId('go-folder').disabled = folderBusy;
  byId('apply-folder').disabled = folderBusy || !folderPath.value.trim();
  byId('cancel-folder').disabled = changingFolder;
  byId('close-folder').disabled = changingFolder;
  for (const button of byId('folder-list').querySelectorAll('button')) button.disabled = folderBusy;
}

function size(bytes) {
  if (bytes < 1024) return bytes + ' B';
  if (bytes < 1048576) return numberFormat.format(bytes / 1024) + ' KB';
  return numberFormat.format(bytes / 1048576) + ' MB';
}

function operationName(task) {
  if (task.accion === 'descargar') return 'Descarga';
  if (task.reemplazar) return 'Reemplazo';
  return 'Restauración';
}

function renderActivity(data, previous) {
  const task = data.tarea;
  if (task) {
    const isNewTask = task.inicio !== previous?.tarea?.inicio;
    const status = byId('task-status');
    const label = statusLabels[task.estado];
    if (status.textContent !== label) status.textContent = label;
    status.className = 'badge task-status ' + task.estado;
    byId('task-detail').textContent = operationName(task) + ' · ' + task.base;
    byId('task-progress').hidden = false;
    const elapsed = Math.max(0, Math.floor((task.fin ?? Date.now() / 1000) - task.inicio));
    const minutes = Math.floor(elapsed / 60);
    byId('task-time').textContent = minutes ? minutes + ' min ' + (elapsed % 60) + ' s' : elapsed + ' s';
    const stage = stageLabels[task.etapa] || stageLabels.preparar;
    const progress = byId('progress-bar');
    if (task.estado === 'correcto') {
      byId('task-stage').textContent = 'Operación completada';
      progress.value = 100;
    } else if (task.estado === 'error') {
      byId('task-stage').textContent = 'Se detuvo en la etapa «' + stage + '»';
      progress.value = task.avance ?? 0;
    } else if (task.avance !== null) {
      byId('task-stage').textContent = stage + ' · ' + task.avance + ' %';
      progress.value = task.avance;
    } else {
      byId('task-stage').textContent = stage;
      progress.removeAttribute('value');
    }
    const stats = task.salida.trim().split(/\r?\n/).filter((line) => line.includes('MiB/s')).pop();
    if (stats && task.estado !== 'error' && (task.estado === 'correcto' || task.etapa === 'descargar' || task.etapa === 'respaldar')) {
      byId('task-stage').textContent = stats;
    }
    const details = byId('operation-log');
    details.hidden = false;
    if (isNewTask || task.estado !== previous?.tarea?.estado) details.open = task.estado === 'error';
    const log = byId('log');
    const output = task.salida.trim() || (task.estado === 'en_curso' ? 'Esperando la salida de la operación…' : 'Sin mensajes adicionales.');
    if (log.textContent !== output) {
      const follow = log.scrollHeight - log.scrollTop - log.clientHeight < 25;
      log.textContent = output;
      if (follow) log.scrollTop = log.scrollHeight;
    }
  }
  if (!sameList(data.historial, previous?.historial) || task?.inicio !== previous?.tarea?.inicio) {
    const recent = data.historial.filter((item) => item.inicio !== task?.inicio);
    byId('task-history').hidden = !recent.length;
    const list = byId('history-list');
    list.replaceChildren();
    for (const item of recent) {
      const row = document.createElement('li');
      row.className = 'spread';
      const description = document.createElement('span');
      description.textContent = operationName(item) + ' · ' + item.base;
      const time = document.createElement('time');
      const date = new Date(item.inicio * 1000);
      time.dateTime = date.toISOString();
      time.textContent = dateFormat.format(date);
      description.append(time);
      const badge = document.createElement('span');
      badge.className = 'badge ' + item.estado;
      badge.textContent = statusLabels[item.estado];
      row.append(description, badge);
      list.append(row);
    }
  }
}

function render(data) {
  const previous = state;
  const config = data.configuracion;
  state = data;
  if (!previous) targetName.value = config.local;
  const folderChanged = config.carpeta !== previous?.configuracion.carpeta;
  if (folderChanged) {
    byId('folder').textContent = config.carpeta;
  }
  if (!sameList(data.archivos, previous?.archivos) || folderChanged) {
    backup.setOptions(data.archivos.map((file) => ({
      value: file.nombre,
      details: size(file.bytes) + ' · ' + dateFormat.format(new Date(file.fecha * 1000)),
    })), !folderChanged);
    const count = byId('file-count');
    count.textContent = data.archivos.length === 1 ? '1 archivo SQL' : data.archivos.length + ' archivos SQL';
    count.hidden = false;
  }
  for (const [connection, prefix] of [['remota', 'remote'], ['local', 'local']]) {
    const ready = Array.isArray(data.bases[connection]);
    const status = byId(prefix + '-status');
    status.textContent = ready ? 'Conectado' : 'Por conectar';
    status.classList.toggle('connected', ready);
    byId(prefix + '-connect').textContent = ready ? 'Configurar conexión' : 'Conectar';
    if (!sameList(data.bases[connection], previous?.bases[connection])) {
      const picker = connection === 'remota' ? source : target;
      picker.setOptions(data.bases[connection]?.map((name) => ({ value: name })) ?? null);
      if (connection === 'remota' && !picker.value && data.bases.remota?.includes(config.origen)) {
        picker.updateSelection({ value: config.origen });
      }
      renderDatabaseHint(connection);
      if (connection === 'local') updateConfirmation();
    }
  }
  byId('remote-detail').textContent = config.servidor + ' · VPN y TLS';
  byId('local-detail').textContent = '127.0.0.1:' + config.puerto + (config.mysqlListo ? '' : ' · Falta mysql.exe');
  const pending = [...config.avisos];
  if (!config.powerShellListo) pending.push('Indica la ruta de PowerShell en configuracion.json.');
  if (!config.dumpListo) pending.push('Se necesita mysqldump.exe junto a mysql.exe para descargar.');
  if (!config.mysqlListo) pending.push('Indica la ruta de mysql.exe en configuracion.json.');
  message(byId('notice'), pending.join(' '));
  renderActivity(data, previous);
  updateControls();
  if (!previous && !data.bases.remota && !data.bases.local && !panelBusy()) openSetup('remota', true);
}

async function refresh() {
  clearTimeout(timer);
  const current = ++requestNumber;
  try {
    const data = await request('/api/estado');
    if (current === requestNumber) render(data);
  } catch {
    if (current === requestNumber) message(byId('notice'), 'No se pudo consultar el panel. Comprueba que la terminal siga abierta.', true);
  } finally {
    if (current === requestNumber && (!state || state.tarea?.estado === 'en_curso')) timer = setTimeout(refresh, 900);
  }
}

function updateConfirmation() {
  const selected = target.value;
  byId('confirmation-label').textContent = selected ? 'Escribe «' + selected + '» para confirmar' : 'Escribe el nombre exacto de la base';
  if (!selected || confirmation.dataset.target !== selected || !existing.checked) confirmation.value = '';
  confirmation.dataset.target = selected;
}

function restoreMode() {
  byId('new-label').hidden = existing.checked;
  targetName.hidden = existing.checked;
  targetName.required = !existing.checked;
  byId('existing-label').hidden = !existing.checked;
  byId('existing-picker').hidden = !existing.checked;
  byId('replace-panel').hidden = !existing.checked;
  updateConfirmation();
  if (state) renderDatabaseHint('local');
  updateControls();
}

async function start(data) {
  if (!state || panelBusy()) return;
  busyAction = true;
  updateControls();
  try {
    await post('/api/tareas', { ...data, carpeta: state.configuracion.carpeta });
    if (data.reemplazar) {
      confirmation.value = '';
      byId('backup-before').checked = true;
    }
    await refresh();
    byId('activity').scrollIntoView({ block: 'nearest' });
  } catch (error) {
    message(byId('notice'), error.message, true);
  } finally {
    busyAction = false;
    updateControls();
  }
}

function setAccount(useDefault) {
  wizard.useDefault = useDefault;
  const remote = wizard.connection === 'remota';
  const user = byId('setup-user');
  const password = byId('setup-password');
  user.value = useDefault ? wizard.defaultUser : '';
  password.value = '';
  const emptyLocalPassword = !remote && state.configuracion.localSinContrasena;
  password.placeholder = useDefault
    ? (emptyLocalPassword ? 'Sin contraseña' : 'Contraseña configurada')
    : (remote ? '' : 'Opcional');
  password.required = remote && !useDefault;
  const toggle = byId('saved-profile');
  if (useDefault && remote) byId('setup-host').value = state.configuracion.hostPredeterminado;
  byId('host-note').hidden = !remote || byId('setup-host').value.trim() === state.configuracion.hostPredeterminado;
  toggle.hidden = remote && !wizard.defaultUser;
  toggle.textContent = wizard.defaultUser
    ? (useDefault ? 'Usar otra cuenta' : 'Usar cuenta predeterminada')
    : 'Conectar con el perfil local de MySQL';
  message(byId('setup-result'), '');
  updateControls();
}

function focusAccount() {
  byId(wizard.useDefault ? 'setup-submit' : 'setup-user').focus();
}

function openSetup(connection, sequence = false) {
  const remote = connection === 'remota';
  const config = state.configuracion;
  const defaultUser = remote ? config.usuarioRemoto : config.usuarioLocal;
  wizard = { connection, sequence, defaultUser };
  byId('setup-step').textContent = sequence ? (remote ? 'Paso 1 de 2' : 'Paso 2 de 2') : 'Conexión MySQL';
  byId('setup-title').textContent = remote ? 'Conecta con el servidor de pruebas' : 'Conecta con MySQL local';
  byId('setup-hint').textContent = remote
    ? 'Activa WireGuard antes de conectar. Cinco intentos fallidos seguidos bloquean la cuenta por un día.'
    : 'Inicia MySQL local. Puedes cambiar la cuenta predeterminada en .env y reiniciar el panel.';
  byId('host-field').hidden = !remote;
  byId('setup-host').required = remote;
  byId('setup-host').value = remote ? config.hostRemoto : '';
  setAccount(Boolean(defaultUser) && (!remote || config.hostRemoto === config.hostPredeterminado));
  byId('setup-skip').textContent = sequence ? 'Saltar' : 'Cerrar';
  setup.querySelector('.setup-progress').hidden = !sequence;
  setup.querySelectorAll('.setup-progress span')[1].classList.toggle('current', !remote);
  message(byId('setup-result'), '');
  if (!setup.open) setup.showModal();
  updateControls();
  focusAccount();
}

function advanceSetup() {
  if (wizard.sequence && wizard.connection === 'remota') openSetup('local', true);
  else setup.close();
}

async function connect(useProfile) {
  if (connecting || !wizard) return;
  const connection = wizard.connection;
  const host = connection === 'remota' ? byId('setup-host').value.trim() : undefined;
  connecting = true;
  message(byId('setup-result'), '');
  updateControls();
  try {
    if (useProfile) {
      await post('/api/mysql/bases', { conexion: connection, host });
    } else {
      const password = byId('setup-password');
      const pending = post(connection === 'remota' ? '/api/mysql/remoto' : '/api/mysql/local',
        { host, usuario: byId('setup-user').value, contrasena: password.value });
      password.value = '';
      await pending;
    }
    await refresh();
    advanceSetup();
  } catch (error) {
    await refresh();
    message(byId('setup-result'), error.message, true);
  } finally {
    connecting = false;
    updateControls();
    if (setup.open) focusAccount();
  }
}

async function browse(route) {
  if (!route || browsing) return;
  const generation = ++browseGeneration;
  browsing = true;
  message(byId('folder-error'), '');
  updateControls();
  try {
    const result = await post('/api/carpetas', { ruta: route });
    if (generation !== browseGeneration || !folderPicker.open) return;
    folderView = result;
    folderPath.value = folderView.ruta;
    byId('folder-drives').value = folderView.ruta.slice(0, 3).toUpperCase();
    const list = byId('folder-list');
    list.replaceChildren();
    if (!folderView.carpetas.length) {
      const empty = document.createElement('li');
      empty.className = 'empty';
      empty.textContent = 'Esta carpeta no contiene subcarpetas.';
      list.append(empty);
    }
    for (const folder of folderView.carpetas) {
      const item = document.createElement('li');
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = folder.nombre;
      const arrow = document.createElement('span');
      arrow.textContent = '›';
      arrow.setAttribute('aria-hidden', 'true');
      button.append(arrow);
      button.addEventListener('click', async () => {
        await browse(folder.ruta);
        if (folderPicker.open) folderPath.focus();
      });
      item.append(button);
      list.append(item);
    }
  } catch (error) {
    if (generation === browseGeneration && folderPicker.open) message(byId('folder-error'), error.message, true);
  } finally {
    if (generation === browseGeneration) {
      browsing = false;
      updateControls();
    }
  }
}

function openFolder() {
  browseGeneration += 1;
  browsing = false;
  folderView = null;
  folderPath.value = state.configuracion.carpeta;
  byId('folder-list').replaceChildren();
  setOptions(byId('folder-drives'), state.configuracion.unidades.map((drive) => [drive, drive]), 'Unidades');
  folderPicker.showModal();
  browse(folderPath.value);
}

async function chooseFolder() {
  if (changingFolder || browsing) return;
  changingFolder = true;
  message(byId('folder-error'), '');
  updateControls();
  try {
    await post('/api/carpeta', { ruta: folderPath.value });
    await refresh();
    folderPicker.close();
  } catch (error) {
    message(byId('folder-error'), error.message, true);
  } finally {
    changingFolder = false;
    updateControls();
  }
}

byId('download').addEventListener('submit', (event) => {
  event.preventDefault();
  start({ accion: 'descargar', base: source.value });
});
byId('restore').addEventListener('submit', (event) => {
  event.preventDefault();
  if (byId('restore-button').disabled) return;
  start({
    accion: 'restaurar',
    base: existing.checked ? target.value : targetName.value.trim(),
    archivo: backup.value,
    reemplazar: existing.checked,
    confirmacion: confirmation.value,
    respaldoPrevio: byId('backup-before').checked,
  });
});
byId('new-mode').addEventListener('change', () => { byId('backup-before').checked = true; restoreMode(); });
existing.addEventListener('change', restoreMode);
for (const control of [targetName, confirmation]) control.addEventListener('input', updateControls);

byId('setup-button').addEventListener('click', () => openSetup('remota', true));
byId('remote-connect').addEventListener('click', () => openSetup('remota'));
byId('local-connect').addEventListener('click', () => openSetup('local'));
byId('setup-form').addEventListener('submit', (event) => { event.preventDefault(); connect(wizard.useDefault); });
byId('setup-host').addEventListener('input', () => {
  const changed = byId('setup-host').value.trim() !== state.configuracion.hostPredeterminado;
  if (wizard.useDefault && changed) setAccount(false);
  byId('host-note').hidden = !changed;
});
byId('saved-profile').addEventListener('click', () => {
  if (!wizard.defaultUser) return connect(true);
  setAccount(!wizard.useDefault);
  focusAccount();
});
byId('setup-skip').addEventListener('click', advanceSetup);
byId('close-setup').addEventListener('click', () => setup.close());
setup.addEventListener('cancel', (event) => { if (connecting) event.preventDefault(); });
setup.addEventListener('close', () => {
  if (setup.open) return;
  wizard = null;
  byId('setup-password').value = '';
  updateControls();
});

byId('choose-folder').addEventListener('click', openFolder);
byId('close-folder').addEventListener('click', () => folderPicker.close());
byId('cancel-folder').addEventListener('click', () => folderPicker.close());
byId('apply-folder').addEventListener('click', chooseFolder);
byId('folder-navigation').addEventListener('submit', (event) => { event.preventDefault(); browse(folderPath.value); });
byId('parent-folder').addEventListener('click', () => browse(folderView?.padre));
byId('folder-drives').addEventListener('change', (event) => browse(event.target.value));
folderPath.addEventListener('input', updateControls);
folderPicker.addEventListener('cancel', (event) => { if (changingFolder) event.preventDefault(); });
byId('refresh').addEventListener('click', refresh);
refresh();
