#Requires -Version 7.4

[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory, ParameterSetName = 'Descarga')]
    [ValidatePattern('\A[A-Za-z0-9_][A-Za-z0-9_-]{0,63}\z')]
    [string] $BaseOrigen,

    [Parameter(Mandatory, ParameterSetName = 'Descarga')]
    [string] $Carpeta,

    [Parameter(ParameterSetName = 'Descarga')]
    [ValidatePattern('\A[A-Za-z0-9][A-Za-z0-9_.-]*\z')]
    [string] $ServidorSsh = 'vultr-rrhh',

    [Parameter(ParameterSetName = 'Descarga')]
    [ValidatePattern('\A[A-Za-z0-9][A-Za-z0-9_-]*\z')]
    [string] $PerfilRemoto = 'respaldo-vultr',

    [Parameter(ParameterSetName = 'Descarga')]
    [string] $ConfigSsh,

    [Parameter(ParameterSetName = 'Descarga')]
    [switch] $SshSinInteraccion,

    [Parameter(Mandatory, ParameterSetName = 'Restauracion')]
    [ValidatePattern('\A[A-Za-z0-9_][A-Za-z0-9_-]{0,63}\z')]
    [string] $BaseLocal,

    [Parameter(Mandatory, ParameterSetName = 'Restauracion')]
    [string] $Archivo,

    [Parameter(ParameterSetName = 'Restauracion')]
    [string] $PerfilLocal = 'rrhh-local',

    [Parameter(ParameterSetName = 'Restauracion')]
    [string] $ArchivoOpcionesLocal,

    [Parameter(ParameterSetName = 'Restauracion')]
    [ValidateRange(1, 65535)]
    [int] $PuertoLocal = 3306,

    [Parameter(ParameterSetName = 'Restauracion')]
    [string] $MysqlExe = 'mysql.exe',

    [Parameter(ParameterSetName = 'Restauracion')]
    [switch] $Reemplazar,

    [Parameter(ParameterSetName = 'Restauracion')]
    [switch] $OmitirRespaldoPrevio,

    [Parameter(ParameterSetName = 'Restauracion')]
    [string] $ConfirmarReemplazo
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
if ($env:RRHH_BACKUP_PANEL -eq '1') {
    [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
    $PSStyle.OutputRendering = 'PlainText'
}
$opcionesDump = @('--single-transaction', '--quick', '--no-tablespaces', '--set-gtid-purged=OFF',
    '--hex-blob', '--comments', '--dump-date')

function Write-PanelStage([string] $Etapa, [int] $Porcentaje = -1) {
    if ($env:RRHH_BACKUP_PANEL -eq '1') {
        $detalle = if ($Porcentaje -ge 0) { " $Porcentaje" } else { '' }
        [Console]::WriteLine("@@PANEL_PROGRESO@@ $Etapa$detalle")
    }
}

function Assert-DumpCompleto([IO.FileStream] $Flujo) {
    $cola = [byte[]]::new([int][Math]::Min(4096, $Flujo.Length))
    $Flujo.Position = $Flujo.Length - $cola.Length
    $Flujo.ReadExactly($cola)
    $Flujo.Position = 0
    if ([Text.Encoding]::UTF8.GetString($cola) -notmatch '(?m)^-- Dump completed on [^\r\n]+\r?\n?\z') {
        throw 'El archivo debe ser un dump SQL completo de mysqldump con el marcador final de fecha.'
    }
}

function Save-Dump([string] $Directorio, [string] $Nombre, [string] $Ejecutable, [string[]] $Argumentos,
    [switch] $MostrarValidacion) {
    $marca = Get-Date -Format 'yyyy-MM-dd_HHmmssfff'
    $final = Join-Path $Directorio "${Nombre}_${marca}.sql"
    $temporal = "$final.$([Guid]::NewGuid().ToString('N')).part"
    try {
        & $Ejecutable @Argumentos > $temporal
        if ($LASTEXITCODE -ne 0) {
            throw "Falló la generación del respaldo (código $LASTEXITCODE)."
        }
        if ($MostrarValidacion) { Write-PanelStage validar }
        $flujo = [IO.File]::OpenRead($temporal)
        try { Assert-DumpCompleto $flujo } finally { $flujo.Dispose() }
        [IO.File]::Move($temporal, $final)
        return $final
    }
    finally {
        [IO.File]::Delete($temporal)
    }
}

if ($PSCmdlet.ParameterSetName -eq 'Descarga') {
    $ssh = Get-Command ssh.exe -CommandType Application | Select-Object -First 1 -ExpandProperty Source
    $destino = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Carpeta)
    if ($PSCmdlet.ShouldProcess($destino, "Descargar $BaseOrigen desde $ServidorSsh")) {
        [void][IO.Directory]::CreateDirectory($destino)
        $remoto = "mysqldump --no-defaults --login-path=$PerfilRemoto $($opcionesDump -join ' ') $BaseOrigen"
        $sshArgs = @('-n', '-T', '-C', '-o', 'StrictHostKeyChecking=yes', '-o', 'ClearAllForwardings=yes',
            '-o', 'ConnectTimeout=15')
        if ($ConfigSsh) { $sshArgs += @('-F', (Get-Item -LiteralPath $ConfigSsh).FullName) }
        if ($SshSinInteraccion) { $sshArgs += @('-o', 'BatchMode=yes') }
        Write-PanelStage descargar
        Save-Dump $destino $BaseOrigen $ssh ($sshArgs + @($ServidorSsh, $remoto)) -MostrarValidacion
    }
    return
}

