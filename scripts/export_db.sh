#!/usr/bin/env bash
# =====================================================================
# Script de Exportação Completa do Banco de Dados (meu_agente_db)
# Compatível com o PostgreSQL Central Compartilhado (postgres / postgres_dev)
# =====================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
BACKUP_DIR="${PROJECT_DIR}/backups"

DB_NAME="${DB_NAME:-meu_agente_db}"
DB_USER="${DB_USER:-postgres}"

mkdir -p "${BACKUP_DIR}"

TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
DUMP_CUSTOM="${BACKUP_DIR}/${DB_NAME}_prod.dump"
DUMP_SQL="${BACKUP_DIR}/${DB_NAME}_prod.sql"
ARCHIVE_DUMP="${BACKUP_DIR}/backup_${TIMESTAMP}.dump"

echo "=========================================================="
echo "📦 Iniciando Exportação do Banco de Dados PostgreSQL (${DB_NAME})..."
echo "=========================================================="

# Detecta o container PostgreSQL ativo (DB_CONTAINER > postgres > postgres_dev)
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
    echo "Defina DB_CONTAINER=<nome_do_container> e tente novamente."
    exit 1
fi

echo "🔍 Container PostgreSQL detectado: ${DB_CONTAINER}"
if ! docker exec "${DB_CONTAINER}" pg_isready -U "${DB_USER}" -d "${DB_NAME}" >/dev/null 2>&1; then
    echo "❌ [ERRO] O container '${DB_CONTAINER}' não está aceitando conexões para '${DB_NAME}'."
    exit 1
fi

# 1. Dump binário comprimido (-F c)
echo "💾 Gerando dump comprimido em: ${DUMP_CUSTOM}..."
docker exec "${DB_CONTAINER}" pg_dump -U "${DB_USER}" -d "${DB_NAME}" -F c --clean --if-exists > "${DUMP_CUSTOM}"
cp "${DUMP_CUSTOM}" "${ARCHIVE_DUMP}"

# 2. Dump SQL texto legível
echo "💾 Gerando script SQL em: ${DUMP_SQL}..."
docker exec "${DB_CONTAINER}" pg_dump -U "${DB_USER}" -d "${DB_NAME}" --clean --if-exists > "${DUMP_SQL}"

echo ""
echo "✅ Exportação concluída com sucesso!"
ls -lh "${DUMP_CUSTOM}" "${DUMP_SQL}"
echo "=========================================================="
