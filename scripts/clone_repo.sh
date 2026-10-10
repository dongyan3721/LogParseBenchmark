#!/usr/bin/env bash
# 克隆开源仓库并登记版本号 (克隆完成后剥离 .git 以节省空间)
# 用法: bash scripts/clone_repo.sh <repo_name> <github_url>
set -euo pipefail

REPO_NAME="$1"
REPO_URL="$2"
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REGISTRY="${ROOT_DIR}/repos/REGISTRY.tsv"
TARGET="${ROOT_DIR}/repos/${REPO_NAME}"

if [ -d "${TARGET}" ]; then
    echo "[skip] ${REPO_NAME} 已存在: ${TARGET}"
    exit 0
fi

echo "[clone] ${REPO_NAME} <- ${REPO_URL}"
git clone --depth 1 "${REPO_URL}" "${TARGET}"

# 采集版本信息
COMMIT="$(git -C "${TARGET}" rev-parse HEAD 2>/dev/null || echo unknown)"
SHORT_SHA="$(git -C "${TARGET}" rev-parse --short HEAD 2>/dev/null || echo unknown)"
BRANCH="$(git -C "${TARGET}" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)"
TAG="$(git -C "${TARGET}" describe --tags --exact-match 2>/dev/null || echo '')"
COMMIT_DATE="$(git -C "${TARGET}" log -1 --format=%cI 2>/dev/null || echo unknown)"
CLONED_AT="$(date +%Y-%m-%dT%H:%M:%S)"

# 剥离 .git 释放空间 (版本信息已落盘到 REGISTRY.tsv)
rm -rf "${TARGET}/.git"

# 写登记表 (首次创建时带表头)
if [ ! -f "${REGISTRY}" ]; then
    printf 'repo\turl\tcommit\tshort_sha\tbranch\ttag\tcommit_date\tcloned_at\n' > "${REGISTRY}"
fi
if ! grep -qP "^${REPO_NAME}\t" "${REGISTRY}"; then
    printf '%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\n' \
        "${REPO_NAME}" "${REPO_URL}" "${COMMIT}" "${SHORT_SHA}" \
        "${BRANCH}" "${TAG}" "${COMMIT_DATE}" "${CLONED_AT}" >> "${REGISTRY}"
    echo "[ok] ${REPO_NAME} 版本已登记: ${SHORT_SHA}${TAG:+ (tag: ${TAG})}"
else
    echo "[warn] ${REPO_NAME} 已存在于登记表，跳过版本登记"
fi