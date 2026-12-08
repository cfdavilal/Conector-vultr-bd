# Conector Vultr y MySQL

Panel para Windows que descarga respaldos de una base MySQL alojada en Vultr y los restaura en una instancia MySQL en tu PC. Sirve para preparar una base local de pruebas a partir de una copia de producción o de otro entorno.

El panel se abre en el navegador y escucha en `127.0.0.1`. Usa SSH para ejecutar `mysqldump` en Vultr y guarda el resultado como un archivo `.sql` con fecha y hora. La restauración se conecta por TCP al MySQL local.

## Requisitos

| Dónde | Qué necesitas |
| --- | --- |
| Windows | Python 3.8 o superior como `python.exe`. El formulario de acceso MySQL local requiere Python 3.13 o superior. El panel usa la biblioteca estándar de Python. |
| Windows | PowerShell 7.4 o superior (`pwsh.exe`) y el cliente OpenSSH (`ssh.exe`) para conectarte a Vultr. |
| MySQL local | Una instancia en ejecución y el cliente Oracle MySQL 8.x (`mysql.exe`). Si eliges guardar un respaldo previo al reemplazo, `mysqldump.exe` debe estar junto a `mysql.exe`. |
| Vultr | Acceso SSH al servidor y las herramientas `mysql`, `mysqldump` y `mysql_config_editor` disponibles en la sesión remota. |

La cuenta MySQL de Vultr debe poder exportar la base de origen, incluidas sus vistas y disparadores. La cuenta local debe poder crear la base e importar sus objetos. Para reemplazar una base existente necesita permiso para borrarla y, si activas la copia previa, también para respaldarla.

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

Al abrir el panel, el asistente te pide primero la conexión a Vultr y luego la de MySQL local. Puedes usar **Saltar** en cualquiera de los pasos y volver desde **Conexiones**.

- **MySQL de Vultr.** Ingresa el usuario y la contraseña de MySQL y pulsa **Conectar y continuar**. El panel verifica el acceso por SSH y guarda el perfil indicado en `perfilMySqlRemoto` en el servidor.
- **MySQL local.** Inicia la instancia en tu PC y conecta con tu usuario y contraseña. Puedes dejar la contraseña vacía si la cuenta local funciona así. El acceso verificado dura hasta que cierres el panel.
- **Usar perfil guardado.** Usa los perfiles configurados en `configuracion.json` para listar las bases y operar sin volver a ingresar las credenciales.

Para conservar el perfil local entre sesiones o usar Python 3.8 a 3.12, registra el perfil con el cliente de MySQL desde PowerShell. Sustituye `usuario_local` por tu usuario. Si `mysql_config_editor.exe` está fuera del `PATH`, ejecútalo con su ruta completa. El nombre del perfil debe coincidir con `perfilMySqlLocal`.

```powershell
mysql_config_editor.exe set --login-path=respaldo-local --user=usuario_local --password
```

## Descargar y restaurar

1. **Elige la carpeta.** En **Cambiar carpeta** puedes navegar por las unidades y subcarpetas o pegar una ruta completa. La selección dura hasta cerrar el panel. Para conservarla, actualiza `carpetaCopias`.
2. **Descarga el respaldo.** Conecta con Vultr, busca la base por nombre, selecciónala y pulsa **Descargar respaldo**. La copia incluye tablas, datos, vistas y disparadores. Las rutinas almacenadas y los eventos quedan fuera de la descarga con las opciones actuales.
3. **Restaura en una base nueva.** Conecta con MySQL local, selecciona el archivo `.sql` y elige **Base nueva**. Escribe un nombre que aún no exista y pulsa **Restaurar copia**. Usa un archivo de confianza generado para una sola base con `mysqldump`, sin `--databases` y con el marcador de fecha de `--dump-date`.
4. **Reemplaza una base existente.** Elige **Base existente**, busca y selecciona el destino y confirma su nombre exacto. Detén la aplicación que usa esa base antes de restaurar. El reemplazo borra y vuelve a crear la base. La casilla **Guardar un respaldo antes de reemplazar** viene desmarcada. Al activarla, el script guarda `local_antes_de_reemplazar_<base>_<fecha>.sql` junto al archivo que vas a importar. Puedes usar esa copia para recuperar manualmente la base anterior.

Las listas muestran las bases visibles para la cuenta conectada que el script admite. Se excluyen las bases internas de MySQL. Los nombres admitidos pueden contener letras ASCII, dígitos, guiones y guiones bajos, hasta 64 caracteres. El primer carácter debe ser una letra, un dígito o un guion bajo.

En **Actividad** puedes ver la etapa actual, el tiempo transcurrido y, durante el envío del SQL a MySQL, el porcentaje de bytes enviados. El panel confirma el resultado cuando termina el cliente. Puedes consultar el historial de la sesión y abrir el detalle de la operación más reciente.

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
