import argparse
from contextlib import contextmanager
import ctypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import string
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser


ROOT = Path(__file__).resolve().parent
BASE = re.compile(r'[a-zA-Z0-9_][a-zA-Z0-9_-]{0,63}')
SYSTEM_DATABASES = {'mysql', 'information_schema', 'performance_schema', 'sys'}
LIST_DATABASES = ('--batch', '--skip-column-names', '--default-character-set=utf8mb4',
                  '--execute=SHOW DATABASES')
PROGRESS = re.compile(r'@@PANEL_PROGRESO@@ ([a-z]+)(?: (\d{1,3}))?')
ANSI_CONTROL = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/panel.css': ('panel.css', 'text/css; charset=utf-8'),
    '/panel.js': ('panel.js', 'text/javascript; charset=utf-8'),
}

COMPRESSION = ('zstd,zlib,uncompressed', 'zstd', 'zlib', 'uncompressed')


class PanelBusy(Exception):
    pass


def mysql_credentials(data):
    user = data.get('usuario') if isinstance(data, dict) else None
    password = data.get('contrasena') if isinstance(data, dict) else None
    if not isinstance(user, str) or not user.strip() or len(user) > 128 or not user.isprintable():
        raise ValueError('Escribe un usuario de MySQL válido.')
    if not isinstance(password, str) or any(ord(char) < 32 or ord(char) == 127 for char in password):
        raise ValueError('La contraseña de MySQL debe ir sin saltos de línea ni caracteres de control.')
    return user, password


def read_env(path):
    if not path.is_file():
        return {}
    values = {}
    try:
        lines = path.read_text(encoding='utf-8-sig').splitlines()
    except (OSError, UnicodeError) as error:
        raise ValueError('No se pudo leer .env como UTF-8.') from error
    for number, line in enumerate(lines, 1):
        if not line.strip() or line.lstrip().startswith('#'):
            continue
        key, sep, value = line.partition('=')
        key, value = key.strip(), value.strip()
        if not sep or not re.fullmatch(r'[A-Z_][A-Z_0-9]*', key) or key in values:
            raise ValueError(f'Revisa la línea {number} de .env.')
        # Passwords are literal, including backslashes, #, = and $.
        if len(value) >= 2 and value[0] in ("'", '"') and value[-1] == value[0]:
            value = value[1:-1]
        values[key] = value
    return values


def mysql_option_value(value):
    escaped = value.replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'


def database_names(output):
    names = set(output.decode('utf-8', errors='replace').splitlines())
    return sorted((name for name in names if BASE.fullmatch(name) and name.lower() not in SYSTEM_DATABASES),
                  key=str.casefold)


def folder_path(route):
    if not isinstance(route, str) or not route.strip():
        raise ValueError('Elige una carpeta o escribe su ruta.')
    candidate = Path(route.strip())
    if not candidate.is_absolute() or not re.fullmatch(r'[A-Za-z]:', candidate.drive):
        raise ValueError(r'Usa una ruta completa con letra de unidad, como D:\Respaldos.')
    try:
        folder = candidate.resolve(strict=True)
        if not folder.is_dir() or not re.fullmatch(r'[A-Za-z]:', folder.drive):
            raise ValueError('La ruta debe apuntar a una carpeta en una unidad de Windows.')
    except (OSError, RuntimeError) as error:
        raise ValueError('No se pudo acceder a la carpeta seleccionada.') from error
    return folder


def windows_drives():
    if os.name != 'nt':
        return []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [f'{letter}:\\' for index, letter in enumerate(string.ascii_uppercase) if mask & (1 << index)]


