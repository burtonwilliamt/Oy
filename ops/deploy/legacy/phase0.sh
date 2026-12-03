#!/usr/bin/env bash
# phase0.sh STEP HOST: step 0 of the go-live, back to standalone: a legacy Yo hub that is central on Corrosion
# (yo #15) gets its waiting envelopes back into its own SQLite (`yo-hub corrosion-back` in the unit's own
# environment), its Corrosion drop-in moved aside, and runs alone. Run from the operator's machine; HOST root@server.
# EDGES="ubuntu@a ubuntu@b" (sudo -n there): the edges, whose tunnel connector and edge hubs go out first.
#
#   edges-off  HOST   each edge: the tunnel connector out of Cloudflare's rotation first, then its edge hub
#   converge   HOST   until the server's and every edge's Corrosion hold the same envelopes (count, newest id)
#   back       HOST   hub (socket too) stopped; corrosion-back; the corrosion.conf drop-in aside; hub started alone
#   check      HOST   standalone? answers? envelopes in SQLite = Corrosion's?
#   undo       HOST   rollback of step 0: drop-in back, Corrosion on, hub central again, edges on
#
# INSTANCE=live (default): yo-hub, Corrosion yo-corrosion-live, 127.0.0.1:8080, /var/lib/yo, edge hub yo-hub-edge-live
#          dev:            yo-hub-full-dev (full mode), dev's Corrosion yo-corrosion, edge hub yo-hub-edge: edges-off,
#                          converge, undo only
#          dev-plain:      yo-hub-dev, Corrosion yo-corrosion (dev's cluster), 8090, /var/lib/yo-dev, edge hub yo-hub-edge
# Both share the edges' connector (cloudflared-yo): edges-off takes it out for both. For dev, Corrosion keeps running
# (the dev cluster; nothing reads it once the dev hub is standalone and the dev edge hubs are off).
set -euo pipefail
step=${1:?usage: phase0.sh edges-off|converge|back|check|undo HOST} host=${2:?HOST}
EDGES=${EDGES:-}
case ${INSTANCE:-live} in
live) HUB=yo-hub BIN=/opt/yo/yo-hub CORRO=yo-corrosion-live CDB=/var/lib/yo-corrosion-live/corrosion.db PORT=8080 STATE=/var/lib/yo EDGE=yo-hub-edge-live STOP_CORRO=1 ;;
dev) HUB=yo-hub-full-dev BIN=/opt/yo/yo-hub-full-dev CORRO=yo-corrosion CDB=/var/lib/yo-corrosion/corrosion.db PORT=8090 STATE=/var/lib/yo-full-dev EDGE=yo-hub-edge STOP_CORRO=0 FULL=1 ;;
dev-plain) HUB=yo-hub-dev BIN=/opt/yo/yo-hub-dev CORRO=yo-corrosion CDB=/var/lib/yo-corrosion/corrosion.db PORT=8090 STATE=/var/lib/yo-dev EDGE=yo-hub-edge STOP_CORRO=0 ;;
*) echo "INSTANCE: live, dev or dev-plain" >&2; exit 2 ;;
esac
# dev = the full-mode dev hub (yo-hub-full-dev): no corrosion-back; its envelopes stay in dev's Corrosion and
# inplace.sh import merges them. Step 0 for it is edges-off and converge only.
if [ "${FULL:-0}" = 1 ] && { [ "$step" = back ] || [ "$step" = check ]; }; then
    echo "phase0.sh $step: not for the full-mode dev hub (inplace.sh import merges dev's Corrosion); edges-off and converge are its step 0" >&2
    exit 2
fi
vars="HUB=$HUB BIN=$BIN CORRO=$CORRO CDB=$CDB PORT=$PORT STATE=$STATE STOP_CORRO=$STOP_CORRO"
ssh_() { ssh -o BatchMode=yes "$@"; }
corro_sum() { ssh_ "$1" "sudo -n python3 -I -c \"import sqlite3; c=sqlite3.connect('file:$CDB?mode=ro',uri=True); print(*c.execute('select count(*), max(id) from message').fetchone())\""; }
case $step in
edges-off)
    for e in $EDGES; do
        ssh_ "$e" "sudo -n systemctl disable -q --now cloudflared-yo; sudo -n systemctl disable -q --now $EDGE; systemctl is-active cloudflared-yo $EDGE | tr '\n' ' '; echo"
    done ;;
