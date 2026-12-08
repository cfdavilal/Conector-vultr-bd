import argparse
import codecs
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import webbrowser


ROOT = Path(__file__).resolve().parent
BASE = re.compile(r'[a-zA-Z0-9_][a-zA-Z0-9_-]{0,63}')
ANSI_CONTROL = re.compile(r'\x1b\[[0-?]*[ -/]*[@-~]')
UNKNOWN_HOST_KEY = re.compile(r'(?m)^No [^\r\n]+ host key is known for [^\r\n]+')
ASSETS = {
    '/': ('index.html', 'text/html; charset=utf-8'),
    '/panel.css': ('panel.css', 'text/css; charset=utf-8'),
    '/panel.js': ('panel.js', 'text/javascript; charset=utf-8'),
}
SAVE_MYSQL_PROFILE = r'''
set -eu
umask 077
command -v mysql_config_editor >/dev/null && command -v mysql >/dev/null || exit 23
login_file=${MYSQL_TEST_LOGIN_FILE:-"$HOME/.mylogin.cnf"}
login_dir=$(dirname -- "$login_file")
exec 9<"$login_dir"
flock -n 9 || exit 22
[ ! -L "$login_file" ] || exit 20
temp_dir=$(mktemp -d -- "$login_dir/.rrhh-mysql.XXXXXXXX")
staged="$temp_dir/login"
trap 'rm -f -- "$staged"; rmdir -- "$temp_dir"' EXIT
trap 'exit 20' HUP INT TERM
original=''
if [ -e "$login_file" ]; then
    [ -f "$login_file" ] || exit 20
    cp -- "$login_file" "$staged"
    chmod 600 -- "$staged"
    original=$(sha256sum < "$staged")
fi
export MYSQL_TEST_LOGIN_FILE="$staged"
mysql_config_editor set --login-path="$1" --user="$2" --password --skip-warn || exit 20
mysql --no-defaults --login-path="$1" --connect-timeout=8 --batch --execute='SELECT 1' || exit 21
[ ! -L "$login_file" ] || exit 22
current=''
if [ -e "$login_file" ]; then
    [ -f "$login_file" ] || exit 22
    current=$(sha256sum < "$login_file")
fi
[ "$current" = "$original" ] || exit 22
mv -fT -- "$staged" "$login_file"
'''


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


def mysql_option_value(value):
    escaped = value.replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'


