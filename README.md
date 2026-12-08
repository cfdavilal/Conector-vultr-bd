# Conector Vultr y MySQL

Panel para Windows que descarga respaldos de una base MySQL alojada en Vultr y los restaura en una instancia MySQL en tu PC. Sirve para preparar una base local de pruebas a partir de una copia de producción o de otro entorno.

El panel se abre en el navegador y escucha en `127.0.0.1`. Usa SSH para ejecutar `mysqldump` en Vultr y guarda el resultado como un archivo `.sql` con fecha y hora. La restauración se conecta por TCP al MySQL local.

## Requisitos

| Dónde | Qué necesitas |
| --- | --- |
| Windows | Python 3.8 o superior como `python.exe`. El formulario de acceso MySQL local requiere Python 3.13 o superior. El panel usa la biblioteca estándar de Python. |
| Windows | PowerShell 7.4 o superior (`pwsh.exe`) y el cliente OpenSSH (`ssh.exe`) para conectarte a Vultr. |
| MySQL local | Una instancia en ejecución y el cliente Oracle MySQL 8.x (`mysql.exe`). Para respaldar una base local antes de reemplazarla, `mysqldump.exe` debe estar junto a `mysql.exe`. |
| Vultr | Acceso SSH al servidor y las herramientas `mysql`, `mysqldump` y `mysql_config_editor` disponibles en la sesión remota. |

La cuenta MySQL de Vultr debe poder exportar la base de origen, incluidas sus vistas y disparadores. La cuenta local debe poder crear la base e importar sus objetos. Para reemplazar una base local también necesita permisos para respaldarla y borrarla.

## Instalación

### 1. Clona el repositorio

En PowerShell, ejecuta estos comandos para descargar el proyecto y crear una carpeta de respaldos fuera del repositorio.

```powershell
git clone https://github.com/cfdavilal/Conector-vultr-bd.git
Set-Location Conector-vultr-bd
New-Item -ItemType Directory -Path ..\respaldos-mysql -Force
```

### 2. Crea `configuracion.json`

Guarda este ejemplo como `configuracion.json` junto a `panel.py`. Cambia los nombres de las bases y el puerto de MySQL según tu entorno.

```json
{
  "puertoPanel": 8765,
  "carpetaCopias": "../respaldos-mysql",
  "servidorSsh": "vultr-respaldos",
  "perfilMySqlRemoto": "respaldo-vultr",
  "perfilMySqlLocal": "respaldo-local",
  "puertoMySqlLocal": 3306,
  "mysqlExe": "mysql.exe",
  "powerShellExe": "pwsh.exe",
  "baseOrigenInicial": "mi_base_remota",
  "baseLocalInicial": "mi_base_pruebas"
}
```

`carpetaCopias` admite una ruta absoluta o una ruta relativa a la carpeta del proyecto. Si un ejecutable no está en el `PATH`, escribe su ruta completa en el JSON. Usa barras dobles en las rutas de Windows, como `"C:\\ruta\\a\\mysql.exe"`. Reinicia el panel después de editar este archivo.

### 3. Configura el acceso SSH a Vultr

Crea un archivo llamado `ssh_config` junto a `panel.py`. Sustituye el servidor, el usuario, el puerto y la ruta de tu llave privada. El valor de `Host` debe coincidir con `servidorSsh` en el JSON.

```sshconfig
Host vultr-respaldos
    HostName servidor.example.com
    User usuario_ssh
    Port 22
    IdentityFile "C:/ruta/privada/mi_clave_ssh"
    IdentitiesOnly yes
```

En la consola de Vultr o desde una sesión de confianza en el servidor, consulta la huella de la clave Ed25519 del servidor.

