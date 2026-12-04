#!/usr/bin/env bash
# The hub tests with the live mesh's round trips (server/tests/latency.rs), in a user and network namespace of their
# own (no root needed): a bridge 10.9.0.0/24 the test client sits on; each hub the tests start gets a network namespace
# of its own linked to it (hub-1 Falkenstein 10.9.0.1, hub-4 Tokyo .4, hub-5 Chicago .5), each link delayed by tc
# netem (fsn-nrt 245 ms, fsn-ord 100 ms, nrt-ord 150 ms round trip). Builds first, outside (the namespace has no
# network).
#
#   dev/tests/latency-mesh.sh                      # every test of latency.rs
#   dev/tests/latency-mesh.sh three_voters         # one of them
set -euo pipefail
cd "$(dirname "$0")/../.."
cargo test -p oy-hub --test latency --locked --no-run
exec unshare --user --map-root-user --net bash -euo pipefail -c '
ip link set lo up
ip link add br0 type bridge
ip addr add 10.9.0.254/24 dev br0
ip link set br0 up
OY_NETEM=1 exec cargo test -p oy-hub --test latency --locked --offline -- --nocapture --test-threads 1 "$@"
' latency-mesh "$@"
