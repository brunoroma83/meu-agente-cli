# =====================================================================
# Script PowerShell de Exportação Completa do Banco de Dados (meu_agente_db)
# Compatível com o PostgreSQL Central Compartilhado (postgres / postgres_dev)
# =====================================================================
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
$BackupDir = Join-Path $ProjectDir "backups"

$DbName = if ($env:DB_NAME) { $env:DB_NAME } else { "meu_agente_db" }
$DbUser = if ($env:DB_USER) { $env:DB_USER } else { "postgres" }

if (-not (Test-Path $BackupDir)) {
    New-Item -ItemType Directory -Path $BackupDir | Out-Null
}

$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$DumpCustom = Join-Path $BackupDir "${DbName}_prod.dump"
$DumpSql = Join-Path $BackupDir "${DbName}_prod.sql"
$ArchiveDump = Join-Path $BackupDir "backup_$Timestamp.dump"

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "📦 Iniciando Exportação do Banco de Dados PostgreSQL ($DbName)..." -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

# Detecta o container PostgreSQL ativo
$DbContainer = $env:DB_CONTAINER
if (-not $DbContainer) {
    $Running = docker ps --format "{{.Names}}"
    foreach ($candidate in @("postgres", "postgres_dev", "meu-agente-db")) {
        if ($Running -contains $candidate) {
            $DbContainer = $candidate
            break
        }
    }
}

if (-not $DbContainer) {
    Write-Host "❌ [ERRO] Nenhum container PostgreSQL ativo encontrado (esperado: 'postgres' ou 'postgres_dev')." -ForegroundColor Red
    Write-Host "Defina `$env:DB_CONTAINER = '<nome>' e tente novamente." -ForegroundColor Yellow
    exit 1
}

Write-Host "🔍 Container PostgreSQL detectado: $DbContainer" -ForegroundColor Yellow
docker exec $DbContainer pg_isready -U $DbUser -d $DbName | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "❌ [ERRO] Container '$DbContainer' não está aceitando conexões." -ForegroundColor Red
    exit 1
}

Write-Host "💾 Gerando dump comprimido em: $DumpCustom..." -ForegroundColor Green
cmd.exe /c "docker exec $DbContainer pg_dump -U $DbUser -d $DbName -F c --clean --if-exists > `"$DumpCustom`""
Copy-Item $DumpCustom $ArchiveDump

Write-Host "💾 Gerando script SQL em: $DumpSql..." -ForegroundColor Green
cmd.exe /c "docker exec $DbContainer pg_dump -U $DbUser -d $DbName --clean --if-exists > `"$DumpSql`""

Write-Host ""
Write-Host "✅ Exportação concluída com sucesso!" -ForegroundColor Green
Get-Item $DumpCustom, $DumpSql | Select-Object Name, Length, LastWriteTime | Format-Table -AutoSize
Write-Host "==========================================================" -ForegroundColor Cyan