if ($BaseLocal -in @('mysql', 'information_schema', 'performance_schema', 'sys')) {
    throw 'Selecciona una base de trabajo para la restauración.'
}
if ($OmitirRespaldoPrevio -and (-not $Reemplazar -or $ConfirmarReemplazo -cne $BaseLocal)) {
    throw 'Para reemplazar sin respaldo, confirma exactamente el nombre de la base local.'
}

$mysql = Get-Command $MysqlExe -CommandType Application | Select-Object -First 1 -ExpandProperty Source
$archivoSql = Get-Item -LiteralPath $Archivo
if ($archivoSql -isnot [IO.FileInfo] -or $archivoSql.Extension -ne '.sql') {
    throw 'Selecciona un archivo .sql de mysqldump.'
}

$servidorLocal = "127.0.0.1:$PuertoLocal"
$accion = if ($OmitirRespaldoPrevio) { 'Borrar y restaurar la base existente sin respaldo previo' }
    elseif ($Reemplazar) { 'Respaldar, borrar y restaurar la base existente' }
    else { 'Crear y restaurar la base' }
$conexion = if ($ArchivoOpcionesLocal) {
    @("--defaults-file=$((Get-Item -LiteralPath $ArchivoOpcionesLocal).FullName)")
} else {
    @('--no-defaults', "--login-path=$PerfilLocal")
}
$conexion = @($conexion) + @('--host=127.0.0.1', '--protocol=TCP', "--port=$PuertoLocal")
$opcionesCliente = $conexion + @('--connect-timeout=10', '--skip-reconnect')
$baseSql = '`{0}`' -f $BaseLocal
$crearSql = "CREATE DATABASE $baseSql"

