#!/usr/bin/env bash
# inplace.sh STEP HOST [ARGS]: Oy takes over a legacy Yo hub on its own server (Plan A of the go-live runbook) as the
# first node of a new mesh. The legacy hub's files are never changed: its database is read through a copy, its blob
# directory read only, its units stopped and disabled (not removed: `back` needs them), its environment file and
# drop-ins stay. Oy gets files of its own: the binary, an etc directory (hub.toml, murmur.toml, oy.env, copies of the
# keys), a socket and a service unit, and a state directory apart from the legacy one. Run from the operator's
# machine; HOST is root@server. Nothing secret is printed, and no key leaves the server.
#
#   prep    HOST ID ZONE MESH_LISTEN OY_BINARY   files and units in place, nothing started (the legacy hub serves)
#   check   HOST                                 every setting of the legacy unit carried over (or a known leftover),
#                                                every key and credential equal by hash; exit 1 otherwise
#   backup  HOST LABEL                           a consistent copy of the legacy database on the server (SQLite backup
#                                                API, 0600), while it serves; keeps the last 3
#   stop    HOST                                 the write freeze begins: the legacy hub (its socket too) stops and is
#                                                disabled
#   import  HOST                                 snapshot (backup API) + checks + oy migrate into the state directory
#   start   HOST                                 Oy's socket and service; waits until it leads and answers
#   back    HOST                                 rollback: Oy off, the legacy units on again
#   reset   HOST                                 after a rollback, before another attempt: the attempt's mesh gone
#                                                (Murmur: a data dir or node key is never reused); Oy must be off
#   status  HOST                                 what runs, `oy status --json`, the port
#
# INSTANCE: the legacy hub it takes over and the names of Oy's files:
#   live       yo-hub           127.0.0.1:8080  /etc/yo/hub.env           /var/lib/yo           -> oy      /etc/oy      /var/lib/oy      user yo
#   dev        yo-hub-full-dev  127.0.0.1:8090  /etc/yo/hub-full-dev.env  /var/lib/yo-full-dev  -> oy-dev  /etc/oy-dev  /var/lib/oy-dev  user yo-dev
#   dev-plain  yo-hub-dev       127.0.0.1:8090  /etc/yo/hub-dev.env       /var/lib/yo-dev       -> oy-dev  (as dev)
# dev is the full-mode dev hub (Raft voter, no socket unit): its dev-only mesh node yo-mesh-node-7010 stops and comes
# back with it; its tables are in two files (yo-hub.sqlite, yo-hub.sqlite.local) and its waiting envelopes in dev's
# Corrosion: `import` copies all three (backup API) and merge-inbox.py puts them together. Its Raft and full-mode
# settings stay behind (left out of oy.env). Its memory limit (320M) is too small for Oy on its data: MEM sets Oy's.
# Murmur round 21: MESH (default "yo", dev "yo-dev") and OPERATOR_KEYS (the operator keys' pins, comma-separated,
# `oy operator-key public`; required at prep, else no node can ever join). The first node's ML-DSA-87 node key is made
# by `oy migrate` in the state directory and never leaves the server; the operator key is never on a server.
# DROP_BLOBS=1 (import): photos not fetched yet are given up, the freeze is shorter.
# EXTRA_ENV (prep): settings Oy has beyond the legacy environment file, space-separated NAME=VALUE (no spaces in a
# value), e.g. "YO_NAME_ATTEST=on YO_NAME_MIN_ATTESTED=4 YO_NAME_MIN_UNATTESTED=8": appended to oy.env and kept in
# oy.env.extra, which `check` takes into account. No secrets here (they are on the command line).
set -euo pipefail
step=${1:?usage: inplace.sh prep|check|backup|stop|import|start|back|status HOST ...} host=${2:?HOST}
shift 2
here=$(cd "$(dirname "$0")" && pwd)
# UNITS: the legacy units stopped/disabled and, by `back`, enabled/started again (in this order). LOCALDB, CORRODB:
# further files of the legacy hub `import` copies. MEM: Oy's memory limits (empty: the legacy unit's).
LOCALDB="" CORRODB="" MEM=""
case ${INSTANCE:-live} in
live) LEGACY=yo-hub PORT=8080 LENV=hub.env LSTATE=/var/lib/yo SUFFIX="" OY=oy USER_=yo MESH=${MESH:-yo}
      UNITS="yo-hub.socket yo-hub.service" ;;
