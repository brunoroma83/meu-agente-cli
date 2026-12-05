#!/usr/bin/env bash
# =====================================================================
# Script de Restauração Completa do Banco de Dados (meu_agente_db)
# Compatível com o PostgreSQL Central Compartilhado (postgres / postgres_dev)
# =====================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_DIR="${PROJECT_DIR}/backups"

DB_NAME="${DB_NAME:-meu_agente_db}"
DB_USER="${DB_USER:-postgres}"

DUMP_CUSTOM="${BACKUP_DIR}/${DB_NAME}_prod.dump"
DUMP_SQL="${BACKUP_DIR}/${DB_NAME}_prod.sql"

echo "=========================================================="
echo "🔄 Iniciando Restauração do Banco de Dados PostgreSQL (${DB_NAME})..."
echo "=========================================================="

# 1. Seleciona o arquivo de backup
RESTORE_FILE=""
RESTORE_TYPE=""

if [ -f "${DUMP_CUSTOM}" ]; then
    RESTORE_FILE="${DUMP_CUSTOM}"
    RESTORE_TYPE="custom"
elif [ -f "${DUMP_SQL}" ]; then
    RESTORE_FILE="${DUMP_SQL}"
    RESTORE_TYPE="sql"
else
    ANY_DUMP=$(find "${BACKUP_DIR}" -maxdepth 1 -name "*.dump" | sort -r | head -n 1 || true)
    if [ -n "${ANY_DUMP}" ]; then
        RESTORE_FILE="${ANY_DUMP}"
        RESTORE_TYPE="custom"
    else
        echo "❌ [ERRO] Nenhum arquivo de backup encontrado em ${BACKUP_DIR}."
        exit 1
    fi
fi

echo "📁 Arquivo de backup selecionado: ${RESTORE_FILE} (${RESTORE_TYPE})"

# 2. Detecta o container PostgreSQL ativo
DB_CONTAINER="${DB_CONTAINER:-}"
if [ -z "${DB_CONTAINER}" ]; then
    for candidate in postgres postgres_dev meu-agente-db; do
        if docker ps --format '{{.Names}}' | grep -qx "${candidate}"; then
            DB_CONTAINER="${candidate}"
            break
        fi
    done
fi

if [ -z "${DB_CONTAINER}" ]; then
    echo "❌ [ERRO] Nenhum container PostgreSQL ativo encontrado (esperado: 'postgres' ou 'postgres_dev')."
    exit 1
fi

echo "🔍 Container PostgreSQL detectado: ${DB_CONTAINER}"
docker exec "${DB_CONTAINER}" pg_isready -U "${DB_USER}" -d "${DB_NAME}" >/dev/null

# 3. Executa a restauração
echo "🚀 Restaurando dados em '${DB_NAME}'..."
if [ "${RESTORE_TYPE}" = "custom" ]; then
    docker exec -i "${DB_CONTAINER}" pg_restore -U "${DB_USER}" -d "${DB_NAME}" --clean --if-exists --no-owner --no-acl < "${RESTORE_FILE}" || true
else
    docker exec -i "${DB_CONTAINER}" psql -U "${DB_USER}" -d "${DB_NAME}" < "${RESTORE_FILE}"
fi

echo ""
echo "🔍 Validando integridade dos dados restaurados..."
docker exec "${DB_CONTAINER}" psql -U "${DB_USER}" -d "${DB_NAME}" -c "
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

echo ""
echo "🎉 Restauração concluída! Inicie a stack com: docker compose up -d"
echo "=========================================================="
