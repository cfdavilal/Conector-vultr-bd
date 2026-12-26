# Conector MySQL por VPN

Panel para Windows que descarga una base de pruebas en formato SQL y restaura copias en MySQL local. El panel escucha únicamente en `127.0.0.1`. La descarga utiliza la VPN que activas en Windows y exige TLS en MySQL. Puedes restaurar sin VPN. El programa solo realiza cambios de bases en la instancia local.

## Inicio rápido

1. Inicia WireGuard para descargar e inicia MySQL local si vas a restaurar.
2. Abre **Abrir panel.cmd**. Mantén abierta la terminal hasta que termine la operación. También puedes ejecutar `python.exe panel.py --abrir`.
3. Comprueba **Servidor (host)** y el usuario en el primer paso. Pulsa **Conectar y continuar** para consultar las bases visibles. En el segundo paso conecta con la cuenta local. Puedes saltar cualquiera de los dos pasos y volver desde **Conexiones**.
4. Para cambiar de cuenta durante la sesión, elige **Usar otra cuenta**. Para cambiar los valores que aparecen al iniciar, edita `.env` junto a `panel.py`, cierra la terminal y vuelve a abrir el panel.

## Instalación en otro equipo

Se necesitan Python 3.10 o superior, PowerShell 7.4 o superior y los clientes de Oracle MySQL 8.0.30 o compatible. Coloca `mysql.exe` y `mysqldump.exe` en el mismo directorio. El panel usa la biblioteca estándar de Python. La conexión MySQL funciona sin SSH.

