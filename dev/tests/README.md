# tests

The crate `oy-tests`: Oy end to end, oy-client (the demo app's content) against a real oy-hub over HTTP on localhost
(`tests/e2e.rs`: registration, sealed messages both ways, a group, two apps on one hub that never see each other).
The server's own tests are beside it (`server/tests/`: Murmur meshes, the migration, apps, the version); the client
core's unit tests in `client/`; the deploy tool's in `ops/deploy/tests/`, the admin's in `ops/admin/`.

- `no-yo.sh`: nothing in Oy depends on an app (no package, path or git source of Yo).
