#!/usr/bin/env bash
set -euo pipefail

exec python3 -m giu_chuc collect \
  "${MXH_COLLECTION_PLAN:?Set MXH_COLLECTION_PLAN to a collection plan}" \
  "${MXH_COLLECTION_OUTPUT:?Set MXH_COLLECTION_OUTPUT to a new archive path}" \
  --batch-size "${MXH_COLLECTION_BATCH_SIZE:-1}"
