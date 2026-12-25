#!/bin/bash
# Usage, from the repo root: bash bench/hpc/run_remote.sh holdout 5
# Opens a tunnel to the vLLM job, then runs (or resumes) generation. The key is never written locally.
set -u
SPLIT=$1; WORKERS=${2:-3}; HOST=${BENCH_SSH_HOST:-rachel}; DIR=${BENCH_REMOTE_DIR:-cpp-bench}
q(){ ssh -o BatchMode=yes -o ConnectTimeout=20 "$HOST" "$1" 2>/dev/null; }
read -r NODE PORT <<<"$(q "cat $DIR/server_host $DIR/server_port | tr '\n' ' '")"
[ -n "${PORT:-}" ] || { echo "No running server on $HOST"; exit 1; }
# Reopen the tunnel whenever it drops; the client retries calls for a few minutes meanwhile.
tunnel() {
  trap 'kill $SSH 2>/dev/null; exit' TERM
  while true; do
    ssh -N -o BatchMode=yes -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 -o ServerAliveCountMax=4 \
      -o ConnectTimeout=20 -L "127.0.0.1:18765:$NODE:$PORT" "$HOST" 2>/dev/null &
    SSH=$!; wait $SSH; sleep 3
  done
}
tunnel & TUNNEL=$!
trap 'kill $TUNNEL 2>/dev/null' EXIT
for _ in $(seq 1 20); do curl -sf -m 3 http://127.0.0.1:18765/health >/dev/null && break; sleep 1; done
curl -sf -m 3 http://127.0.0.1:18765/health >/dev/null || { echo "Tunnel or server not healthy"; exit 1; }
export BENCH_API_KEY="$(q "cat $DIR/api_key")" BENCH_BASE_URL=http://127.0.0.1:18765/v1
"${BENCH_PYTHON:-../agentic-cpp-solver/venv/Scripts/python}" -X utf8 -m bench.generate --split "$SPLIT" --workers "$WORKERS" "${@:3}"