converge)
    for i in $(seq 60); do
        sums=$( { corro_sum "$host"; for e in $EDGES; do corro_sum "$e"; done; } | sort -u)
        [ "$(echo "$sums" | wc -l)" = 1 ] && { echo "corrosion converged: $sums (count, newest id)"; exit 0; }
        sleep 1
    done
    echo "corrosion NOT converged after 60 s: $sums" >&2; exit 1 ;;
back)
    ssh_ "$host" "$vars bash -s" <<'EOF'
set -euo pipefail
d=/etc/systemd/system/$HUB.service.d
[ -f $d/corrosion.conf ] || { echo "$HUB: no corrosion.conf drop-in: standalone already"; exit 0; }
systemctl stop $HUB.socket $HUB.service
# corrosion-back once, in the unit's own environment (env file, credentials, corrosion.conf), from a runtime drop-in
# that swaps its start command: no listener, no restart.
install -d /run/systemd/system/$HUB.service.d
cat > /run/systemd/system/$HUB.service.d/zz-corrosion-back.conf <<UNIT
[Service]
Type=oneshot
Restart=no
ExecStartPre=
ExecStart=
ExecStart=$BIN corrosion-back
UNIT
systemctl daemon-reload
systemctl start $HUB.service
systemctl show -p ExecMainStatus --value $HUB.service | grep -qx 0 || { echo "corrosion-back failed"; journalctl -u $HUB -n 10 --no-pager; exit 1; }
systemctl stop $HUB.socket $HUB.service
rm /run/systemd/system/$HUB.service.d/zz-corrosion-back.conf
# Standalone: the Corrosion drop-in aside (kept for undo).
mv $d/corrosion.conf $d/corrosion.conf.phase0-off
systemctl daemon-reload
[ "$STOP_CORRO" != 1 ] || systemctl disable -q --now $CORRO
systemctl start $HUB.socket $HUB.service
for i in $(seq 40); do curl -fsS -o /dev/null http://127.0.0.1:$PORT/ && echo "$HUB: standalone, answers" && exit 0; sleep 0.5; done
echo "$HUB does not answer standalone"; journalctl -u $HUB -n 20 --no-pager; exit 1
EOF
    if [ "$STOP_CORRO" = 1 ]; then for e in $EDGES; do ssh_ "$e" "sudo -n systemctl disable -q --now $CORRO" & done; wait; fi ;;
check)
    ssh_ "$host" "$vars bash -s" <<'EOF'
systemctl show -p Environment --value $HUB.service | tr " " "\n" | grep -q YO_CORROSION && echo "STILL ON CORROSION" || echo "no Corrosion in $HUB's environment"
systemctl is-active $HUB.socket $HUB.service $CORRO | tr "\n" " "; echo
STATE=$STATE CDB=$CDB python3 -I - <<'PY'
import os, sqlite3
m = sqlite3.connect(f"file:{os.environ['STATE']}/yo-hub.sqlite?mode=ro", uri=True).execute("select count(*), max(id) from message").fetchone()
try:
    c = sqlite3.connect(f"file:{os.environ['CDB']}?mode=ro", uri=True).execute("select count(*), max(id) from message").fetchone()
except Exception as e:
    c = str(e)
print("SQLite message (count, newest id):", m, "  Corrosion:", c)
PY
curl -fsS -o /dev/null -w "local /.well-known/yo-hub %{http_code}\n" http://127.0.0.1:$PORT/.well-known/yo-hub
EOF
    ;;
undo)
    ssh_ "$host" "$vars bash -s" <<'EOF'
set -euo pipefail
d=/etc/systemd/system/$HUB.service.d
systemctl stop $HUB.socket $HUB.service
[ ! -f $d/corrosion.conf.phase0-off ] || mv $d/corrosion.conf.phase0-off $d/corrosion.conf
systemctl daemon-reload
systemctl enable -q --now $CORRO
sleep 2
systemctl start $HUB.socket $HUB.service
for i in $(seq 40); do curl -fsS -o /dev/null http://127.0.0.1:$PORT/ && echo "$HUB: central on Corrosion again" && exit 0; sleep 0.5; done; exit 1
EOF
    for e in $EDGES; do ssh_ "$e" "sudo -n systemctl enable -q --now $CORRO && sleep 2 && sudo -n systemctl enable -q --now $EDGE && sudo -n systemctl enable -q --now cloudflared-yo" & done; wait ;;
*) echo "usage: phase0.sh edges-off|converge|back|check|undo HOST" >&2; exit 2 ;;
esac