$entrada = $archivoSql.OpenRead()
try {
    Write-PanelStage validar
    Assert-DumpCompleto $entrada
    $cabecera = [byte[]]::new([int][Math]::Min(65536, $entrada.Length))
    $entrada.ReadExactly($cabecera)
    $entrada.Position = 0
    if ([Text.Encoding]::UTF8.GetString($cabecera) -match '(?m)^-- Current Database:|^CREATE DATABASE\b|^USE\s+`') {
        throw 'Elige un dump de una sola base generado sin la opción --databases.'
    }
    if ($PSBoundParameters.ContainsKey('ConfirmarReemplazo') -and (-not $Reemplazar -or $ConfirmarReemplazo -cne $BaseLocal)) {
        throw 'La confirmación debe coincidir exactamente con el nombre de la base que se reemplazará.'
    }
    if (-not $PSCmdlet.ShouldProcess("$servidorLocal / $BaseLocal", $accion)) { return }
    if ($Reemplazar -and -not $ConfirmarReemplazo -and
        -not $PSCmdlet.ShouldContinue("Se borrará $BaseLocal en $servidorLocal después de guardar su copia.", 'Reemplazar la base local')) { return }

    $mutex = [Threading.Mutex]::new($false, "rrhh-backup-mysql-$PuertoLocal-$($BaseLocal.ToLowerInvariant())")
    $adquirido = $false
    try {
        try { $adquirido = $mutex.WaitOne(0) }
        catch [Threading.AbandonedMutexException] { $adquirido = $true }
        if (-not $adquirido) { throw "Ya hay otra restauración para $BaseLocal en el puerto $PuertoLocal." }

        $previo = $null
        if ($Reemplazar) {
            $definicion = & $mysql @opcionesCliente --batch --skip-column-names --raw "--execute=SHOW CREATE DATABASE $baseSql"
            if ($LASTEXITCODE -ne 0 -or $definicion -isnot [string] -or $definicion -notmatch '\tCREATE DATABASE ') {
                throw "No se pudo consultar la definición de $BaseLocal. Revisa el error de MySQL que aparece arriba."
            }
            $crearSql = ($definicion -split "`t", 2)[1]
            if (-not $OmitirRespaldoPrevio) {
                Write-PanelStage respaldar
                $dumpLocal = Join-Path (Split-Path -Parent $mysql) 'mysqldump.exe'
                if (-not (Test-Path -LiteralPath $dumpLocal -PathType Leaf)) {
                    throw 'Se necesita mysqldump.exe junto a mysql.exe para respaldar la base local antes de reemplazarla.'
                }
                $previo = Save-Dump $archivoSql.DirectoryName "local_antes_de_reemplazar_$BaseLocal" $dumpLocal `
                    ($conexion + $opcionesDump + @('--routines', '--events', $BaseLocal))
                Write-Host "Respaldo de la base local anterior: $previo"
            }
        }

        $baseBorrada = $false
        try {
            if ($Reemplazar) {
                Write-PanelStage reemplazar
                & $mysql @opcionesCliente "--execute=DROP DATABASE $baseSql"
                if ($LASTEXITCODE -ne 0) { throw "No se pudo borrar $BaseLocal." }
                $baseBorrada = $true
            }
            else { Write-PanelStage crear }
            & $mysql @opcionesCliente "--execute=$crearSql"
            if ($LASTEXITCODE -ne 0) { throw "No se pudo crear $BaseLocal." }

            $inicio = [Diagnostics.ProcessStartInfo]::new($mysql)
            $inicio.UseShellExecute = $false
            $inicio.RedirectStandardInput = $true
            $inicio.StandardInputEncoding = [Text.UTF8Encoding]::new($false)
            foreach ($argumento in ($opcionesCliente + @('--binary-mode', '--local-infile=0', "--database=$BaseLocal"))) {
                $inicio.ArgumentList.Add($argumento)
            }
            $cliente = [Diagnostics.Process]::Start($inicio)
            try {
                try {
                    Write-PanelStage importar 0
                    if ($env:RRHH_BACKUP_PANEL -eq '1') {
                        $buffer = [byte[]]::new(262144)
                        $ultimo = 0
                        while (($leidos = $entrada.Read($buffer, 0, $buffer.Length)) -gt 0) {
                            $cliente.StandardInput.BaseStream.Write($buffer, 0, $leidos)
                            $porcentaje = [int][Math]::Floor(100.0 * $entrada.Position / $entrada.Length)
                            if ($porcentaje -ne $ultimo) {
                                Write-PanelStage importar $porcentaje
                                $ultimo = $porcentaje
                            }
                        }
                        Write-PanelStage finalizar
                    }
                    else { $entrada.CopyTo($cliente.StandardInput.BaseStream) }
                }
                finally {
                    try { $cliente.StandardInput.Dispose() } finally { $cliente.WaitForExit() }
                }
                if ($cliente.ExitCode -ne 0) { throw "mysql terminó con código $($cliente.ExitCode)." }
            }
            finally { $cliente.Dispose() }
        }
        catch {
            if ($previo) { Write-Warning "Para recuperar la base anterior, usa el respaldo $previo." }
            elseif ($baseBorrada) { Write-Warning 'La base anterior se borró sin generar un respaldo previo.' }
            throw
        }
        Write-Output "Restauración terminada en $servidorLocal / $BaseLocal."
    }
    finally {
        if ($adquirido) { $mutex.ReleaseMutex() }
        $mutex.Dispose()
    }
}
finally { $entrada.Dispose() }
