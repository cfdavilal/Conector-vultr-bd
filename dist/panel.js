'use strict';

const byId = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="panel-token"]').content;
const source = byId('source');
const target = byId('target');
const backup = byId('backup');
const replace = byId('replace');
const confirmation = byId('confirmation');
const log = byId('log');
const notice = byId('notice');
const folderButton = byId('choose-folder');
const folderPicker = byId('folder-picker');
const folderOptions = byId('folder-options');
const folderPath = byId('folder-path');
const folderError = byId('folder-error');
const mysqlFields = (prefix) => ({
  user: byId(`${prefix}-mysql-user`),
  password: byId(`${prefix}-mysql-password`),
  button: byId(`${prefix}-mysql-save`),
  result: byId(`${prefix}-mysql-result`),
});
const remoteMysql = mysqlFields('remote');
const localMysql = mysqlFields('local');
const sizeFormat = new Intl.NumberFormat('es', { maximumFractionDigits: 1 });
const dateFormat = new Intl.DateTimeFormat('es', { dateStyle: 'short', timeStyle: 'short' });
let state;
let submitting = false;
let changingFolder = false;
let savingMysql = null;
let timer;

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

function showNotice(message, isError = false) {
  notice.textContent = message;
  notice.classList.toggle('error', isError);
  notice.hidden = !message;
}

function updateButtons() {
  const busy = submitting || changingFolder || savingMysql !== null || state?.tarea?.estado === 'en_curso';
  const config = state?.configuracion;
  folderButton.disabled = busy || !Array.isArray(config?.carpetasCercanas);
  byId('apply-folder').disabled = busy;
  byId('cancel-folder').disabled = changingFolder;
  byId('download-button').disabled = busy || !folderPicker.hidden || !config?.powerShellListo || !config.sshListo;
  byId('restore-button').disabled = busy || !folderPicker.hidden || !config?.powerShellListo || !config.mysqlListo || !backup.value;
  remoteMysql.button.disabled = busy || !folderPicker.hidden || !config?.sshListo || !config.perfilMySqlRemoto;
  localMysql.button.disabled = busy || !folderPicker.hidden || !config?.mysqlListo || typeof config.mysqlLocalVerificado !== 'boolean';
  remoteMysql.button.textContent = savingMysql === remoteMysql ? 'Verificando…' : 'Verificar y guardar';
  localMysql.button.textContent = savingMysql === localMysql ? 'Verificando…' : 'Verificar acceso';
}

function render(data) {
  const config = data.configuracion;
  const initial = !state;
  const oldFiles = state?.archivos;
  const folderChanged = config.carpeta !== state?.configuracion.carpeta;
  state = data;
  if (initial) {
    source.value = config.origen;
    target.value = config.local;
  }
  if (folderChanged) byId('folder').textContent = config.carpeta;
  byId('ssh-info').textContent = config.sshListo ? `Conexión SSH · ${config.ssh}` : 'Completa ssh_config para habilitar la descarga';
  const localStatus = config.mysqlLocalVerificado ? 'Acceso local verificado' : 'Cliente MySQL disponible';
  byId('mysql-info').textContent = `127.0.0.1:${config.puerto} · ${config.mysqlListo ? localStatus : 'Falta configurar mysql.exe'}`;
  byId('remote-mysql-profile').textContent = config.perfilMySqlRemoto || 'de respaldo';
  const pending = [];
  if (!config.powerShellListo) pending.push('Configura powerShellExe en configuracion.json.');
  if (!config.sshListo) pending.push('Completa el host y el usuario en ssh_config para conectar con Vultr.');
  if (!config.mysqlListo) pending.push('Indica la ruta de mysql.exe en configuracion.json para restaurar.');
  showNotice(pending.join(' '));

  if (folderChanged || JSON.stringify(data.archivos) !== JSON.stringify(oldFiles)) {
    const selected = folderChanged ? '' : backup.value;
    backup.replaceChildren(new Option(data.archivos.length ? 'Selecciona una copia' : 'No hay copias SQL en la carpeta', ''));
    for (const file of data.archivos) {
      const date = dateFormat.format(new Date(file.fecha * 1000));
      const size = `${sizeFormat.format(file.bytes / 1048576)} MB`;
      backup.add(new Option(`${file.nombre}  ·  ${size}  ·  ${date}`, file.nombre));
    }
    if (data.archivos.some((file) => file.nombre === selected)) backup.value = selected;
  }

  const task = data.tarea;
  const status = byId('task-status');
  if (task) {
    const statuses = { en_curso: 'En curso', correcto: 'Completada', error: 'Falló' };
    const operation = task.accion === 'descargar' ? 'Descarga' : 'Restauración';
    const elapsed = Math.max(0, Math.round((task.fin ?? Date.now() / 1000) - task.inicio));
    if (status.textContent !== statuses[task.estado]) status.textContent = statuses[task.estado];
    status.className = `status ${task.estado}`;
    byId('task-detail').textContent = `${operation} · ${task.base} · ${elapsed} s`;
    const output = task.salida.trim() || (task.estado === 'en_curso' ? 'Ejecutando…' : 'La operación terminó.');
    if (log.textContent !== output) {
      const follow = log.scrollHeight - log.scrollTop - log.clientHeight < 25;
      log.textContent = output;
      if (follow) log.scrollTop = log.scrollHeight;
    }
  }
  updateButtons();
}

