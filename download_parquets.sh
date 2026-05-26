#!/usr/bin/env bash
# Downloads the IPEA padronizacao_cnefe parquet files used as source data for ceps.db.
#
# Source: https://github.com/ipeaGIT/padronizacao_cnefe/releases
# Origin: IBGE CNEFE 2022 (processed by IPEA)

set -euo pipefail

VERSION="${VERSION:-v0.4.1}"
BASE_URL="https://github.com/ipeaGIT/padronizacao_cnefe/releases/download/${VERSION}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

FILES=(
  "municipio_cep.parquet"
  "municipio_logradouro_cep.parquet"
)

echo "downloading IPEA padronizacao_cnefe ${VERSION} parquets to ${HERE}/"
echo

for f in "${FILES[@]}"; do
  target="${HERE}/${f}"
  if [[ -f "${target}" ]]; then
    echo "  ${f}: already present, skipping (delete to force re-download)"
    continue
  fi
  echo "  ${f}: downloading..."
  curl -fL --progress-bar -o "${target}" "${BASE_URL}/${f}"
done

echo
echo "done. files:"
ls -lh "${HERE}"/*.parquet
