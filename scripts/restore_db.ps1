# =====================================================================
# Script PowerShell de Restauração do Banco de Dados (meu_agente_db)
# Compatível com o PostgreSQL Central Compartilhado (postgres / postgres_dev)
# =====================================================================
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $ScriptDir
$BackupDir = Join-Path $ProjectDir "backups"

$DbName = if ($env:DB_NAME) { $env:DB_NAME } else { "meu_agente_db" }
$DbUser = if ($env:DB_USER) { $env:DB_USER } else { "postgres" }

$DumpCustom = Join-Path $BackupDir "${DbName}_prod.dump"
$DumpSql = Join-Path $BackupDir "${DbName}_prod.sql"

Write-Host "==========================================================" -ForegroundColor Cyan
Write-Host "🔄 Iniciando Restauração do Banco de Dados PostgreSQL ($DbName)..." -ForegroundColor Cyan
Write-Host "==========================================================" -ForegroundColor Cyan

$RestoreFile = ""
$RestoreType = ""

if (Test-Path $DumpCustom) {
    $RestoreFile = $DumpCustom
    $RestoreType = "custom"
} elseif (Test-Path $DumpSql) {
    $RestoreFile = $DumpSql
    $RestoreType = "sql"
} else {
    Write-Host "❌ [ERRO] Nenhum arquivo de backup encontrado em $BackupDir." -ForegroundColor Red
    exit 1
}

Write-Host "📁 Arquivo de backup selecionado: $RestoreFile ($RestoreType)" -ForegroundColor Yellow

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
    exit 1
}

Write-Host "🔍 Container PostgreSQL detectado: $DbContainer" -ForegroundColor Yellow
docker exec $DbContainer pg_isready -U $DbUser -d $DbName | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Host "❌ [ERRO] PostgreSQL em '$DbContainer' não está aceitando conexões." -ForegroundColor Red
    exit 1
}

Write-Host "🚀 Restaurando dados em '$DbName'..." -ForegroundColor Green
if ($RestoreType -eq "custom") {
    cmd.exe /c "docker exec -i $DbContainer pg_restore -U $DbUser -d $DbName --clean --if-exists --no-owner --no-acl < `"$RestoreFile`""
} else {
    cmd.exe /c "docker exec -i $DbContainer psql -U $DbUser -d $DbName < `"$RestoreFile`""
}

Write-Host ""
Write-Host "🔍 Validando integridade dos dados restaurados..." -ForegroundColor Cyan
$valQuery = "
SELECT 'Tabelas Restauradas' as metrica, count(*)::text as total FROM information_schema.tables WHERE table_schema = 'public'
UNION ALL
SELECT 'Agentes Especializados', count(*)::text FROM agents
UNION ALL
SELECT 'Servidores MCP', count(*)::text FROM mcp_servers
UNION ALL
SELECT 'Notas Ativas', count(*)::text FROM user_notes WHERE active = TRUE
UNION ALL
SELECT 'Cron Jobs Ativos', count(*)::text FROM cron_jobs WHERE active = TRUE
UNION ALL
SELECT 'Configurações de Sistema', count(*)::text FROM settings;
"

docker exec $DbContainer psql -U $DbUser -d $DbName -c $valQuery

Write-Host ""
Write-Host "🎉 Restauração concluída! Inicie a stack com: docker compose up -d" -ForegroundColor Green
Write-Host "==========================================================" -ForegroundColor Green
