#!/bin/bash
# A released Devid with a dry run's manifest (Phase 20 K2): old-devid.sh <run id> <version> <os-arch>
set -euo pipefail
RUN="$1" VER="$2" KEY="$3"
REPO=hadziqmtqn/devid-binaries
W="$PWD/old"; mkdir -p "$W/rel" "$W/bin"
exe=""; case "$KEY" in windows*) exe=.exe ;; esac
sha="shasum -a 256"; command -v shasum > /dev/null || sha=sha256sum
py=python3; command -v python3 > /dev/null || py=python
gh release download "devid-v$VER" -R $REPO -p "devid-$KEY$exe" -p checksums.txt -D "$W/bin"
(cd "$W/bin" && grep " \*\{0,1\}devid-$KEY$exe\$" checksums.txt | $sha -c -)
chmod +x "$W/bin/devid-$KEY$exe"; DEVID="$W/bin/devid-$KEY$exe"
"$DEVID" --version
gh run download "$RUN" -R $REPO -n db-manifest -D "$W"
gh run download "$RUN" -R $REPO -p "db-*-${KEY#darwin-}" -D "$W/all"   # macOS's artifacts have no "darwin" in their names
find "$W/all" -name '*.tar.gz' -exec mv {} "$W/rel/" \;
ls -l "$W/rel"
# The same manifest, with the archives beside it instead of in a release.
"$py" - "$W" <<'P'
import json, pathlib, sys
w = pathlib.Path(sys.argv[1]).resolve()
base = (w / "rel").as_uri()
def walk(x):
    if isinstance(x, dict):
        for k, v in x.items():
            if k == "url": x[k] = base + "/" + v.rsplit("/", 1)[1]
            else: walk(v)
m = json.loads((w / "manifest.json").read_text())
assert "mariadb" in m, list(m)
print("manifest:", {k: list(v) for k, v in m.items() if isinstance(v, dict) and k != "mongosh"})
walk(m)
(w / "rel" / "manifest.json").write_text(json.dumps(m))
(w / "url").write_text(base + "/manifest.json")
P
export DEVID_DB_MANIFEST_URL="$(cat "$W/url")"
echo "$DEVID_DB_MANIFEST_URL"

home="$(mktemp -d "${RUNNER_TEMP:-/tmp}/dold.XXXXXX")"
[ -n "$exe" ] && home="$(cygpath -w "$home")"
export DEVID_HOME="$home"
printf 'http_port = 18188\nhttps_port = 18543\ndns_port = 15453\nupdate_check_minutes = 0\n' > "$home/config.toml"
"$DEVID" daemon run > "$W/daemon.log" 2>&1 &
for _ in $(seq 100); do "$DEVID" status > /dev/null 2>&1 && break; sleep 0.2; done
echo "== db list --available"; "$DEVID" db list --available | tee "$W/list"
for e in MySQL PostgreSQL MongoDB; do grep -qi "$e" "$W/list" || { echo "FAIL: $e is not offered"; exit 1; }; done
! grep -qi mariadb "$W/list" || { echo "FAIL: MariaDB is offered"; exit 1; }
echo "== db start mariadb must be refused"; ! "$DEVID" db start mariadb || { echo "FAIL: it started MariaDB"; exit 1; }
if [ -n "$exe" ]; then
  for e in mysql postgresql mongodb; do
    "$DEVID" db start $e || { echo "FAIL: db start $e"; tail -30 "$W/daemon.log"; exit 1; }
  done
  "$DEVID" db list
fi
"$DEVID" daemon stop
[ -n "$exe" ] || { unset DEVID_HOME; devid/scripts/db-e2e.sh "$DEVID"; }
echo "old Devid $VER on $KEY: ok"
