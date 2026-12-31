# devid-binaries

Prebuilt binaries for **[Devid](https://devid.bekenweb.com)**, a local development environment for Laravel, PHP and Node.js on Macs (Intel or Apple silicon) and on Linux (Ubuntu and Arch, x86_64):
- `devid` itself (the CLI, TUI and daemon), and the Devid desktop app for macOS;
- static PHP 8.3 / 8.4 / 8.5 / 8.6 (php + php-fpm, with Xdebug and pcov as loadable `.so` files);
- a catalog of extra PHP extensions built against them;
- nginx, and the official Caddy and Mailpit builds, mirrored unmodified.

Devid's source is public in [`hadziqmtqn/devid`](https://github.com/hadziqmtqn/devid), under the GNU AGPL v3. This repository holds the build scripts for PHP and the web servers, and every release. Bug reports and feature requests go to [`devid`'s issues](https://github.com/hadziqmtqn/devid/issues/new/choose).

**Using Devid:** the [guide](https://devid.bekenweb.com/docs) covers install options, sites, Node.js apps and dev servers, PHP and extensions, web servers, sharing a site, the desktop app, the TUI, HTTPS, updates, troubleshooting and uninstall.

> **Notice: open-source personal project, provided as is, without warranty.**
> - The macOS builds are **ad-hoc signed and not notarized**. They are meant to be downloaded by Devid itself (no Gatekeeper quarantine). If you download one by hand in a browser, macOS will block it until you remove the quarantine attribute.
> - Tested platforms:
>   - **By hand:** an M1 with macOS 26, Intel with macOS 14, and on x86_64 Ubuntu 24.04 Desktop, Arch Linux with KDE Plasma, and CachyOS.
>   - **On GitHub's runners:** each build runs its checks natively, and each `devid` release serves a test site with the real PHP and nginx on every target before it is published. On Linux, a release also goes through `devid setup` and `devid uninstall`, on Ubuntu and on Arch (in a VM).
>   - **Minimums:** macOS 12.0; for Devid on Linux, Ubuntu 24.04 or 26.04, or Arch Linux and the distributions built on it (from Devid 0.20.0).
> - `devid setup` asks for your password once and **changes the system**. `devid uninstall` undoes all of it.
>   - **On macOS:** it adds `/etc/resolver/test`, trusts Devid's certificate authority in the System keychain, and forwards ports 80 and 443 to 8088 and 8443 with a pf anchor.
>   - **On Linux:** it adds a systemd-resolved drop-in for `.test` (turning systemd-resolved on where it is off, as on a plain Arch install), trusts Devid's certificate authority in the system store, and redirects ports 80 and 443 with an nftables table that a small system unit loads at boot. As your user, it also adds the CA to Chrome's and Firefox's certificate databases with `certutil`.
> - Bug reports and feature requests are welcome in [`devid`'s issues](https://github.com/hadziqmtqn/devid/issues/new/choose), but no support is promised. Use at your own risk.

## Install Devid

With the desktop app:

```sh
curl -fsSL https://github.com/hadziqmtqn/devid-binaries/releases/download/devid-latest/install.sh | sh -s -- --gui
```

Without it (the CLI and TUI only):

```sh
curl -fsSL https://github.com/hadziqmtqn/devid-binaries/releases/download/devid-latest/install.sh | sh
```

On Linux (x86_64), install curl and certutil first, then run the same command. On Ubuntu 24.04 or 26.04 (from Devid 0.19.0):

```sh
sudo apt install curl libnss3-tools
curl -fsSL https://github.com/hadziqmtqn/devid-binaries/releases/download/devid-latest/install.sh | sh
```

On Arch Linux and the distributions built on it, such as CachyOS (from Devid 0.20.0):

```sh
sudo pacman -S --needed curl nss nftables
curl -fsSL https://github.com/hadziqmtqn/devid-binaries/releases/download/devid-latest/install.sh | sh
```

- **One command:** `install.sh` downloads `devid` and runs `devid setup` with the options after `--`, for example `--gui --php 8.3 --server caddy`. Setup installs the daemon, PHP and nginx, and with `--gui` the app as well. Every step and option: [Install](https://devid.bekenweb.com/docs/install) in the guide.
- **Adding the app later:** run `devid setup --gui` in a new terminal, since the first one does not yet have `devid` on its PATH.
- **The desktop app (macOS):** `Devid-darwin-x86_64.zip` or `Devid-darwin-arm64.zip` in the [`devid-latest`](https://github.com/hadziqmtqn/devid-binaries/releases/tag/devid-latest) release (from v0.7.0). There is no app for Linux yet.
  - It is a window on Devid's daemon, so it needs `devid` and `devid setup`.
  - `--gui` installs it into `~/Applications` without a Gatekeeper prompt. A browser download is quarantined; after unzipping it, run `xattr -dr com.apple.quarantine Devid.app`.
- **Updates:** `devid self-update` updates `devid` and the app.
- **Releases:**
  - `devid-v<version>` (one per version) and `devid-latest` (always the newest) hold `devid-darwin-x86_64`, `devid-darwin-arm64`, `devid-linux-x86_64` (from v0.19.0), `install.sh`, `devid-version.txt`, `Devid-darwin-x86_64.zip`, `Devid-darwin-arm64.zip` and `checksums.txt`.
  - The newest stable `devid-v<version>` is the release marked **Latest**, which `devid self-update` reads. A version with a suffix (`devid-v0.11.0-rc.1`) is a pre-release for testing, installed by hand.
  - The dated releases (`2026.11.05-7`) hold PHP, the web servers and the extension catalog. `runtime-latest` always has the newest one's `manifest.json`, which Devid reads.

## What is in a release

| Asset | Contents |
|---|---|
| `php-<version>-<os>-<arch>.tar.gz` | `php`, `php-fpm`, `modules/xdebug.so`, `modules/pcov.so`, `LICENSES/`, `BUILDINFO` (on Windows, see below) |
| `nginx-<version>-<os>-<arch>.tar.gz` | `nginx` (OpenSSL, zlib and PCRE2 linked statically), `LICENSES/`, `BUILDINFO` |
| `ext-<name>-<version>-php<minor>-<os>-<arch>.tar.gz` | one PHP extension built for that PHP release: `<name>.so`, `ext.json` (type, PHP API, license, source and the environment it needs), `LICENSES/`, `BUILDINFO`; imagick also has `etc/` (`policy.xml`, and `type.xml` with the fonts of macOS, or on Linux those of Debian and Ubuntu and of Arch, each font in both layouts) |
| `caddy-<version>-<os>-<arch>.tar.gz` | the **official** Caddy build, unmodified and checked against Caddy's published SHA-512, plus its license and `BUILDINFO` |
| `mailpit-<version>-<os>-<arch>.tar.gz` | the **official** Mailpit build (Devid's mail catcher), unmodified and checked against the SHA-256 GitHub records for the release asset, since Mailpit publishes no checksums; plus its license and `BUILDINFO` |
| `manifest.json` | every asset with its version, URL, SHA-256 and size (read by Devid) |
| `checksums.txt` | `shasum -a 256` format |

`<os>-<arch>` is one of:
- `darwin-x86_64` (Intel Macs) or `darwin-arm64` (Apple silicon), each built natively on its own GitHub runner;
- `linux-x86_64`, built on Ubuntu for Devid on Linux (Devid D-057), which uses them from Devid 0.19.0. PHP and the extensions are built with static-php-cli's zig toolchain for glibc 2.17 and later, so they run on Ubuntu 22.04 and later, Debian 12 and later, and Arch Linux, and they load `.so` files. nginx is fully static (musl).
- `windows-x86_64`, for Devid on Windows 11 (Devid D-066, Phase 17), which uses them from Devid 0.25.0. These are mirrors, not builds, checked on a Windows runner (`scripts/windows-runtime.py`):
  - **PHP:** the PHP project's own NTS build. Its archive holds the zip's files (`php.exe`, `php-cgi.exe`, `php8.dll`, `ext\` and the libraries they load), plus `ext\php_redis.dll`, `modules\php_xdebug.dll` and `modules\php_pcov.dll` where a DLL exists for that PHP. There is no php-fpm on Windows, so Devid runs `php-cgi.exe`. Beside `php.exe` are the Visual C++ runtime's `vcruntime140.dll`, `vcruntime140_1.dll`, `msvcp140.dll` and `vcomp140.dll` (see below).
  - **Catalog extensions:** the PHP Foundation's DLLs, at the version each recipe pins. A recipe with no Windows DLL (memcached, swoole), or none for that PHP yet, is left out. An extension archive holds `php_<name>.dll` and the DLLs it loads, and its `ext.json` says so.
  - **nginx:** nginx.org's Windows build, of the version the other platforms build.
  - **Caddy and Mailpit:** their official Windows builds.
  - **The Visual C++ runtime:** a fresh Windows 11 has none, and PHP, its extensions and the databases are built with Visual Studio: without it, `php.exe` ends at once with 0xC0000135 (Devid's `phase-17.md`, "W1 results on the VM"). So every Windows archive carries the runtime DLLs its files import, beside each of its programs, and Devid installs nothing system-wide. `scripts/vcredist.py` takes them, unmodified and Microsoft-signed, from the newest `vc_redist.x64.exe` without installing it: 14.51 or newer, which PHP 8.6's VS18 build needs. Microsoft lets an application ship these DLLs in its own folder; `LICENSES\vcredist-NOTICE.txt` says which redistributable they came from. GitHub's runners have the runtime in System32, which would hide a missing DLL from the smoke tests, so each archive is also checked by reading its files' imports. A catalog extension's runtime imports are found in PHP's folder, which holds `vcomp140.dll` for imagick's OpenMP.

In `manifest.json`, macOS builds are under the arch keys `x86_64` and `arm64`, Linux builds under `linux-x86_64`, and Windows builds under `windows-x86_64`. Where a Windows extension differs from the others in a field such as `file` (`php_<name>.dll`), its `arch` entry carries that field, and its `dlls`.

The PHP builds include these extensions: bcmath, ctype, curl, dom, exif, fileinfo, filter, gd, iconv, intl, mbstring, mysqli, opcache, openssl, pcntl, pdo, pdo_mysql, pdo_pgsql, pdo_sqlite, pgsql, phar, posix, readline, redis, session, simplexml, soap, sockets, sodium, sqlite3, tokenizer, xml, xmlreader, xmlwriter, zip, zlib.

**PHP 8.6** (Devid D-062) is newer than static-php-cli 2.8.5 and than the stable releases of Xdebug, pcov and phpredis. Until they support it, 8.6 is built with Xdebug 3.6.0alpha1, phpredis 6.4.0RC1 and pcov from the commit that fixes 8.6 ([krakjoe/pcov#134](https://github.com/krakjoe/pcov/pull/134)), plus the two configure fixes from static-php-cli's v3 branch ([#1226](https://github.com/crazywhalecc/static-php-cli/pull/1226)): `--enable-pic` instead of `--with-pic`, and `<locale>` before `php.h` in C++ sources. Each one goes once its project releases 8.6 support (`CUSTOM_URLS` in `scripts/build-php.sh`).

### Extension catalog

| Extension | Version | Notes |
|---|---|---|
| apcu | 5.1.28 | |
| igbinary | 3.2.16; 3.2.17RC1 for PHP 8.5 | 3.2.17RC1 is the only release that supports PHP 8.5; none for PHP 8.6 yet |
| memcached | 3.4.0 | libmemcached built in; PHP and JSON serializers and the session handler, without the igbinary and msgpack serializers (no load-order dependency) |
| mongodb | 2.5.6 | carries its own static OpenSSL; TLS to a server with a Devid certificate needs `tlsCAFile` |
| msgpack | 3.0.1 | |
| swoole | 6.2.4 | for the CLI (Laravel Octane); TLS (its own static OpenSSL), HTTP/2, brotli, c-ares and the coroutine curl hook |
| ldap | same as PHP | from php-src, with OpenLDAP built in; uses PHP's own OpenSSL |
| imagick | 3.8.1 | ImageMagick 7.1.2-35 built in: JPEG, PNG, GIF, WebP, AVIF, JPEG XL, TIFF, SVG; HEIC read only; no PDF reading (no Ghostscript). Carries a fix for SVG gradient and pattern fills ([ImageMagick#9093](https://github.com/ImageMagick/ImageMagick/issues/9093)); SVG gradients in `objectBoundingBox` units are not supported by ImageMagick's renderer. Needs `MAGICK_CONFIGURE_PATH` pointing at its `etc/`. |

Each extension is a recipe in `extensions/<name>.sh`: the upstream release with a pinned SHA-256, its configure options and a smoke test.

**For PHP 8.6** the catalog has imagick, ldap and mongodb. apcu, igbinary, memcached, msgpack and swoole follow once a release of theirs supports 8.6: until then their recipes set `SKIP` for it, and `build-ext.sh` builds nothing for them. The 8.6 builds include `extensions/php-8.6-compat.h`, which restores aliases that PHP 8.6 removed (`XtOffsetOf`, `zval_dtor`, `INI_*` and a few more) with their PHP 8.5 definitions, because imagick 3.8.1 still uses them.

**Adding or updating one** is a pull request with its recipe:
- `.github/workflows/catalog.yml` builds and tests the changed recipes for PHP 8.3 to 8.6 with `build-ext.sh`'s checks, publishing nothing. It reads the release cache but never writes it, and it uses the PHP in that cache (`REUSE_PHP=1`) instead of building PHP again, unless the pull request changes how PHP is built or a manual run sets `build_php`.
- Once the PR is merged, the same workflow starts "Build and release", so the extension ships without a Devid release.
- `workflow_dispatch` builds named recipes on demand.

**The weekly upstream check** also runs `scripts/upstream.py --catalog`. Its job summary lists newer stable PECL releases of the recipes, a newer ImageMagick (whose SVG patch must then be checked), and the most downloaded PIE extensions for macOS and NTS PHP that are not in the catalog. It changes nothing by itself.

## Database servers

MySQL, MariaDB, PostgreSQL, MongoDB and Valkey for every platform Devid supports (Devid D-058, D-071, D-073). Devid installs and runs MySQL, PostgreSQL and MongoDB from here since 0.21.0 and MariaDB since 0.27.0; **no Devid release uses Valkey yet**. They are a separate release track, and nothing in the runtime releases or `runtime-latest` changes.

| Asset | Series | Contents |
|---|---|---|
| `mysql-<version>-<os>-<arch>.tar.gz` | 8.4 LTS, 9.7 LTS | the **official** MySQL Community Server build, checked against the SHA-256 pinned in `db/versions.json`: `bin/` (mysqld and the clients), `lib/`, `share/`, `docs/`, licenses and `BUILDINFO`. Left out: mysqld-debug, the debug plugins, the MeCab dictionary, static libraries, headers and man pages. The files kept are not modified. |
| `mariadb-<version>-<os>-<arch>.tar.gz` | 11.8 LTS, 12.3 LTS | Linux and Windows: MariaDB's **official** archive, checked against the SHA-256 pinned in `db/versions.json`. macOS, for which MariaDB publishes no archive: built from its official source here. On every platform the same files (`scripts/mariadb_files.py`): `bin/` (mariadbd and the clients), `lib/plugin/`, `share/`, licenses and `BUILDINFO`. Left out: the large storage engines (RocksDB, Mroonga, Spider, CONNECT and others), Galera, tests, development files, `mariadb-install-db` and the `mysql*` names of the programs. |
| `postgresql-<version>-<os>-<arch>.tar.gz` | 15 to 19 | built from source here: `bin/`, `lib/` (libpq and the contrib modules), `share/`, `include/`, licenses and `BUILDINFO`. Relocatable. OpenSSL 3.5 is linked statically; no ICU, uuid-ossp or LLVM JIT. |
| `mongodb-<version>-<os>-<arch>.tar.gz` | 7.0, 8.0, 9.0 | the **official** MongoDB Community Server `mongod`, unmodified and checked against MongoDB's `full.json`, plus its licenses (SSPL) and `BUILDINFO` |
| `mongosh-<version>-<os>-<arch>.tar.gz` | | the **official** mongosh build, unmodified and checked against GitHub's SHA-256 digest of the asset |
| `valkey-<version>-<os>-<arch>.tar.gz` | 9.1 | compatible with Redis, built from its official source here (`scripts/build-valkey.sh`), checked against the SHA-256 pinned in `db/versions.json`: `bin/valkey-server`, `bin/valkey-cli`, licenses and `BUILDINFO`. Without TLS, since Devid's server listens on `127.0.0.1` only. |

- **Releases:** `db-YYYY.MM.DD-N` holds the archives, `manifest.json`, `checksums.txt` and the sources of what is compiled here under the GPL and the LGPL: MariaDB with what is linked into its macOS programs, and libxcrypt, libaio and libnuma (`scripts/db.py sources`); `db-latest` always has the newest one's `manifest.json`. Its `mysql`, `mariadb`, `postgresql`, `mongodb` and `valkey` entries are keyed by series (`"9.7"`, `"17"`, `"9.0"`), each with a `version` and an `arch` map that uses the same keys as the runtime manifest (`x86_64`, `arm64`, `linux-x86_64`).
- **Platforms:**
  - MySQL's macOS builds need macOS 14 or later, and so do MongoDB 8.0 and 9.0. PostgreSQL, MariaDB and Valkey target macOS 12.
  - **MariaDB on macOS** is relocatable and links only macOS's own libraries. The server uses the wolfSSL in MariaDB's source, whose license has an exception for MariaDB, and the clients a static GnuTLS (`scripts/build-gnutls.sh`), as in MariaDB's own Linux archives. OpenSSL 3 would work, but its Apache-2.0 license does not fit GPL-2.0-only.
  - Oracle stopped building MySQL for Intel Macs after 8.4.11 and 9.7.4, so MySQL is pinned per platform in `db/versions.json`: Intel Macs keep their last build while the others move on. Each `arch` entry in the manifest has its own `version`.
  - On Linux (Ubuntu 22.04 and later, Debian 12 and later, Arch):
    - **MySQL** is Oracle's build for glibc 2.28. `scripts/db-linux-libs.sh` builds libaio and libnuma (for mysqld; Ubuntu 24.04 has libaio only as `libaio.so.1t64`) and ncurses 6 (for the `mysql` client; Arch has only `libncursesw`) into `lib/private`, where the binaries' runpath looks first.
    - **MariaDB** is its generic build for glibc 2.28, with the programs stripped of their debug symbols: 38 MB instead of 394. `mariadbd` links `libcrypt.so.1`, which Arch lacks, so the archive carries it in `lib/`: **run `mariadbd` with `LD_LIBRARY_PATH=<archive>/lib`**, as MongoDB.
    - **PostgreSQL** is built with static-php-cli's zig toolchain for glibc 2.17 and needs only glibc. `psql`'s line editor is libedit with an ncurses built here, which reads the system's terminfo; static-php-cli's ncurses reads only its own build directory.
    - **MongoDB** is its Ubuntu 22.04 build. It links OpenSSL 3, which Arch replaced with OpenSSL 4, so the archive carries OpenSSL 3.5's `libssl.so.3` and `libcrypto.so.3` in `lib/`: **run `mongod` with `LD_LIBRARY_PATH=<archive>/lib`**. libcurl 4 comes from the system, and the CPU needs AVX.
    - **Valkey** is built with zig for glibc 2.17 and needs only glibc.
    - The bundled libraries are built with zig for glibc 2.17 and need only glibc.
  - On Windows x86_64 (Devid D-066, read by Devid since 0.25.0), `scripts/windows-db.py` mirrors each engine's own Windows build on a Windows runner, and builds Valkey, which has none:
    - **MySQL** is Oracle's ZIP Archive, pinned in `db/versions.json` under `windows-x86_64` like the other platforms, without its debug build, the MeCab parser, import libraries and debug symbols.
    - **MariaDB** is its own zip, pinned in `db/versions.json` under `mariadb`.
    - **PostgreSQL** is EDB's binaries zip, the one postgresql.org names for bundling PostgreSQL in another program. `db/versions.json` pins its EDB build and SHA-256 under `postgresql-windows`. The archive keeps `bin\`, `lib\`, `share\` and `include\`; pgAdmin 4, StackBuilder, the documentation and debug symbols are left out.
    - **MongoDB** (`bin\mongod.exe`) and **mongosh** are their official Windows builds.
    - Each of these carries the Visual C++ runtime DLLs its programs import, beside them, as the PHP archives do.
    - **Valkey** is built in MSYS2, whose runtime `msys-2.0.dll` imitates what Windows lacks, such as `fork()` for saving in the background. The archive carries that DLL beside the programs, not modified, and `BUILDINFO` names its version and source. Two of Valkey's files are changed for it: `src/Makefile` loses flags that MSYS2 lacks, and `src/modules/lua/engine_lua.c` exports its two entry points, which the server looks up by name. Microsoft Defender scans the programs, and a release stops if it reports one.
    - **Three things differ from Unix.** PostgreSQL refuses to run under an elevated token, so the smoke test starts it through `pg_ctl`, which drops it. `mongod --shutdown` does not exist on Windows, so MongoDB stops with its `shutdown` command. Valkey stops with `SHUTDOWN`, since Windows has no SIGTERM.
- **Checks:** every archive is unpacked under a new path on its own platform's GitHub runner, and every Linux archive again in Arch, Debian 12 and Ubuntu 22.04 containers. A server is created, started on `127.0.0.1` and a spare port, queried with the bundled client (mongosh for MongoDB) and stopped (`scripts/db-smoke.sh`). On Linux it also checks with `ldd` that the bundled libraries are the ones loaded, and that `psql` on a terminal knows `xterm-256color`. MariaDB is set up as Devid does it, with `mariadbd --bootstrap` and the SQL in `share/`, in a folder with a space, with a certificate made beforehand (without one it makes an RSA key at every start, which takes seconds on Apple silicon); an account with a password must sign in through TLS, and `mariadb-upgrade` must run. Valkey runs with Devid's settings, in a folder with a space: it must run a Lua script, save in the background, and have its data back after a stop and a start. The PostgreSQL build also fails if a file links a library from outside the archive and the system or keeps a link into the build machine, or, on Linux, if it needs a glibc newer than 2.17 or does not start on QEMU's Nehalem CPU; so does Valkey's.
- **Updates:** a version change is a pull request to `db/versions.json`. `.github/workflows/db-release.yml` builds and smoke-tests everything on the pull request, publishing nothing, and publishes a release once it is merged, but only if every archive passed on every platform. Every Monday, `scripts/db.py check` reports newer upstream releases and series in the job summary, and changes nothing. For MariaDB it prints the new SHA-256s from MariaDB's download API, and it says when MariaDB publishes files for macOS. For Valkey it prints the new SHA-256 from [valkey-hashes](https://github.com/valkey-io/valkey-hashes), and names a series newer than Devid's. A new MariaDB may want a newer PCRE2 or fmt: the macOS build then stops and names the source to pin under `sources`. For MySQL, compare the MD5 of each new archive with Oracle's download page before pinning its SHA-256. A new MySQL version can go in without its SHA-256 first: the pull request's `digests` job (`scripts/db.py digests`) downloads each unpinned archive on the runner and prints its SHA-256 and MD5. Compare the MD5 with Oracle's page, then pin the SHA-256. The Monday check also looks for Oracle's hotfix re-releases, such as 8.4.13.1.

## Node.js, Bun, pnpm and Corepack

Pins, not builds (Devid D-072): Devid will download these programs from their makers, and **no Devid release does so yet**. The rolling release `node-latest` holds only a `manifest.json` with each program's version and, for each platform, its URL at its maker, its SHA-256 and its size.

| Program | Versions | Maker | Where its checksum comes from |
|---|---|---|---|
| Node.js | the newest 22, 24 and 26 | nodejs.org | its `SHASUMS256.txt`, whose signature `gpgv` checks with the keys in [nodejs/release-keys](https://github.com/nodejs/release-keys) |
| Bun | the newest | its GitHub releases | the digest GitHub records for the file |
| pnpm | the newest | its GitHub releases | the digest GitHub records for the file |
| Corepack, which fetches the Yarn a project names | the newest | npm | npm's SHA-512; the SHA-256 is computed here from the same file |

- **Every day,** `.github/workflows/node.yml` looks for newer versions (`scripts/node.py find`). When there is one, `scripts/node.py test` downloads every program, checks it and runs it on macOS (Intel and Apple silicon), Linux and Windows.
- **What a program must do:** print its version, install a package from npm, and run a small web server that uses it. Corepack must bring Yarn 1 and Yarn 4 on each Node.js. The runners would hide three things, so these are checked as well: the oldest macOS a program starts on, whether it starts on a plain Ubuntu 24.04, 26.04 and Arch, and whether it needs the Visual C++ runtime on Windows.
- **`node-latest` changes only when every program passed on every platform.** Otherwise the run fails, the published manifest stays as it is, and the next day tries again.
- **Two things wait for a person:** a version that goes down, and a file that changed under the same URL. The run fails until a pull request pins that program in `HOLD` (`scripts/node.py`). `HOLD` also keeps back a version that does not pass, so that the other programs still get theirs.
- **Node.js's series** are listed in `NODE` (`scripts/node.py`). The run warns when Node ends one of them and when a new one becomes LTS.
- **In the manifest,** the arch keys are those of the others, and `macos_min` is the oldest macOS of a program: 13.5 for Node.js 24 and 26, 13.0 for Bun. On Linux, Node.js 26 needs `libatomic.so.1` (`libatomic1` on Ubuntu, `libatomic` on Arch).

## How they are built

- `scripts/build-php.sh` uses [static-php-cli](https://github.com/crazywhalecc/static-php-cli) (version pinned, archive SHA-256-checked before it runs).
- `scripts/build-ext.sh` builds the extension catalog in the same job as each PHP version, against that version's build root, from the recipes in `extensions/`.
- `scripts/build-nginx.sh` builds nginx stable against static OpenSSL and zlib.
- `scripts/mirror-caddy.sh` downloads the official Caddy release and verifies its SHA-512 (no rebuild).
- `scripts/mirror-mailpit.sh` downloads the official Mailpit release and verifies it against GitHub's SHA-256 digest of the asset (no rebuild).
- `scripts/manifest.py` writes `manifest.json` and `checksums.txt`.
- `scripts/mirror-mysql.sh`, `scripts/mirror-mongodb.sh`, `scripts/mirror-mongosh.sh`, `scripts/build-postgres.sh`, `scripts/mirror-mariadb.sh`, `scripts/build-mariadb.sh` and `scripts/build-valkey.sh` make the database archives, and `scripts/db.py` their manifest (see [Database servers](#database-servers)).
- `.github/workflows/release.yml` builds on GitHub's `macos-15-intel` (x86_64), `macos-15` (arm64) and `ubuntu-24.04` (Linux x86_64) runners and publishes the release.

Every build fails if a binary links anything from `/usr/local` or `/opt/homebrew` (Homebrew), if Xdebug does not load, if a required extension is missing, or if PHP's readline does not find `xterm-256color` in the system's terminfo. Every extension build also fails if:
- the `.so` links a library outside `/usr/lib` and `/System`, or keeps an rpath into the build machine;
- one of its undefined symbols is in neither PHP's binary nor a linked system library;
- it does not load in `php` and `php-fpm`, with and without Xdebug;
- its smoke test fails.

On Linux, `scripts/check-linux.sh` replaces the macOS link checks: every binary and `.so` may need only glibc's own libraries, no glibc symbol newer than 2.17 and no rpath, and nginx must be fully static. PHP, php-fpm and nginx must also run on an older CPU (QEMU's Nehalem), since a build for the build machine's CPU once crashed on older ones, and each extension's smoke test runs there too. The Linux load checks set `LD_BIND_NOW`, so a missing symbol, or one only in another glibc version, fails the load at once. Every Linux extension is linked with `-z nodelete`, so the exit handlers of the libraries inside it still run after PHP unloads it, and with `-Bsymbolic`, so it uses its own copies of those libraries rather than PHP's.

## Updates

`.github/workflows/check-upstream.yml` runs every Monday (08:00 Asia/Jakarta). It compares the newest PHP 8.3 to 8.6 (php.net), nginx stable (even minor), Caddy and Mailpit with `runtime-latest`'s `manifest.json`, and starts a new build when anything is newer. The build scripts pick those same newest versions unless `NGINX_VER` / `CADDY_VER` / `MAILPIT_VER` are pinned. On a Mac with Devid, `devid update` then installs the new versions. Node.js, Bun, pnpm and Corepack have a check of their own, [every day](#nodejs-bun-pnpm-and-corepack).

A release is published only if every platform's builds passed, Windows included, and `scripts/manifest.py` refuses one that lacks the Windows build of a PHP version, nginx, Caddy or Mailpit. When a build fails, `runtime-latest` stays as it was, and "Re-run failed jobs" tries again; so does the next Monday's check, as long as an upstream version is newer than `runtime-latest`'s. A catalog extension without a Windows DLL does not hold a release back.

## Licenses

The [MIT license](LICENSE) covers only the build scripts, workflows and docs in this repository.

- **Devid:** `devid` and the desktop app are under the [GNU AGPL v3](https://github.com/hadziqmtqn/devid/blob/main/LICENSE). The source of each `devid-v<version>` release is the `v<version>` tag in [`hadziqmtqn/devid`](https://github.com/hadziqmtqn/devid).
- **Everything else:** each archive carries the licenses of everything compiled into it in `LICENSES/`. This includes PHP (PHP License 3.01), OpenSSL (Apache-2.0), ICU, libxml2, libpq, nginx (BSD-2-Clause), PCRE2 (BSD-3-Clause), Mailpit (MIT) and the other bundled libraries.
- **Databases:** MySQL Community Server is under the GPL v2 (with Oracle's FOSS exception), MariaDB Server under the GPL v2, PostgreSQL under the PostgreSQL License, MongoDB Community Server under the SSPL v1, mongosh under Apache-2.0 and Valkey under the BSD-3-Clause license. Of what is built into MariaDB on macOS, wolfSSL is under the GPL with an exception for MariaDB, GnuTLS and libtasn1 under the LGPL v2.1, nettle and GMP under the LGPL v3 or GPL v2, PCRE2 under the BSD license and fmt under the MIT license; `BUILDINFO` names every source with its SHA-256, and each release carries them. libaio and libnuma, bundled with MySQL on Linux, and libxcrypt, bundled with MariaDB on Linux, are under the LGPL v2.1, ncurses under the MIT (X11) license, and OpenSSL, bundled with MongoDB on Linux, under Apache-2.0. MSYS2's runtime, bundled with Valkey on Windows, is under the LGPL v3 with an exception for programs that link it, and MSYS2 publishes [its source](https://repo.msys2.org/msys/sources/). Each archive's `LICENSES/` has the texts.
- **Node.js, Bun, pnpm and Corepack** are not distributed here. Devid will get them from their makers, under their own licenses.