@contextmanager
def local_mysql_options(credentials):
    if credentials is None:
        yield None, {}
        return
    if os.name == 'nt' and sys.version_info < (3, 13):
        raise ValueError('Para configurar MySQL local desde el panel se necesita Python 3.13 o superior.')
    user, password = credentials
    directory = Path(tempfile.mkdtemp(prefix='rrhh-mysql-'))
    options = directory / 'conexion.cnf'
    try:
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
        self.ssh_config = ROOT / 'ssh_config'
        self.token = secrets.token_urlsafe(32)
        self.lock = threading.Lock()
        self.job = None
        self.saving_mysql = False
        self.local_credentials = None

    def ssh_ready(self):
        if not self.ssh_config.is_file():
            return False
        config = self.ssh_config.read_text(encoding='utf-8-sig')
        return 'IP_O_DOMINIO_VULTR' not in config and 'USUARIO_SSH' not in config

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
            folder = self.folder
            local_verified = self.local_credentials is not None
        return {
            'tarea': job,
            'archivos': self.backups(folder),
            'configuracion': {
                'carpeta': str(folder),
                'carpetasCercanas': self.nearby_folders(),
                'ssh': self.config['servidorSsh'],
                'sshListo': self.ssh_ready(),
                'perfilMySqlRemoto': self.config['perfilMySqlRemoto'],
                'mysqlListo': bool(shutil.which(self.config['mysqlExe'])),
                'mysqlLocalVerificado': local_verified,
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

    def save_remote_mysql(self, data):
        user, password = mysql_credentials(data)
        if not password:
            raise ValueError('Escribe la contraseña de MySQL de Vultr.')
        secret = password.encode('utf-8')
        if len(secret) > 79:
            raise ValueError('mysql_config_editor admite hasta 79 bytes en el campo de contraseña.')

        alias = self.config['servidorSsh']
        profile = self.config['perfilMySqlRemoto']
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', alias) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]*', profile):
            raise ValueError('Revisa el alias SSH y el nombre del perfil MySQL en configuracion.json.')
        if not self.ssh_ready():
            raise ValueError('Completa ssh_config para conectar con Vultr.')
        ssh = shutil.which('ssh.exe')
        if not ssh:
            raise ValueError('Se necesita el cliente OpenSSH de Windows.')
        remote = shlex.join(['sh', '-c', SAVE_MYSQL_PROFILE, 'guardar-perfil', profile, user])
        command = [ssh, '-F', str(self.ssh_config), '-T', '-o', 'StrictHostKeyChecking=yes', '-o', 'BatchMode=yes',
                   '-o', 'ClearAllForwardings=yes', '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=8', alias, remote]

        with self.lock:
            self.ensure_idle()
            self.saving_mysql = True
        try:
            result = subprocess.run(
                command, input=secret + b'\n', stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW, timeout=30,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError('No se completó la conexión con Vultr. Vuelve a intentarlo.') from error
        finally:
            with self.lock:
                self.saving_mysql = False

        if result.returncode:
            errors = {
                21: 'MySQL no pudo iniciar sesión con esos datos. Revisa el usuario y la contraseña de Vultr.',
                22: 'El perfil se está editando o cambió durante la operación. Vuelve a intentarlo.',
                23: 'En Vultr se necesitan mysql y mysql_config_editor.',
                255: 'SSH no pudo entrar a Vultr. Revisa la clave SSH y la huella del servidor.',
            }
            raise ValueError(errors.get(result.returncode, 'Vultr no pudo guardar el perfil MySQL.'))

    def verify_local_mysql(self, data):
        credentials = mysql_credentials(data)
        mysql = shutil.which(self.config['mysqlExe'])
        if not mysql:
            raise ValueError('Configura la ruta de mysql.exe en configuracion.json.')
        port = self.config['puertoMySqlLocal']
        with self.lock:
            self.ensure_idle()
            self.saving_mysql = True
        try:
            with local_mysql_options(credentials) as (options, env):
                result = subprocess.run(
                    [mysql, f'--defaults-file={options}', '--protocol=TCP', '--host=127.0.0.1', f'--port={port}',
                     '--connect-timeout=8', '--batch', '--execute=SELECT 1'],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                    env={**os.environ, **env}, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15,
                )
            if result.returncode:
                if b'1045' in result.stderr:
                    raise ValueError('MySQL local rechazó el usuario o la contraseña. Usa los datos de tu conexión local.')
                if b'2003' in result.stderr:
                    raise ValueError(f'Inicia MySQL local y comprueba que escucha en el puerto {port}.')
                raise ValueError('MySQL local no pudo verificar el acceso. Revisa la conexión y la configuración.')
            with self.lock:
                self.local_credentials = credentials
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ValueError('No se pudo verificar la conexión con MySQL local.') from error
        finally:
            with self.lock:
                self.saving_mysql = False

    def change_folder(self, data):
        route = data.get('ruta') if isinstance(data, dict) else None
        if not isinstance(route, str) or not route.strip():
            raise ValueError('Elige una carpeta o escribe su ruta.')
        candidate = Path(route.strip())
        if not candidate.is_absolute() or not re.fullmatch(r'[A-Za-z]:', candidate.drive):
            raise ValueError(r'Usa una ruta completa con letra de unidad, como D:\Respaldos.')
        try:
            folder = candidate.resolve(strict=True)
            if not folder.is_dir():
                raise ValueError('La ruta debe apuntar a una carpeta existente.')
        except (OSError, RuntimeError) as error:
            raise ValueError('No se pudo acceder a la carpeta seleccionada.') from error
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
            if not self.ssh_ready():
                raise ValueError('Completa ssh_config antes de descargar.')
            return command + [
                '-BaseOrigen', name, '-Carpeta', str(self.folder), '-ConfigSsh', str(self.ssh_config),
                '-ServidorSsh', self.config['servidorSsh'], '-PerfilRemoto', self.config['perfilMySqlRemoto'],
                '-SshSinInteraccion',
            ]
        if action != 'restaurar':
            raise ValueError('Operación inválida.')
        if name.lower() in {'mysql', 'information_schema', 'performance_schema', 'sys'}:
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
            if data.get('confirmacion') != name:
                raise ValueError('Escribe exactamente el nombre de la base para confirmar el reemplazo.')
            command += ['-Reemplazar', '-ConfirmarReemplazo', name]
        return command

    def start(self, data):
        with self.lock:
            self.ensure_idle()
            command = self.command(data)
            self.job = {
                'estado': 'en_curso', 'accion': data['accion'], 'base': data['base'],
                'inicio': time.time(), 'salida': '',
            }
            credentials = self.local_credentials if data['accion'] == 'restaurar' else None
            threading.Thread(target=self.run, args=(command, credentials), daemon=False).start()

    def run(self, command, credentials):
        result = 1
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        try:
            with local_mysql_options(credentials) as (options, env):
                if options:
                    command += ['-ArchivoOpcionesLocal', str(options)]
                with subprocess.Popen(
                    command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT, creationflags=subprocess.CREATE_NO_WINDOW,
                    env={**os.environ, **env, 'RRHH_BACKUP_PANEL': '1', 'NO_COLOR': '1'},
                ) as process:
                    while chunk := process.stdout.read1(4096):
                        self.append(decoder.decode(chunk))
                    self.append(decoder.decode(b'', final=True))
                    result = process.wait()
        except (OSError, ValueError) as error:
            result = 1
            self.append(f'No se pudo completar la operación. {error}')
        finally:
            with self.lock:
                output = ANSI_CONTROL.sub('', self.job['salida'])
                if result and self.job['accion'] == 'descargar' and (unknown_host := UNKNOWN_HOST_KEY.search(output)):
                    alias = self.config['servidorSsh']
                    output = (
                        'Falta registrar la huella SSH del servidor.\n\n'
                        'En PowerShell, desde la carpeta del panel, ejecuta:\n'
                        f'    ssh -F .\\ssh_config -o StrictHostKeyChecking=ask {alias}\n\n'
                        'Compara la huella con la de tu servidor desde una sesión de confianza o la consola de Vultr. '
                        'Si coincide, escribe yes y vuelve a intentar la descarga. Consulta LEEME.txt para ver los pasos.\n\n'
                        f'OpenSSH: {unknown_host.group()}'
                    )
                if result and self.job['accion'] == 'restaurar' and 'ERROR 1045' in output:
                    output = (
                        'MySQL local rechazó la conexión. En «Restaurar en mi PC», abre «Configurar acceso MySQL local» '
                        'y pulsa «Verificar acceso» con los datos de tu conexión local.\n\n' + output
                    )
                self.job.update(estado='correcto' if result == 0 else 'error', fin=time.time(), codigo=result, salida=output)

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
        if self.path not in ('/api/tareas', '/api/carpeta', '/api/mysql/remoto', '/api/mysql/local'):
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
            if self.path == '/api/carpeta':
                self.server.panel.change_folder(data)
                self.json(200, {'actualizada': True})
            elif self.path == '/api/mysql/remoto':
                self.server.panel.save_remote_mysql(data)
                self.json(200, {'guardado': True})
            elif self.path == '/api/mysql/local':
                self.server.panel.verify_local_mysql(data)
                self.json(200, {'verificado': True})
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
