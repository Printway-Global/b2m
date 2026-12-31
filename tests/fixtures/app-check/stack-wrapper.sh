#!/bin/sh
set -eu

mode=$1
shift
case "$mode" in
  run) phase=$1; work=$2; test "$#" -eq 2 ;;
  kill) phase=kill; work=$1; test "$#" -eq 1 ;;
  *) exit 64 ;;
esac
cd "$work"
printf '%s\n' "$@" > "fixture-$phase.argv"
env > "fixture-$phase.env"
printf '%s\n' "$phase" >> fixture-stack-events

if [ "$mode" = run ]; then
  printf '%s\n' "$$" > "fixture-$phase.pid"
  command=$(cat)
  exec /bin/sh -c "$command" </dev/null
fi

for pidfile in fixture-build.pid fixture-start.pid; do
  [ -f "$pidfile" ] || continue
  kill -TERM "$(cat "$pidfile")" 2>/dev/null || :
done
case "${ACME_KILL_MODE:-}" in
  fail) exit 17 ;;
  hang) exec sleep 30 ;;
esac