dev) LEGACY=yo-hub-full-dev PORT=8090 LENV=hub-full-dev.env LSTATE=/var/lib/yo-full-dev SUFFIX=-dev OY=oy-dev
     USER_=yo-dev MESH=${MESH:-yo-dev} UNITS="yo-mesh-node-7010.service yo-hub-full-dev.service"
     LOCALDB=/var/lib/yo-full-dev/yo-hub.sqlite.local CORRODB=/var/lib/yo-corrosion/corrosion.db
     MEM=${MEM:-"MemoryHigh=512M MemoryMax=768M"} ;;
dev-plain) LEGACY=yo-hub-dev PORT=8090 LENV=hub-dev.env LSTATE=/var/lib/yo-dev SUFFIX=-dev OY=oy-dev USER_=yo-dev
     MESH=${MESH:-yo-dev} UNITS="yo-hub-dev.socket yo-hub-dev.service" ;;
*) echo "INSTANCE: live, dev or dev-plain" >&2; exit 2 ;;
esac
ETC=/etc/$OY STATE=/var/lib/$OY BIN=/opt/yo/$OY
# The legacy files Oy copies (legacy name in /etc/yo : name in $ETC : the variable naming its path). The keys are the
# instance's own; push and app-link credentials are shared by live and dev. One that is absent is left out.
FILES="hub-key$SUFFIX:hub.key:YO_HUB_KEY_FILE server-cert$SUFFIX:server.cert:YO_SERVER_CERT_FILE
zk-params$SUFFIX:zk.params:YO_ZK_PARAMS_FILE ohttp-key$SUFFIX:ohttp.key:YO_OHTTP_KEY_FILE apns.p8:apns.p8:YO_APNS_KEY_FILE
fcm-service-account.json:fcm.json:YO_FCM_SERVICE_ACCOUNT_FILE assetlinks.json:assetlinks.json:"
# Settings of the legacy unit that stay behind on purpose: the Corrosion and the old mesh era, the legacy paths and
# the unit's own credential paths (Oy sets its own for each file above).
LEFTOVER="YO_CORROSION_API YO_CORROSION_DB YO_CORROSION_METRICS YO_HUB_NAME YO_HUB_INDEX YO_MESH_PEERS YO_MESH_HOST
YO_MESH_CONFIG YO_MESH_MODE YO_PEER_LISTEN YO_RAFT_VOTERS YO_RAFT_ID YO_RAFT_PREFER YO_RAFT_HEARTBEAT_MS
YO_RAFT_ELECTION_MS YO_DB YO_LISTEN YO_BLOB_DIR"
# oy.env = the legacy environment file, its credential paths this unit's: the legacy unit's directory and its
# credential names (hub-key ...) turned to Oy's (hub.key ...), as systemd lets EnvironmentFile= win over Environment=.
ENVSED='s#/run/credentials/LEGACY.service/#/run/credentials/OY.service/#g; s#/run/credentials/OY.service/hub-key$#/run/credentials/OY.service/hub.key#; s#/run/credentials/OY.service/server-cert$#/run/credentials/OY.service/server.cert#; s#/run/credentials/OY.service/zk-params$#/run/credentials/OY.service/zk.params#; s#/run/credentials/OY.service/ohttp-key$#/run/credentials/OY.service/ohttp.key#'
ENVSED=${ENVSED//LEGACY/$LEGACY}; ENVSED=${ENVSED//OY.service/$OY.service}
# Full mode's own settings (Raft, the peer listener) are no settings of Oy's: left out of oy.env.
ENVSED="$ENVSED; /^YO_RAFT_[A-Z_]*=/d; /^YO_MESH_MODE=/d; /^YO_PEER_LISTEN=/d"
ssh_() { ssh -o BatchMode=yes "$@"; }
t() { python3 -c "import sys,time; print(round(time.time()-float(sys.argv[1]),1))" "$1"; }
vars="ENVSED='$ENVSED' UNITS='$UNITS' LOCALDB='$LOCALDB' CORRODB='$CORRODB' MEM='$MEM' LEGACY=$LEGACY PORT=$PORT LENV=$LENV LSTATE=$LSTATE SUFFIX='$SUFFIX' OY=$OY USER_=$USER_ ETC=$ETC STATE=$STATE BIN=$BIN"

case $step in
prep)
    id=${1:?ID} zone=${2:?ZONE} listen=${3:?MESH_LISTEN} bin=${4:?OY_BINARY}
    [ -n "${OPERATOR_KEYS:-}" ] || { echo "OPERATOR_KEYS: the operator keys' pins (oy operator-key public), comma-separated" >&2; exit 2; }
    pins=$(python3 -I -c 'import json,re,sys; p=[x.strip() for x in sys.argv[1].split(",") if x.strip()]
assert p and all(re.fullmatch("[0-9a-f]{64}", x) for x in p), "OPERATOR_KEYS: 64 hex digits each"
print(json.dumps(p))' "$OPERATOR_KEYS")
    [[ $MESH =~ ^[a-z0-9][a-z0-9.-]*$ ]] || { echo "MESH: lowercase letters, digits, dots and dashes" >&2; exit 2; }
    ssh_ "$host" "cat > $BIN.new && chmod 0755 $BIN.new && mv -f $BIN.new $BIN" <"$bin"
    # The mesh's tables, from the checkout this script is in (the binary's own commit).
    sed -n '/^\[tables\./,$p' "$here/../../../server/murmur.toml" | ssh_ "$host" "cat > /root/$OY-tables.toml"
    for kv in ${EXTRA_ENV:-}; do [[ $kv =~ ^YO_[A-Z0-9_]+=[^\'\"]*$ ]] || { echo "EXTRA_ENV: $kv: NAME=VALUE" >&2; exit 2; }; done
    ssh_ "$host" "$vars FILES='$FILES' ID='$id' ZONE='$zone' LISTEN_='$listen' MESH='$MESH' PINS='$pins' EXTRA_ENV='${EXTRA_ENV:-}' bash -s" <<'EOF'
set -euo pipefail
[ -f /etc/yo/$LENV ] || { echo "refused: /etc/yo/$LENV missing (is this the legacy $LEGACY server?)" >&2; exit 1; }
[ ! -e $STATE/murmur ] || { echo "refused: $STATE/murmur exists (a mesh of an earlier attempt: remove it with its .last-run)" >&2; exit 1; }
id -u $USER_ >/dev/null 2>&1 || useradd --system --home-dir $STATE --shell /usr/sbin/nologin $USER_
install -d -m 0750 -o $USER_ -g $USER_ $STATE
# $ETC: the hub's user reads the configuration (0640 root:$USER_), every secret stays root's (0600); /etc/yo untouched.
install -d -m 0750 -o root -g $USER_ $ETC
cd $ETC
creds="" envs=""
for f in $FILES; do
  legacy=${f%%:*} rest=${f#*:} name=${rest%%:*} var=${rest#*:}
  [ -f /etc/yo/$legacy ] || { echo "  (no /etc/yo/$legacy: left out)"; continue; }
  install -m 0600 -o root -g root /etc/yo/$legacy $name
  creds="$creds
LoadCredential=$name:$ETC/$name"
  [ -z "$var" ] || envs="$envs $var=%d/$name"
done
# The legacy environment, every line, its credential paths this unit's ($LENV itself unchanged).
# Then what Oy has beyond it (EXTRA_ENV), one per line, kept apart for `check`.
printf '%s\n' $EXTRA_ENV | grep . > oy.env.extra.new || true
chmod 0600 oy.env.extra.new && mv oy.env.extra.new oy.env.extra
{ sed "$ENVSED" /etc/yo/$LENV; cat oy.env.extra; } > oy.env.new
chmod 0600 oy.env.new && mv oy.env.new oy.env
cat > hub.toml.new <<TOML
# Oy in place of $LEGACY (inplace.sh). Push, attestation and the rest from oy.env (the legacy YO_* configuration).
listen = "127.0.0.1:$PORT"
[mail]
enabled = true
[push]
enabled = true
[attestation]
enabled = true
[support]
enabled = true
[diag]
enabled = true
[killswitch]
enabled = false
TOML
mv hub.toml.new hub.toml; chown root:$USER_ hub.toml; chmod 0640 hub.toml
{ printf '[node]\nid = "%s"\nzone = "%s"\nlisten = "%s"\ndata_dir = "%s/murmur"\nkey = "node.key"\n\n[cluster]\nmesh = "%s"\noperator_keys = %s\nvoters = 3\nseeds = []\n\n' \
    "$ID" "$ZONE" "$LISTEN_" "$STATE" "$MESH" "$PINS"
  cat /root/$OY-tables.toml; } > murmur.toml.new
mv murmur.toml.new murmur.toml; chown root:$USER_ murmur.toml; chmod 0640 murmur.toml
# Memory limits as the legacy unit has them (a drop-in there), else none.
mem=$(systemctl show -p MemoryHigh -p MemoryMax $LEGACY.service | grep -v '=infinity$' || true)
[ -z "$MEM" ] || mem=$(printf '%s\n' $MEM)
cat > /etc/systemd/system/$OY.socket <<UNIT
[Unit]
Description=Oy socket on $LEGACY's port ($LEGACY.socket must be stopped; inplace.sh)
Conflicts=$LEGACY.socket
[Socket]
ListenStream=127.0.0.1:$PORT
NoDelay=yes
[Install]
WantedBy=sockets.target
UNIT
cat > /etc/systemd/system/$OY.service <<UNIT
[Unit]
Description=Oy, the mesh's first node, in place of $LEGACY (inplace.sh)
After=network-online.target tailscaled.service $OY.socket
Requires=$OY.socket
Wants=network-online.target
Conflicts=$LEGACY.service
[Service]
ExecStart=$BIN --config $ETC/hub.toml
EnvironmentFile=$ETC/oy.env
# Never the legacy paths: Oy's state is its Murmur data dir in $STATE (the legacy database and blobs stay as they are
# for a rollback).
Environment=YO_DB=$STATE/oy-unused.sqlite YO_BLOB_DIR=$STATE/blobs YO_LISTEN=127.0.0.1:$PORT
Environment=YO_TRUST_CLOUDFLARE=1$creds
Environment=$envs
Restart=always
RestartSec=2
RestartPreventExitStatus=78
TimeoutStopSec=60
LimitNOFILE=65536
User=$USER_
Group=$USER_
StateDirectory=$OY
UMask=0077
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
RestrictAddressFamilies=AF_INET AF_INET6 AF_UNIX
LockPersonality=yes
MemoryDenyWriteExecute=yes
SystemCallArchitectures=native
SystemCallFilter=@system-service
$mem
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
echo "prep done: $($BIN --version); $OY in place of $LEGACY, mesh $MESH, operator keys $PINS"
EOF
    ;;
check)
    # 1. Every Environment= of the legacy unit (its drop-ins included, as systemd merged them) carried over: in
    #    oy.service, or in oy.env (the legacy environment file's copy), or a known leftover.
    # 2. Every key and credential, and oy.env, equal to the legacy file by hash (names only printed).
    ssh_ "$host" "$vars FILES='$FILES' LEFTOVER='$LEFTOVER' bash -s" <<'EOF'
set -uo pipefail
bad=0
legacy=$(systemctl show -p Environment --value $LEGACY.service | tr ' ' '\n' | sed -n 's/^\(YO_[A-Z0-9_]*\)=.*/\1/p' | sort -u)
fileenv=$(sed -n 's/^\(YO_[A-Z0-9_]*\)=.*/\1/p' /etc/yo/$LENV | sort -u)
oyenv=$( { systemctl show -p Environment --value $OY.service | tr ' ' '\n'; cat $ETC/oy.env; } | sed -n 's/^\(YO_[A-Z0-9_]*\)=.*/\1/p' | sort -u)
# (no pipeline around the loop: `bad` must survive it; LEFTOVER as one line of words)
leftover=" $(echo $LEFTOVER) "
for v in $(printf '%s\n' $legacy $fileenv | sort -u); do
  if echo "$oyenv" | grep -qx "$v"; then r=carried
  elif [[ $leftover == *" $v "* ]]; then r="left behind (Raft/full mode, Corrosion/old mesh era or legacy path)"
  else r=MISSING; bad=1; fi
  printf '  env %-30s %s\n' "$v" "$r"
done
echo "  drop-ins of $LEGACY (stay for the rollback): $(ls /etc/systemd/system/$LEGACY.service.d/ 2>/dev/null | tr '\n' ' ')"
for f in $FILES; do
  legacy=${f%%:*} rest=${f#*:} name=${rest%%:*}
  a=$( [ -f /etc/yo/$legacy ] && sha256sum < /etc/yo/$legacy | cut -c1-64 || echo absent)
  b=$( [ -f $ETC/$name ] && sha256sum < $ETC/$name | cut -c1-64 || echo absent)
  if [ "$a" = "$b" ]; then r=equal; [ "$a" = absent ] && r="absent on both"; else r=DIFFERENT; bad=1; fi
  printf '  file %-24s %s\n' "$name" "$r"
done
a=$( { sed "$ENVSED" /etc/yo/$LENV; cat $ETC/oy.env.extra 2>/dev/null; } | sha256sum | cut -c1-64)
b=$(sha256sum < $ETC/oy.env | cut -c1-64)
[ "$a" = "$b" ] && echo "  file oy.env                   equal ($LENV, credential paths $OY's, + $(grep -c . $ETC/oy.env.extra 2>/dev/null || echo 0) of oy.env.extra: $(cut -d= -f1 $ETC/oy.env.extra 2>/dev/null | tr '\n' ' '))" || { echo "  file oy.env DIFFERENT"; bad=1; }
# Every credential path oy.env names is one this unit loads.
# (from the unit and its drop-ins: `systemctl show` prints LoadCredential as "[unprintable]")
loaded=$(systemctl cat $OY.service | sed -n 's/^LoadCredential=\([^:]*\):.*/\1/p')
for c in $(grep -o "/run/credentials/[^/]*/[^\" ]*" $ETC/oy.env | sort -u); do
  unit=${c#/run/credentials/}; unit=${unit%%/*}; name=${c##*/}
  if [ "$unit" = "$OY.service" ] && echo "$loaded" | grep -qx "$name"; then echo "  cred $name: loaded by $OY"
  else echo "  cred $c: NOT LOADED by $OY.service"; bad=1; fi
done
for k in MemoryHigh MemoryMax; do
  a=$(systemctl show -p $k --value $LEGACY.service) b=$(systemctl show -p $k --value $OY.service)
  if [ -n "$MEM" ]; then echo "  unit $k: $OY $b (set: MEM), $LEGACY $a"
  elif [ "$a" = "$b" ]; then echo "  unit $k $a: equal"
  else echo "  unit $k: $LEGACY $a, $OY $b: DIFFERENT"; bad=1; fi
done
echo "  legacy units stopped by stop, started by back: $UNITS"
[ $bad = 0 ] && echo "check: ok" || echo "check: FAILED"
exit $bad
EOF
    ;;
backup)
    label=${1:?LABEL}
    ssh_ "$host" "LSTATE=$LSTATE OY=$OY LABEL='$label' python3 -I -" <<'EOF'
import glob, os, shutil, sqlite3, time
src_path = os.path.join(os.environ["LSTATE"], "yo-hub.sqlite")
d = os.path.join("/var/lib/yo-backup", "golive" + ("" if os.environ["OY"] == "oy" else "-dev"))
os.makedirs(d, mode=0o700, exist_ok=True)
need = os.path.getsize(src_path) * 2
free = shutil.disk_usage(d).free
if free < need:
    raise SystemExit(f"refused: {free >> 20} MB free in {d}, need {need >> 20} MB")
name = os.path.join(d, time.strftime("yo-hub-%Y%m%d-%H%M%S", time.gmtime()) + "-" + os.environ["LABEL"] + ".sqlite")
start = time.time()
src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
os.umask(0o077)
dst = sqlite3.connect(name)
src.backup(dst)
ok = dst.execute("PRAGMA quick_check").fetchone()[0]
dst.close()
for old in sorted(glob.glob(os.path.join(d, "yo-hub-*.sqlite")))[:-3]:
    os.remove(old)
print(f"backup: {name} ({os.path.getsize(name) >> 20} MB, quick_check {ok}, {time.time() - start:.1f} s)")
EOF
    ;;
stop)
    s=$(date +%s.%N)
    ssh_ "$host" "systemctl stop $UNITS; systemctl disable -q $UNITS
      for u in $UNITS; do echo \"\$u: \$(systemctl is-active \$u) (\$(systemctl is-enabled \$u 2>&1))\"; done"
    echo "stop: $(t "$s") s" ;;
import)
    scp -q "$here/merge-inbox.py" "$host:/usr/local/bin/merge-inbox.py"
    ssh_ "$host" "$vars DROP_BLOBS=${DROP_BLOBS:-0} bash -s" <<'EOF'
set -euo pipefail
t() { python3 -c "import sys,time; print(round(time.time()-float(sys.argv[1]),1))" "$1"; }
s=$(date +%s.%N)
for u in $UNITS; do ! systemctl is-active -q $u || { echo "refused: $u still runs (inplace.sh stop first)" >&2; exit 1; }; done
I=$STATE/import
rm -rf "$I"; mkdir -p "$I"
LSTATE=$LSTATE I=$I LOCALDB=$LOCALDB CORRODB=$CORRODB python3 -I -c '
import os, sqlite3
def copy(src, dst):
    s = sqlite3.connect("file:" + src + "?mode=ro", uri=True)
    d = sqlite3.connect(dst); s.backup(d); d.close()
copy(os.environ["LSTATE"] + "/yo-hub.sqlite", os.environ["I"] + "/yo-hub.sqlite")
# a full-mode hub: its second file, and its waiting envelopes in Corrosion (merge-inbox.py puts them together)
if os.environ["LOCALDB"]:
    copy(os.environ["LOCALDB"], os.environ["I"] + "/local.sqlite")
if os.environ["CORRODB"]:
    copy(os.environ["CORRODB"], os.environ["I"] + "/corrosion.db")'
echo "snapshot: $(t $s) s ($(du -sh $I | cut -f1))"
ln -s $LSTATE/blobs "$I/blobs"
# Photos not fetched yet never hold the move up: a missing file drops its row (DROP_BLOBS=1: all of them).
[ "${DROP_BLOBS:-0}" != 1 ] || python3 -I -c "import sqlite3; c=sqlite3.connect('$I/yo-hub.sqlite'); n=c.execute('delete from message_blob').rowcount; c.commit(); print('blobs dropped:', n)"
s=$(date +%s.%N); python3 -I /usr/local/bin/merge-inbox.py "$I" --drop-missing-blobs; echo "merge/check: $(t $s) s"
s=$(date +%s.%N)
# As root (it reads the legacy blob files), into Oy's own state directory; then Oy's user owns it.
(cd $STATE && umask 077 && MURMUR_CONFIG=$ETC/murmur.toml YO_BLOB_DIR=$I/blobs $BIN migrate --from $I/yo-hub.sqlite)
chown -R $USER_:$USER_ $STATE/murmur
echo "migrate: $(t $s) s; node key id $(runuser -u $USER_ -- env MURMUR_CONFIG=$ETC/murmur.toml $BIN node-key public)"
EOF
    ;;
start)
    s=$(date +%s.%N)
    ssh_ "$host" "systemctl enable -q --now $OY.socket $OY.service
      for i in \$(seq 120); do
        st=\$(runuser -u $USER_ -- env YO_CONFIG=$ETC/hub.toml $BIN status --json 2>/dev/null) &&
          echo \"\$st\" | grep -q '\"role\":\"leader\"' &&
          curl -fsS -o /dev/null http://127.0.0.1:$PORT/.well-known/yo-hub && { echo '$OY leads and answers on :$PORT'; exit 0; }
        sleep 0.5
      done; journalctl -u $OY -n 20 --no-pager; exit 1"
    echo "start: $(t "$s") s" ;;
back)
    s=$(date +%s.%N)
    ssh_ "$host" "systemctl disable -q --now $OY.service $OY.socket
      systemctl enable -q $UNITS; systemctl start $UNITS
      for i in \$(seq 60); do curl -fsS -o /dev/null http://127.0.0.1:$PORT/.well-known/yo-hub && { echo '$LEGACY answers on :$PORT'; exit 0; }; sleep 0.5; done
      journalctl -u $LEGACY -n 20 --no-pager; exit 1"
    echo "back: $(t "$s") s" ;;
reset)
    ssh_ "$host" "set -e
      if systemctl is-active -q $OY.service $OY.socket; then echo 'refused: $OY runs (inplace.sh back first)' >&2; exit 1; fi
      rm -rf $STATE/murmur $STATE/murmur.last-run $STATE/import $STATE/blobs
      echo \"$OY: this attempt's mesh is gone ($STATE/murmur, .last-run, import); next: stop, import, start\"" ;;
status)
    ssh_ "$host" "for u in $UNITS $OY.service; do echo -n \"\$u: \$(systemctl is-active \$u) \$(systemctl is-enabled \$u 2>&1); \"; done; echo
      runuser -u $USER_ -- env YO_CONFIG=$ETC/hub.toml $BIN status --json 2>/dev/null || echo '(no oy status)'
      curl -sS -o /dev/null -w ':$PORT /.well-known/yo-hub %{http_code} %{time_total}s\n' http://127.0.0.1:$PORT/.well-known/yo-hub" ;;
*) echo "usage: inplace.sh prep|check|backup|stop|import|start|back|status HOST ..." >&2; exit 2 ;;
esac