```bash
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Desde PowerShell en tu PC, inicia una primera conexión. Acepta la huella solo si coincide con la que verificaste en Vultr.

```powershell
ssh -F .\ssh_config -o StrictHostKeyChecking=ask vultr-respaldos exit
```

El panel se conecta sin pedir datos en la terminal. Si tu llave tiene frase de paso, cárgala con `ssh-add` después de iniciar el servicio `ssh-agent`. Comprueba la conexión con este comando.

```powershell
ssh -F .\ssh_config -o BatchMode=yes -o StrictHostKeyChecking=yes vultr-respaldos exit
```

### 4. Abre el panel y configura MySQL

Haz doble clic en `Abrir panel.cmd` o ejecuta el siguiente comando. Con la configuración del ejemplo, el navegador abrirá [http://127.0.0.1:8765/](http://127.0.0.1:8765/). Mantén abierta la terminal hasta que termine la operación.

```powershell
python.exe .\panel.py --abrir
```

- **MySQL de Vultr.** En **Descargar respaldo → Configurar acceso MySQL de Vultr**, escribe el usuario y la contraseña de MySQL y pulsa **Verificar y guardar**. El panel comprueba el acceso por SSH y guarda el perfil indicado en `perfilMySqlRemoto` en el servidor.
- **MySQL local.** Inicia MySQL en tu PC. En **Restaurar en mi PC → Configurar acceso MySQL local**, pulsa **Verificar acceso** después de ingresar los datos. Puedes dejar la contraseña vacía si tu cuenta local funciona así. El acceso verificado dura hasta que cierres el panel.

Para conservar el perfil local entre sesiones o usar Python 3.8 a 3.12, registra el perfil con el cliente de MySQL desde PowerShell. Sustituye `usuario_local` por tu usuario. Si `mysql_config_editor.exe` está fuera del `PATH`, ejecútalo con su ruta completa. El nombre del perfil debe coincidir con `perfilMySqlLocal`.

```powershell
mysql_config_editor.exe set --login-path=respaldo-local --user=usuario_local --password
```

## Descargar y restaurar

1. **Elige la carpeta.** Usa **Cambiar carpeta** para seleccionar una carpeta existente o escribir su ruta completa. Esa selección dura hasta cerrar el panel. Para conservarla, actualiza `carpetaCopias`.
2. **Descarga el respaldo.** Escribe el nombre de la base en Vultr y pulsa **Descargar respaldo**. Consulta el resultado en **Actividad**. La descarga incluye tablas, datos, vistas y disparadores. Las rutinas almacenadas y los eventos quedan fuera del respaldo remoto con las opciones actuales.
3. **Restaura en una base nueva.** En **Restaurar en mi PC**, selecciona el archivo `.sql`, escribe un nombre de base local que aún no exista y pulsa **Restaurar copia**. Usa un archivo de confianza, generado con `mysqldump` para una sola base, sin `--databases` y con el marcador final de fecha que genera `--dump-date`.
4. **Reemplaza una base local existente cuando lo necesites.** Detén la aplicación que usa esa base, marca **Reemplazar una base existente** y escribe su nombre exacto. Antes de borrarla, el script guarda `local_antes_de_reemplazar_<base>_<fecha>.sql` junto al archivo de origen. Si falla la importación, usa esa copia para recuperar la base anterior de forma manual.

## Uso desde PowerShell

También puedes ejecutar el script directamente con PowerShell 7.4 o superior. Estos ejemplos usan los mismos perfiles y rutas de la instalación. Cambia el nombre del archivo SQL por el de tu respaldo.

```powershell
# Descarga desde Vultr
.\Backup-MySql.ps1 -BaseOrigen mi_base_remota -Carpeta ..\respaldos-mysql -ConfigSsh .\ssh_config -ServidorSsh vultr-respaldos -PerfilRemoto respaldo-vultr

# Restaura en una base nueva de tu PC
.\Backup-MySql.ps1 -BaseLocal mi_base_pruebas -Archivo '..\respaldos-mysql\mi_respaldo.sql' -PerfilLocal respaldo-local -PuertoLocal 3306 -MysqlExe mysql.exe
```

## Solución de problemas

| Síntoma | Qué revisar |
| --- | --- |
| El panel no abre | Comprueba que `python.exe` está disponible, que `configuracion.json` existe y que el JSON es válido. Si el puerto está ocupado, cambia `puertoPanel` y reinicia. |
| SSH indica que desconoce la clave del servidor | Completa la verificación inicial de la huella SSH y repite la descarga. |
| El panel no encuentra PowerShell o MySQL | Revisa `powerShellExe` y `mysqlExe`. Puedes indicar la ruta completa de cada ejecutable. |
| MySQL local devuelve `1045` o `2003` | Verifica el usuario y la contraseña para `1045`. Para `2003`, confirma que MySQL esté iniciado y escuche en `127.0.0.1` en el puerto de `puertoMySqlLocal`. |
| El SQL aparece como incompleto o no se muestra | Confirma que está en la carpeta elegida, que es un `.sql` con contenido y que termina con el marcador de fecha de `mysqldump`. |

## Archivos del proyecto

| Archivo | Función |
| --- | --- |
| [`Abrir panel.cmd`](Abrir%20panel.cmd) | Inicia el panel y abre el navegador. |
| [`panel.py`](panel.py) | Sirve la interfaz y coordina las operaciones y la configuración de acceso. |
| [`Backup-MySql.ps1`](Backup-MySql.ps1) | Descarga, valida y restaura respaldos. |
| [`dist/`](dist/) | Contiene el HTML, CSS y JavaScript que usa el panel. |
| [`LEEME.txt`](LEEME.txt) | Conserva las notas operativas de la instalación original. |

Mantén las llaves privadas, los perfiles MySQL y las copias SQL fuera de Git. El [`.gitignore`](.gitignore) excluye la configuración local, `KEYS/` y los archivos de respaldo `.sql` y `.sql.gz`.