Si es una instalación nueva, crea los archivos privados desde las plantillas. Conserva los que ya existan.

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
if (!(Test-Path configuracion.json)) { Copy-Item configuracion.example.json configuracion.json }
```

Las IP de las plantillas son ejemplos. Usa las que te asignó el administrador. En `configuracion.json` ajusta los siguientes valores.

| Campo | Uso |
| --- | --- |
| `ipVpnLocal` | IPv4 de este equipo dentro del túnel WireGuard. |
| `puertoMySqlRemoto` | Puerto de MySQL en el servidor de pruebas. |
| `puertoMySqlLocal` | Puerto de MySQL en 127.0.0.1. |
| `carpetaCopias` | Directorio inicial de archivos SQL. |
| `carpetaConexion` | Carpeta de la ficha del administrador, si la usas. |
| `mysqlExe`, `powerShellExe` | Rutas de los programas o nombres disponibles en PATH. |
| `puertoPanel` | Puerto del panel en localhost. |
| `baseOrigenInicial`, `baseLocalInicial` | Base a seleccionar si figura en la lista y nombre sugerido al crear una base local. |
| `perfilMySqlLocal` | Perfil local opcional de mysql_config_editor. |
| `compresionRemota` | Usa `zstd,zlib,uncompressed` para negociar o indica `zlib`, `zstd` o `uncompressed` para probar un algoritmo concreto. |

Las carpetas relativas se resuelven desde la ubicación de `panel.py`. Si mueves el clon, comprueba estas rutas. En JSON usa barras normales o duplica cada barra inversa de Windows.

## Cuentas predeterminadas

Guarda `.env` en UTF-8. No compartas ese archivo, la ficha ni la configuración de WireGuard. El archivo .env almacena en texto claro los valores que escribas. Limita su acceso a tu cuenta de Windows. Git excluye .env, configuracion.json y los respaldos.

```dotenv
MYSQL_REMOTO_HOST=192.0.2.1
MYSQL_REMOTO_USAR_FICHA=1
MYSQL_REMOTO_USUARIO=
MYSQL_REMOTO_PASSWORD=
MYSQL_LOCAL_USUARIO=
MYSQL_LOCAL_PASSWORD=
```

- **Servidor de pruebas.** Introduce la IPv4 del servidor en `MYSQL_REMOTO_HOST`. El campo del asistente permite cambiarla durante la sesión. Para otra IP se piden credenciales manuales. La descarga usa el host cuya conexión se verificó. La ruta de red debe usar la IP local configurada para la VPN.
- **Ficha del administrador.** Si los dos campos de cuenta remota están vacíos y `MYSQL_REMOTO_USAR_FICHA=1`, se busca un único archivo de texto terminado en `_<ipVpnLocal>.txt` en la carpeta de conexión. El panel verifica que los campos «Servidor (host)» y «Puerto» coincidan antes de usar «Usuario» y «Contraseña». El fichero .conf de WireGuard se administra por separado.
- **Cuenta remota directa.** Puedes completar usuario y contraseña en .env. Ambos tienen prioridad sobre la ficha. Con el valor 0 se desactiva la lectura de la ficha.
- **Cuenta local.** Indica tu usuario local y su contraseña. Deja el valor de `MYSQL_LOCAL_PASSWORD=` vacío si tu usuario no exige contraseña. Con ambos campos vacíos puedes introducirlos manualmente o elegir el perfil local de MySQL.
- **Formato.** Una variable por línea. Usa comillas simples o dobles para conservar espacios en los extremos. Los caracteres #, =, $ y las barras inversas dentro del valor son literales. Escribe los comentarios en líneas independientes.

El asistente muestra el usuario y un indicador de contraseña configurada. La contraseña predeterminada queda en el proceso local. Los clientes reciben un archivo temporal privado que se elimina al terminar. El panel no inicia conexiones al abrirse ni reintenta una contraseña fallida. Comprueba la ficha antes de reintentar si se rechaza el acceso.

## Descarga y restauración

**Descargar.** Elige una base en el buscador y pulsa **Descargar respaldo**. El panel excluye las bases del sistema. Se genera un archivo con fecha en la carpeta seleccionada. La extensión cambia de .part a .sql cuando mysqldump termina correctamente y se valida el marcador final. La descarga incluye tablas, datos, vistas y disparadores según los permisos de la cuenta. Las rutinas y los eventos quedan fuera de la descarga remota.

**Restaurar.** Elige una copia de confianza generada con mysqldump para una sola base sin `--databases`. La validación del marcador y de la cabecera no garantiza que el contenido sea seguro. Para probar, crea una base nueva. Comprueba después las vistas y los disparadores que dependen de un usuario DEFINER del servidor. Si ese usuario falta en local, una vista puede fallar al consultarla aunque termine la importación.

**Reemplazar.** Detén primero las aplicaciones que escriben en la base. Selecciona la base existente y escribe su nombre exacto. La copia previa está marcada por defecto. Si la desmarcas, se elimina la base anterior sin crear un archivo de recuperación. El reemplazo no es atómico. Si falla tras el borrado, usa la copia local_antes_de_reemplazar_…sql. Esta copia solicita también rutinas y eventos.

## Rendimiento

El cliente mysqldump se ejecuta en el PC con una transacción consistente para InnoDB, lectura por flujo, inserciones agrupadas y sin consultas de estadísticas de columnas. Evita cambios de estructura durante la copia. Las tablas no transaccionales pueden cambiar durante la lectura. MySQL negocia compresión por la red. El archivo final queda en SQL sin comprimir.

El panel informa del volumen SQL generado cada 15 segundos durante la descarga. La restauración envía bloques de 1 MiB al cliente mysql y muestra el porcentaje enviado. Los archivos nuevos agrupan las confirmaciones por tabla. Para tablas muy grandes esto puede aumentar el tamaño de una transacción. Espera a que MySQL confirme el final.

Los MiB/s se refieren a datos SQL en disco. Para comparar herramientas, usa la misma base, VPN, hora de carga y opciones de exportación. Un proceso ejecutado en el servidor evita viajes de red para consultar los metadatos de cada tabla. Si la latencia domina el tiempo total, consulta con el administrador la posibilidad de generar una copia comprimida en el servidor y descargar el archivo por un canal autorizado.