@contextmanager
def mysql_options(credentials):
    if credentials is None:
        yield None, {}
        return
    user, password = credentials
    directory = Path(tempfile.mkdtemp(prefix='rrhh-mysql-'))
    options = directory / 'conexion.cnf'
    try:
        # Older Python versions on Windows ignore mode 0700 in mkdtemp.
        # Restrict the empty directory before writing any credentials.
        if os.name == 'nt' and sys.version_info < (3, 13):
            system = Path(os.environ['SystemRoot']) / 'System32'
            identity = subprocess.check_output(
                [system / 'whoami.exe', '/user', '/fo', 'csv', '/nh'],
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            sid = re.search(rb'S-1-[0-9-]+', identity)
            if not sid:
                raise ValueError('No se pudo identificar la cuenta de Windows.')
            subprocess.run(
                [system / 'icacls.exe', directory, '/inheritance:r', '/grant:r',
                 '*' + sid.group().decode('ascii') + ':(OI)(CI)F'],
                check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        options.write_text(
            f'[client]\nuser={mysql_option_value(user)}\npassword={mysql_option_value(password)}\n',
            encoding='utf-8',
        )
        # Isolate the session from the Windows login paths, including on MySQL 8.0.30.
        yield options, {'MYSQL_TEST_LOGIN_FILE': str(directory / 'sin-perfil.cnf')}
    finally:
        options.unlink(missing_ok=True)
        directory.rmdir()


class Panel:
    def __init__(self):
        self.config = json.loads((ROOT / 'configuracion.json').read_text(encoding='utf-8-sig'))
        self.initial_folder = (ROOT / self.config['carpetaCopias']).resolve()
        self.folder = self.initial_folder
        self.port = self.config['puertoMySqlRemoto']
        self.vpn_ip = self.config['ipVpnLocal']
        self.compression = self.config['compresionRemota']
        if self.compression not in COMPRESSION:
            raise ValueError('Revisa compresionRemota en configuracion.json.')
        socket.inet_pton(socket.AF_INET, self.vpn_ip)
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ValueError('Puerto MySQL remoto inválido.')
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.job = None
        self.history = []
        self.databases = {'remota': None, 'local': None}
        self.saving_mysql = False
        self.settings_errors = []
        self.local_settings_error = False
        try:
            settings = read_env(ROOT / '.env')
        except ValueError as error:
            self.settings_errors.append(str(error))
            settings = {}
            self.local_settings_error = True
        self.default_host = settings.get('MYSQL_REMOTO_HOST', '')
        self.host = self.default_host
        self.default_remote = self.load_credentials(settings, 'REMOTO')
        self.default_local = self.load_credentials(settings, 'LOCAL')
        self.remote_credentials = None
        self.local_credentials = None

    def load_credentials(self, settings, scope):
        user = settings.get(f'MYSQL_{scope}_USUARIO')
        password = settings.get(f'MYSQL_{scope}_PASSWORD')
        try:
            if not user and not password:
                if scope == 'REMOTO' and settings.get('MYSQL_REMOTO_USAR_FICHA') == '1':
                    return self.read_access_file()
                return None
            if not user or password is None or (scope == 'REMOTO' and not password):
                raise ValueError(f'Completa MYSQL_{scope}_USUARIO y MYSQL_{scope}_PASSWORD en .env.')
            return mysql_credentials({'usuario': user, 'contrasena': password})
        except ValueError as error:
            self.settings_errors.append(str(error))
            if scope == 'LOCAL':
                self.local_settings_error = True
            return None

    def access_file(self):
        folder = (ROOT / self.config['carpetaConexion']).resolve()
        files = list(folder.glob(f'*_{self.vpn_ip}.txt'))
        if len(files) == 1 and files[0].is_file() and not files[0].is_symlink():
            return files[0]

    def read_access_file(self):
        file = self.access_file()
        if not file:
            raise ValueError('No se encontró una ficha única para tu IP VPN. Usa la entrada manual.')
        try:
            lines = file.read_text(encoding='utf-8-sig').splitlines()
        except (OSError, UnicodeError) as error:
            raise ValueError('No se pudo leer la ficha de acceso.') from error
        fields = {}
        for line in lines:
            key, sep, value = line.partition(':')
            if sep and key.strip() in ('Servidor (host)', 'Puerto', 'Usuario', 'Contraseña'):
                if key.strip() in fields:
                    raise ValueError('La ficha contiene campos repetidos.')
                fields[key.strip()] = value.strip()
        if fields.get('Servidor (host)') != self.default_host or fields.get('Puerto') != str(self.port):
            raise ValueError('Comprueba el host de .env y el puerto de configuracion.json con la ficha.')
        if not fields.get('Contraseña'):
            raise ValueError('La ficha de acceso no contiene una contraseña.')
        return mysql_credentials({'usuario': fields.get('Usuario'), 'contrasena': fields.get('Contraseña')})

    def check_vpn(self, host):
        try:
            # UDP connect selects a route without sending any application data.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
                route.connect((host, self.port))
                if route.getsockname()[0] == self.vpn_ip:
                    return
        except OSError:
            pass
        raise ValueError('Activa WireGuard y comprueba la ruta y la IP de la VPN antes de conectar.')

    def backups(self, folder):
        files = []
        for path in folder.glob('*.sql'):
            try:
                if path.is_file() and path.resolve().parent == folder:
                    stat = path.stat()
                    if stat.st_size > 0:
                        files.append({'nombre': path.name, 'bytes': stat.st_size, 'fecha': stat.st_mtime})
            except OSError:
                continue
        return sorted(files, key=lambda file: file['fecha'], reverse=True)

    def nearby_folders(self):
        try:
            folders = sorted(self.initial_folder.parent.iterdir(), key=lambda path: path.name.casefold())
            return [
                {'nombre': path.name, 'ruta': str(path)}
                for path in folders if path != ROOT and path.is_dir()
            ]
        except OSError:
            return []

    def state(self):
        with self.lock:
            job = dict(self.job) if self.job else None
            history = list(self.history)
            databases = dict(self.databases)
            folder = self.folder
            host = self.host
        return {
            'tarea': job,
            'historial': history,
            'bases': databases,
            'archivos': self.backups(folder),
            'configuracion': {
                'carpeta': str(folder),
                'carpetasCercanas': self.nearby_folders(),
                'unidades': windows_drives(),
                'servidor': f'{host}:{self.port}' if host else 'Servidor de pruebas',
                'hostRemoto': host,
                'hostPredeterminado': self.default_host,
                'usuarioRemoto': self.default_remote[0] if self.default_remote else '',
                'usuarioLocal': self.default_local[0] if self.default_local else '',
                'localSinContrasena': self.default_local is not None and self.default_local[1] == '',
                'avisos': self.settings_errors,
                'dumpListo': bool(self.dump_path()),
                'mysqlListo': bool(shutil.which(self.config['mysqlExe'])),
                'powerShellListo': bool(shutil.which(self.config['powerShellExe'])),
                'puerto': self.config['puertoMySqlLocal'],
                'origen': self.config['baseOrigenInicial'],
                'local': self.config['baseLocalInicial'],
            },
        }

    def ensure_idle(self):
        if self.saving_mysql:
            raise PanelBusy('Espera a que termine la configuración de MySQL.')
        if self.job and self.job['estado'] == 'en_curso':
            raise PanelBusy('Espera a que termine la operación en curso.')

    @contextmanager
    def connecting(self):
        with self.lock:
            self.ensure_idle()
            self.saving_mysql = True
        try:
            yield
        finally:
            with self.lock:
                self.saving_mysql = False

    def dump_path(self):
        mysql = shutil.which(self.config['mysqlExe'])
        return mysql and shutil.which(str(Path(mysql).with_name('mysqldump.exe')))

    def query_databases(self, credentials, remote, host):
        mysql = shutil.which(self.config['mysqlExe'])
        if not mysql:
            raise ValueError('Configura la ruta de mysql.exe en configuracion.json.')
        if remote:
            if not credentials or not credentials[1]:
                raise ValueError('Escribe el usuario y la contraseña del servidor de pruebas.')
            self.check_vpn(host)
            extra = [f'--host={host}', f'--port={self.port}', f'--bind-address={self.vpn_ip}',
                     '--ssl-mode=REQUIRED', f'--compression-algorithms={self.compression}']
        else:
            extra = ['--host=127.0.0.1', f"--port={self.config['puertoMySqlLocal']}"]
        try:
            with mysql_options(credentials) as (options, env):
                profile = self.config['perfilMySqlLocal']
                connection = ([f'--defaults-file={options}'] if options else
                              ['--no-defaults', f'--login-path={profile}'])
                result = subprocess.run(
                    [mysql, *connection, '--protocol=TCP', *extra,
                     '--connect-timeout=8', '--skip-reconnect', *LIST_DATABASES],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    env={**os.environ, **env}, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15,
                )
            if result.returncode:
                if b'1045' in result.stderr:
                    if remote:
                        raise ValueError('Acceso rechazado. Revisa la cuenta antes de reintentar. Cinco fallos bloquean el acceso un día.')
                    raise ValueError('MySQL local rechazó el usuario o la contraseña.')
                if remote:
                    raise ValueError('No se pudo verificar MySQL remoto. Revisa WireGuard, el servidor y TLS.')
                raise ValueError('Inicia MySQL local y revisa el puerto y la cuenta.')
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError('No se pudo preparar o verificar la conexión con MySQL.') from error
        return database_names(result.stdout)

    def connect_mysql(self, connection, data=None, host=None):
        if connection not in ('remota', 'local'):
            raise ValueError('Elige la conexión a consultar.')
        remote = connection == 'remota'
        if remote:
            host = self.default_host if host is None else host
            try:
                socket.inet_pton(socket.AF_INET, host)
            except (OSError, TypeError, ValueError) as error:
                raise ValueError('Escribe la dirección IPv4 del servidor de pruebas sin puerto.') from error
            if data is None and host != self.default_host:
                raise ValueError('Para otro servidor debes indicar sus propias credenciales.')
        with self.connecting():
            with self.lock:
                self.databases[connection] = None
                if remote:
                    self.remote_credentials = None
                else:
                    self.local_credentials = None
            if data is not None:
                credentials = mysql_credentials(data)
            else:
                credentials = self.default_remote if remote else self.default_local
                if remote and not credentials:
                    raise ValueError('Configura la cuenta de pruebas en .env o usa la entrada manual.')
                if not remote and not credentials and self.local_settings_error:
                    raise ValueError('Revisa .env antes de usar el perfil local o introduce la cuenta manualmente.')
            names = self.query_databases(credentials, remote, host)
            with self.lock:
                if remote:
                    self.host = host
                    self.remote_credentials = credentials
                else:
                    self.local_credentials = credentials
                self.databases[connection] = names
        return names

    def browse_folders(self, data):
        folder = folder_path(data.get('ruta'))
        children = []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir():
                            children.append({'nombre': entry.name, 'ruta': entry.path})
                    except OSError:
                        continue
        except OSError as error:
            raise ValueError('No se pudo leer el contenido de esta carpeta.') from error
        return {
            'ruta': str(folder),
            'padre': str(folder.parent) if folder != folder.parent else None,
            'carpetas': sorted(children, key=lambda entry: entry['nombre'].casefold()),
        }

    def change_folder(self, data):
        folder = folder_path(data.get('ruta'))
        with self.lock:
            self.ensure_idle()
            self.folder = folder

    def command(self, data):
        if not isinstance(data, dict):
            raise ValueError('Solicitud inválida.')
        if data.get('carpeta') != str(self.folder):
            raise ValueError('La carpeta de copias cambió. Revisa la ruta y vuelve a intentarlo.')
        action = data.get('accion')
        name = data.get('base')
        if not isinstance(name, str) or not BASE.fullmatch(name):
            raise ValueError('Escribe un nombre de base de hasta 64 letras, números, guiones o guiones bajos.')
        pwsh = shutil.which(self.config['powerShellExe'])
        if not pwsh:
            raise ValueError('Configura la ruta de PowerShell 7.4 o superior en configuracion.json.')
        command = [pwsh, '-NoLogo', '-NoProfile', '-NonInteractive', '-File', str(ROOT / 'Backup-MySql.ps1')]
        if action == 'descargar':
            if not self.remote_credentials or name not in (self.databases['remota'] or ()):
                raise ValueError('Verifica el acceso al servidor de pruebas antes de descargar.')
            self.check_vpn(self.host)
            dump = self.dump_path()
            if not dump:
                raise ValueError('Se necesita mysqldump.exe junto a mysql.exe.')
            return command + [
                '-BaseOrigen', name, '-Carpeta', str(self.folder), '-DumpExe', dump,
                '-ServidorRemoto', self.host, '-PuertoRemoto', str(self.port),
                '-IpVpnLocal', self.vpn_ip, '-Compresion', self.compression,
            ]
        if action != 'restaurar':
            raise ValueError('Operación inválida.')
        if self.databases['local'] is None:
            raise ValueError('Conecta con MySQL local antes de restaurar.')
        if name.lower() in SYSTEM_DATABASES:
            raise ValueError('Selecciona una base de trabajo.')
        mysql = shutil.which(self.config['mysqlExe'])
        if not mysql:
            raise ValueError('Configura la ruta de mysql.exe en configuracion.json.')
        file = data.get('archivo')
        if not any(entry['nombre'] == file for entry in self.backups(self.folder)):
            raise ValueError('Selecciona un archivo SQL de la carpeta de copias.')
        command += [
            '-BaseLocal', name, '-Archivo', str(self.folder / file), '-MysqlExe', mysql,
            '-PuertoLocal', str(self.config['puertoMySqlLocal']), '-PerfilLocal', self.config['perfilMySqlLocal'],
        ]
        if data.get('reemplazar') is True:
            if name not in (self.databases['local'] or ()):
                raise ValueError('Conecta con MySQL local y selecciona una base existente de la lista.')
            if data.get('confirmacion') != name:
                raise ValueError('Escribe exactamente el nombre de la base para confirmar el reemplazo.')
            backup = data.get('respaldoPrevio', True)
            if type(backup) is not bool:
                raise ValueError('Indica si deseas guardar un respaldo previo.')
            command += ['-Reemplazar', '-ConfirmarReemplazo', name]
            if not backup:
                command.append('-OmitirRespaldoPrevio')
        return command

    def start(self, data):
        with self.lock:
            self.ensure_idle()
            command = self.command(data)
            self.job = {
                'estado': 'en_curso', 'accion': data['accion'], 'base': data['base'],
                'inicio': time.time(), 'salida': '', 'etapa': 'preparar', 'avance': None,
                'reemplazar': data.get('reemplazar') is True,
                'respaldoPrevio': data.get('respaldoPrevio', True),
            }
            credentials = self.local_credentials if data['accion'] == 'restaurar' else self.remote_credentials
            threading.Thread(target=self.run, args=(command, credentials), daemon=False).start()

    def run(self, command, credentials):
        result = 1
        try:
            with mysql_options(credentials) as (options, env):
                if options:
                    command += ['-ArchivoOpciones', str(options)]
                with subprocess.Popen(
                    command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
                    env={**os.environ, **env, 'RRHH_BACKUP_PANEL': '1', 'NO_COLOR': '1'},
                ) as process:
                    for line in process.stdout:
                        message = line.decode('utf-8', errors='replace')
                        progress = PROGRESS.fullmatch(message.strip())
                        if progress:
                            stage, percent = progress.groups()
                            with self.lock:
                                self.job.update(etapa=stage, avance=int(percent) if percent is not None else None)
                        else:
                            self.append(message)
                    result = process.wait()
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            result = 1
            self.append(f'No se pudo completar la operación. {error}')
        finally:
            with self.lock:
                output = ANSI_CONTROL.sub('', self.job['salida'])
                if result and self.job['accion'] == 'descargar' and '1045' in output:
                    self.databases['remota'] = None
                    self.remote_credentials = None
                    output = 'Acceso rechazado. Revisa la cuenta antes de volver a verificarla.'
                if result and self.job['accion'] == 'restaurar' and 'ERROR 1045' in output:
                    self.databases['local'] = None
                    self.local_credentials = None
                    output = 'MySQL local rechazó la conexión. Revisa las credenciales locales.\n' + output
                self.job.update(estado='correcto' if result == 0 else 'error', fin=time.time(), codigo=result, salida=output)
                if result == 0 and self.job['accion'] == 'restaurar' and self.databases['local'] is not None:
                    names = {*self.databases['local'], self.job['base']}
                    self.databases['local'] = sorted(names, key=str.casefold)
                self.history = [
                    {key: value for key, value in self.job.items() if key != 'salida'},
                    *self.history[:7],
                ]

    def append(self, message):
        with self.lock:
            self.job['salida'] = (self.job['salida'] + message)[-24000:]


class Handler(BaseHTTPRequestHandler):
    def respond(self, code, content, content_type):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(content)

    def json(self, code, data):
        self.respond(code, json.dumps(data, ensure_ascii=False).encode(), 'application/json; charset=utf-8')

    def local_host(self):
        if self.headers.get_all('Host') == [self.server.host]:
            return True
        self.json(403, {'error': 'Abre el panel desde su dirección local.'})
        return False

    def do_GET(self):
        if not self.local_host():
            return
        if self.path == '/api/estado':
            self.json(200, self.server.panel.state())
        elif self.path in ASSETS:
            name, content_type = ASSETS[self.path]
            content = (ROOT / 'dist' / name).read_bytes()
            if self.path == '/':
                content = content.replace(b'__PANEL_TOKEN__', self.server.panel.token.encode('ascii'))
            self.respond(200, content, content_type)
        else:
            self.json(404, {'error': 'Ruta desconocida.'})

    def do_POST(self):
        if not self.local_host():
            return
        if self.path not in ('/api/tareas', '/api/carpeta', '/api/carpetas',
                             '/api/mysql/remoto', '/api/mysql/local', '/api/mysql/bases'):
            self.json(404, {'error': 'Ruta desconocida.'})
            return
        token = self.headers.get('X-Panel-Token', '').encode('utf-8')
        if self.headers.get('Origin') != self.server.origin or not secrets.compare_digest(token, self.server.panel.token.encode('ascii')):
            self.json(403, {'error': 'Sesión del panel inválida. Recarga la página.'})
            return
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 8192 or self.headers.get_content_type() != 'application/json':
                raise ValueError('Solicitud inválida.')
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise ValueError('Solicitud inválida.')
            if self.path == '/api/carpeta':
                self.server.panel.change_folder(data)
                self.json(200, {'actualizada': True})
            elif self.path == '/api/carpetas':
                self.json(200, self.server.panel.browse_folders(data))
            elif self.path == '/api/mysql/bases':
                self.json(200, {'bases': self.server.panel.connect_mysql(data.get('conexion'), host=data.get('host'))})
            elif self.path == '/api/mysql/remoto':
                self.json(200, {'verificado': True, 'bases': self.server.panel.connect_mysql('remota', data, data.get('host'))})
            elif self.path == '/api/mysql/local':
                self.json(200, {'verificado': True, 'bases': self.server.panel.connect_mysql('local', data)})
            else:
                self.server.panel.start(data)
                self.json(202, {'iniciada': True})
        except PanelBusy as error:
            self.json(409, {'error': str(error)})
        except (json.JSONDecodeError, UnicodeError):
            self.json(400, {'error': 'Solicitud inválida.'})
        except ValueError as error:
            self.json(400, {'error': str(error)})

    def log_message(self, *_args):
        pass


def main():
    parser = argparse.ArgumentParser(description='Panel local de respaldos MySQL')
    parser.add_argument('--abrir', action='store_true', help='abre el panel en el navegador predeterminado')
    args = parser.parse_args()
    try:
        panel = Panel()
        port = panel.config['puertoPanel']
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError('puertoPanel debe estar entre 1 y 65535.')
        server = ThreadingHTTPServer(('127.0.0.1', port), Handler)
    except (OSError, KeyError, ValueError, TypeError) as error:
        parser.exit(1, f'No se pudo iniciar el panel. Revisa configuracion.json y el puerto. {error}\n')
    with server:
        server.host = f'127.0.0.1:{server.server_port}'
        server.origin = f'http://{server.host}'
        server.panel = panel
        print(f'Panel de respaldos: {server.origin}/', flush=True)
        if args.abrir:
            webbrowser.open(server.origin + '/')
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == '__main__':
    main()
