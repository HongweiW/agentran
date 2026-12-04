#!/usr/bin/env bash
# Start/stop the RAN side of the AgentRAN x oCUDU demo.
#   ran.sh start      core (docker) + gNB + UL interferer broker + OAI UE (docker) + UL iperf3 traffic
#   ran.sh stop       stop everything started by `start`
#   ran.sh status     show what is running
#   ran.sh traffic    (re)start the UL iperf3 flow only
# No sudo needed: the UE runs in a privileged container, the gNB as the current user.
# The ZMQ chain gNB <-> interferer <-> UE runs in lockstep: restart all three together (stop + start), never the UE alone.
set -euo pipefail

DEMO_DIR=$(cd "$(dirname "$0")/.." && pwd)
[[ -f $DEMO_DIR/local.env ]] && source "$DEMO_DIR/local.env"   # optional site settings (git-ignored), see local.env.example
# All locations can be overridden from the environment (see README "Requirements").
OCUDU_DIR=${OCUDU_DIR:-$HOME/agentran_demo/ocudu}          # patched oCUDU clone, built in build/
OAI_DIR=${OAI_DIR:-$HOME/openairinterface5g}               # OAI tree with nr-uesoftmodem built, bind-mounted read-only into the UE container
LOGS=${DEMO_LOGS:-$HOME/agentran_demo/logs}
STATE=${DEMO_STATE:-$HOME/agentran_demo/state}
PY=${PY:-$HOME/.venvs/agentran-demo/bin/python}
mkdir -p "$LOGS" "$STATE"
export OCUDU_DIR OAI_DIR DEMO_LOGS=$LOGS DEMO_STATE=$STATE   # read by docker/docker-compose.yml
# iperf3 UL target rate, in wall-clock time. The ZMQ chain runs at ~0.45x real time under load, so 5M shows up as
# ~11 Mbps in the gNB metrics: ~60% of the TDD cell's ~21 Mbps UL capacity when clean, PRB-limited when jammed.
UL_RATE=${UL_RATE:-5M}
RUN=$LOGS/run; mkdir -p "$RUN"
COMPOSE=(docker compose -f "$DEMO_DIR/docker/docker-compose.yml")

start_bg() {  # name, command...
  local name=$1; shift
  if [[ -f $RUN/$name.pid ]] && kill -0 "$(cat "$RUN/$name.pid")" 2>/dev/null; then
    echo "  $name already running (pid $(cat "$RUN/$name.pid"))"; return
  fi
  nohup "$@" > "$LOGS/$name.out" 2>&1 &
  echo $! > "$RUN/$name.pid"
  echo "  $name started (pid $!, log $LOGS/$name.out)"
}

running() { [[ -f $RUN/$1.pid ]] && kill -0 "$(cat "$RUN/$1.pid")" 2>/dev/null; }

stop_bg() {
  local name=$1 sig=${2:-TERM}
  if [[ -f $RUN/$name.pid ]]; then
    local pid; pid=$(cat "$RUN/$name.pid")
    if kill -0 "$pid" 2>/dev/null; then
      kill -"$sig" "$pid" 2>/dev/null || true
      for _ in $(seq 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
      kill -9 "$pid" 2>/dev/null || true
      echo "  $name stopped"
    fi
    rm -f "$RUN/$name.pid"
  fi
}

traffic() {
  # The OAI UE runs in the host network namespace: its tunnel oaitun_ue1 (10.45.1.2) is a host interface, and OAI
  # routes traffic sourced from 10.45.1.2 through it (ip rule -> table 9999). iperf3 must bind to that address.
  docker exec agentran_ue pkill iperf3 2>/dev/null || true
  for _ in $(seq 120); do
    ip -4 addr show oaitun_ue1 2>/dev/null | grep -q "inet 10.45.1.2" && break
    sleep 1
  done
  ip -4 addr show oaitun_ue1 2>/dev/null | grep -q inet || { echo "  UE not attached (no 10.45.1.2 on oaitun_ue1), see docker logs agentran_ue"; return 1; }
  # the sink serves one client at a time and keeps a dead UE's session for minutes: restart it ("server is busy")
  docker restart agentran_traffic_sink >/dev/null && sleep 2
  docker exec -d agentran_ue sh -c "iperf3 -c 10.45.0.1 -B 10.45.1.2 -p 5201 -t 86400 -b $UL_RATE -l 1200 > /logs/iperf_ul.out 2>&1"
  echo "  UL iperf3 started at $UL_RATE (log $LOGS/iperf_ul.out)"
}

case ${1:-} in
  start)
    echo "[1/5] 5G core"
    "${COMPOSE[@]}" up -d 5gc traffic-sink
    # gNB, interferer and UE form one ZMQ lockstep chain: if the UE is up and attached, keep all three as they are;
    # otherwise restart the whole chain (a UE alone cannot rejoin a running gNB).
    if [[ $(docker inspect -f '{{.State.Running}}' agentran_ue 2>/dev/null) == true ]] && ip -4 addr show oaitun_ue1 2>/dev/null | grep -q inet \
       && running gnb && running interferer; then
      echo "  RAN chain already up (gNB, interferer, UE attached)"
    else
      docker rm -f agentran_ue >/dev/null 2>&1 || true
      stop_bg interferer; stop_bg gnb INT
      echo "[2/5] gNB (oCUDU, $OCUDU_DIR)"
      start_bg gnb stdbuf -oL -eL "$OCUDU_DIR/build/apps/gnb/gnb" -c "$DEMO_DIR/configs/gnb_zmq_tdd_n41_20mhz.yml" log --filename "$LOGS/gnb.log"
      sleep 4
      echo "[3/5] UL interferer broker"
      start_bg interferer "$PY" "$DEMO_DIR/interference/zmq_interferer.py"
      sleep 1
      echo "[4/5] OAI UE (attach takes ~10-20 s)"
      "${COMPOSE[@]}" --profile ue up -d ue
    fi
    echo "[5/5] UL traffic"
    traffic
    ;;
  traffic) traffic ;;
  stop)
    docker exec agentran_ue pkill iperf3 2>/dev/null || true
    "${COMPOSE[@]}" --profile ue stop ue 2>/dev/null || true
    "${COMPOSE[@]}" --profile ue rm -f ue 2>/dev/null || true
    stop_bg interferer
    stop_bg gnb INT
    if [[ ${2:-} == all ]]; then "${COMPOSE[@]}" down; fi
    ;;
  status)
    for n in gnb interferer; do
      if [[ -f $RUN/$n.pid ]] && kill -0 "$(cat "$RUN/$n.pid")" 2>/dev/null; then echo "$n: running"; else echo "$n: stopped"; fi
    done
    docker ps --format '{{.Names}}: {{.Status}}' | grep agentran_ || true
    ;;
  *) echo "usage: $0 start|stop [all]|status|traffic"; exit 1 ;;
esac
