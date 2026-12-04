#!/bin/bash
# Runs the OAI SA UE (nr-uesoftmodem) over ZMQ against the demo gNB (TDD n41, 20 MHz, 15 kHz SCS, 106 PRB).
# The container uses the host network namespace, so the UE's tunnel oaitun_ue1 (10.45.1.2) appears on the host;
# OAI adds a source-based route for it. Traffic is started separately with `docker exec` (scripts/ran.sh).
#
# Cell/RF settings must match configs/gnb_zmq_tdd_n41_20mhz.yml:
#   -r 106 --numerology 0   20 MHz at 15 kHz SCS
#   --band 41 -C            DL centre = dl_arfcn 520002 = 2600.01 MHz (the TDD pattern is read from SIB1)
#   --ssb                   SSB start subcarrier from point A, in 15 kHz subcarriers:
#                           (offsetToPointA_RB * 12 + k_SSB) from the gNB log "SSB derived parameters": 6*12+0 = 72
#   -E                      three-quarter sampling = 23.04 MS/s, as the gNB's ru_sdr srate
#   --uecap_file            absolute path; with the relative default the UE asserts max_mimo_layers > 0 after attach
set -e
OAI_BUILD=${OAI_DIR}/cmake_targets/ran_build/build
cd /logs   # nr-uesoftmodem writes its stats files (nrL1_UE_stats-*.log) into the working directory
exec env LD_LIBRARY_PATH="$OAI_BUILD" "$OAI_BUILD/nr-uesoftmodem" -O /configs/oai_ue.conf \
  --uecap_file "$OAI_DIR/targets/PROJECTS/GENERIC-NR-5GC/CONF/uecap_ports1.xml" \
  -r 106 --numerology 0 --band 41 -C "${UE_DL_HZ:-2600010000}" --ssb "${UE_SSB:-72}" -E \
  --log_config.global_log_options level,nocolor,time \
  "$@"