async function refresh() {
  clearTimeout(timer);
  try {
    render(await request('/api/estado'));
  } catch (error) {
    showNotice('No se pudo leer el estado del panel. Comprueba que la ventana del panel siga abierta.', true);
  }
  if (state?.tarea?.estado === 'en_curso') timer = setTimeout(refresh, 1500);
}

async function start(data) {
  if (submitting || changingFolder || savingMysql || !folderPicker.hidden || !state) return;
  submitting = true;
  updateButtons();
  try {
    await post('/api/tareas', { ...data, carpeta: state.configuracion.carpeta });
    if (data.reemplazar) {
      replace.checked = false;
      updateConfirmation();
    }
    await refresh();
  } catch (error) {
    await refresh();
    showNotice(error.message, true);
  } finally {
    submitting = false;
    updateButtons();
  }
}

function showFolderPicker(open) {
  folderPicker.hidden = !open;
  folderButton.setAttribute('aria-expanded', String(open));
  folderError.hidden = true;
  updateButtons();
  if (open) {
    const config = state.configuracion;
    folderOptions.replaceChildren(new Option('Selecciona de la lista', ''));
    for (const folder of config.carpetasCercanas) {
      folderOptions.add(new Option(folder.nombre, folder.ruta));
    }
    if (config.carpetasCercanas.some((folder) => folder.ruta === config.carpeta)) folderOptions.value = config.carpeta;
    folderPath.value = config.carpeta;
    folderOptions.focus();
  } else {
    folderButton.focus();
  }
}

async function chooseFolder(event) {
  event.preventDefault();
  if (changingFolder) return;
  changingFolder = true;
  folderError.hidden = true;
  updateButtons();
  let saved = false;
  try {
    await post('/api/carpeta', { ruta: folderPath.value });
    saved = true;
    await refresh();
  } catch (error) {
    await refresh();
    folderError.textContent = error.message;
    folderError.hidden = false;
  } finally {
    changingFolder = false;
    if (saved) showFolderPicker(false);
    else updateButtons();
  }
}

async function submitMysql(event, fields, endpoint, success) {
  event.preventDefault();
  if (fields.button.disabled) return;
  const data = { usuario: fields.user.value, contrasena: fields.password.value };
  fields.password.value = '';
  fields.user.disabled = true;
  fields.password.disabled = true;
  fields.result.hidden = true;
  savingMysql = fields;
  updateButtons();
  try {
    await post(endpoint, data);
    if (fields === localMysql) await refresh();
    fields.result.textContent = success;
    fields.result.classList.remove('error');
  } catch (error) {
    fields.result.textContent = error.message;
    fields.result.classList.add('error');
  } finally {
    data.contrasena = '';
    fields.user.disabled = false;
    fields.password.disabled = false;
    fields.result.hidden = false;
    savingMysql = null;
    updateButtons();
  }
}

function updateConfirmation() {
  byId('replace-panel').hidden = !replace.checked;
  confirmation.disabled = !replace.checked;
  confirmation.required = replace.checked;
  if (!replace.checked) confirmation.value = '';
}

byId('download').addEventListener('submit', (event) => {
  event.preventDefault();
  start({ accion: 'descargar', base: source.value });
});

byId('restore').addEventListener('submit', (event) => {
  event.preventDefault();
  if (replace.checked && confirmation.value !== target.value) {
    showNotice('Escribe exactamente el nombre de la base local para confirmar el reemplazo.', true);
    confirmation.focus();
    return;
  }
  start({ accion: 'restaurar', base: target.value, archivo: backup.value, reemplazar: replace.checked, confirmacion: confirmation.value });
});

replace.addEventListener('change', updateConfirmation);
backup.addEventListener('change', updateButtons);
byId('remote-mysql-form').addEventListener('submit', (event) => submitMysql(
  event, remoteMysql, '/api/mysql/remoto', 'Acceso verificado. El perfil está listo para descargar respaldos.',
));
byId('local-mysql-form').addEventListener('submit', (event) => submitMysql(
  event, localMysql, '/api/mysql/local', 'Acceso local verificado. Puedes restaurar con esta cuenta.',
));
folderButton.addEventListener('click', () => showFolderPicker(folderPicker.hidden));
byId('cancel-folder').addEventListener('click', () => showFolderPicker(false));
byId('folder-form').addEventListener('submit', chooseFolder);
folderOptions.addEventListener('change', () => {
  if (folderOptions.value) folderPath.value = folderOptions.value;
});
folderPath.addEventListener('input', () => {
  if (folderOptions.value !== folderPath.value) folderOptions.value = '';
});
byId('refresh').addEventListener('click', refresh);
refresh();
