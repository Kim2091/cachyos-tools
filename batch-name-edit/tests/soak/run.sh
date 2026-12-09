#!/usr/bin/env bash
# Soak (PLAN M5): recovery properties + stateful machine with fresh random seeds until the time is up.
# Usage: tests/soak/run.sh [minutes]   (log: tests/soak/soak-<date>.log)
set -u
cd "$(dirname "$0")/../.."
mins=${1:-30}
log="tests/soak/soak-$(date +%Y%m%d-%H%M).log"
end=$(( $(date +%s) + mins * 60 ))
round=0; fails=0
echo "soak start $(date -Is) for ${mins} min, python $(python3 -V 2>&1)" | tee "$log"
while [ "$(date +%s)" -lt "$end" ]; do
  round=$((round + 1))
  seed=$RANDOM$RANDOM
  out=$(BNE_EXAMPLES=3000 PYTHONPATH=src:tests:tests/property PYTHONDONTWRITEBYTECODE=1 \
        python3 -m pytest -q -p no:cacheprovider tests/property/test_recovery_props.py tests/faults/test_kill.py \
        --hypothesis-seed="$seed" 2>&1 | tail -3)
  status=$(echo "$out" | tail -1)
  case "$status" in *failed*|*error*) fails=$((fails + 1)); echo "round $round seed $seed FAILED"; echo "$out" ;; esac >> "$log"
  echo "round $round seed $seed: $status" >> "$log"
done
echo "soak end $(date -Is): $round rounds, $fails failed" | tee -a "$log"
[ "$fails" -eq 0 ]
