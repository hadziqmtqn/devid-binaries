#!/usr/bin/env python3
"""Phase 20 K1: does MariaDB run the way Devid runs MySQL? Every check is a line; none stops the rest.

  python spike/mariadb/behavior.py <mariadb archive> [--quick]

It uses the statements and options of Devid's crates/daemon/src/db.rs, Devid's own PHP 8.5 and
MySQL 8.4 (runtime-latest and db-latest), and a new Laravel app. --quick leaves those three out.
"""
import concurrent.futures as cf, hashlib, json, os, pathlib, platform, random, re, shutil, signal, socket, subprocess, sys, tarfile, tempfile, threading, time, urllib.request

WIN, MAC = os.name == "nt", sys.platform == "darwin"
EXE = ".exe" if WIN else ""
ARCHIVE, QUICK = pathlib.Path(sys.argv[1]).resolve(), "--quick" in sys.argv
WHERE = f"{ARCHIVE.name.removesuffix('.tar.gz')} on {platform.system()} {platform.machine()}"
T = pathlib.Path(tempfile.mkdtemp(prefix="mdb", dir=None if WIN else "/tmp")).resolve()
BAD, INFO, LOCK = [], [], threading.Lock()
NOWIN = {"creationflags": subprocess.CREATE_NO_WINDOW} if WIN else {}


def say(t):
    with LOCK:
        print(t, flush=True)


def check(name, ok, detail=""):
    detail = str(detail).strip()
    say(f"{'ok  ' if ok else 'BAD '} {name}{': ' + detail if detail else ''}")
    if not ok:
        BAD.append(f"{name}: {detail[:400]}")
    return ok


def info(name, value):
    say(f"info {name}: {value}")
    INFO.append((name, str(value)))


def run(cmd, stdin=None, timeout=180, **kw):
    try:
        r = subprocess.run([str(c) for c in cmd], input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, **NOWIN, **kw)
        return r.returncode, r.stdout, r.stderr
    except subprocess.TimeoutExpired as e:
        return 124, str(e.stdout or ""), f"timed out after {timeout} s"


def fetch(url, sha, dest):
    subprocess.run(["curl", "-fsSL", "--retry", "5", "--retry-delay", "3", "-o", str(dest), url], check=True)
    got = hashlib.sha256(dest.read_bytes()).hexdigest()
    if sha and got != sha:
        sys.exit(f"{url}: SHA-256 {got}, not {sha}")


def unpack(archive, to):
    to.mkdir(parents=True)
    with tarfile.open(archive) as t:
        t.extractall(to, filter="data")
    return to


def port():
    while True:
        p = random.randint(20000, 39999)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                pass


def memory(pid):
    if MAC:
        out = run(["footprint", str(pid)])[1]
        m = re.search(r"Footprint:\s+([\d.]+) (KB|MB|GB)", out)
        rss = int(run(["ps", "-o", "rss=", "-p", str(pid)])[1] or 0) // 1024
        return f"{m[1]} {m[2]} footprint, {rss} MB RSS" if m else f"no footprint: {out[:200]}"
    if WIN:
        out = run(["powershell", "-NoProfile", "-Command", f"$p=Get-CimInstance Win32_Process -Filter 'ParentProcessId={pid} AND Name=\"mysqld.exe\"'; $i=if ($p) {{$p.ProcessId}} else {{{pid}}}; $p=Get-Process -Id $i; [int]($p.PrivateMemorySize64/1MB); [int]($p.WorkingSet64/1MB)"])[1].split()
        return f"{out[0]} MB private, {out[1]} MB working set" if len(out) == 2 else str(out)
    text = pathlib.Path(f"/proc/{pid}/smaps_rollup").read_text()
    kb = {k: int(v) // 1024 for k, v in re.findall(r"^(\w+):\s+(\d+) kB", text, re.M)}
    return f"{kb['Pss']} MB PSS ({kb['Pss_Anon']} MB of it anonymous), {kb['Rss']} MB RSS"


class Server:
    """One data folder. engine is mariadb or mysql."""
    def __init__(self, root, name, engine="mariadb"):
        self.root, self.name, self.engine = root, name, engine
        self.data, self.log, self.sock, self.port, self.proc = T / "d" / name, T / f"{name}.log", T / f"{name}.sock", port(), None
        # A folder for temporary files of its own: a MariaDB that starts deletes every #sql* file in it.
        self.tmp = T / "t" / name
        self.tmp.mkdir(parents=True)

    def bin(self, prog):
        names = {"server": ("mariadbd", "mysqld"), "client": ("mariadb", "mysql"), "admin": ("mariadb-admin", "mysqladmin"), "dump": ("mariadb-dump", "mysqldump")}
        return self.root / "bin" / (names[prog][self.engine == "mysql"] + EXE)

    def init(self, *extra, plain=False):
        self.data.parent.mkdir(exist_ok=True)
        t = time.monotonic()
        if self.engine == "mysql":
            r = run([self.bin("server"), "--no-defaults", "--initialize-insecure", f"--basedir={self.root}", f"--datadir={self.data}", f"--log-error={self.log}"])
        elif WIN:
            r = run([self.root / "bin/mariadb-install-db.exe", f"--datadir={self.data}", *extra], env={**os.environ, "TMP": str(self.tmp), "TEMP": str(self.tmp)})
        else:
            script = self.root / "scripts/mariadb-install-db"
            args = [] if plain else ["--auth-root-authentication-method=normal", "--skip-test-db"]
            r = run([script, "--no-defaults", f"--basedir={self.root}", f"--datadir={self.data}", f"--tmpdir={self.tmp}", *args, *extra], cwd=T)
        self.took = time.monotonic() - t
        return r

    def devid(self):
        """Devid's options (db.rs, spec), without --mysqlx=OFF for MariaDB."""
        own = ["--mysqlx=OFF"] if self.engine == "mysql" else [f"--ssl-cert={CERT}", f"--ssl-key={KEY}"]
        return ["--bind-address=127.0.0.1", "--skip-log-bin", "--performance-schema=OFF", *own]

    def start(self, *args):
        base = [self.bin("server"), "--no-defaults", f"--basedir={self.root}", f"--datadir={self.data}", f"--port={self.port}", f"--socket={self.sock}",
                f"--log-error={self.log}", f"--pid-file={T / (self.name + '.pid')}", f"--tmpdir={self.tmp}", *args]
        t = time.monotonic()
        self.proc = subprocess.Popen([str(b) for b in base], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **NOWIN)
        while time.monotonic() - t < 60:
            if self.proc.poll() is not None:
                break
            with socket.socket() as s:
                s.settimeout(1)
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    self.ready = time.monotonic() - t
                    return True
            time.sleep(0.05)
        return False

    def tail(self, n=25):
        return "\n".join(self.log.read_text(errors="replace").splitlines()[-n:]) if self.log.exists() else "no log"

    def target(self, tcp=False):
        return ["--host=127.0.0.1", f"--port={self.port}"] if WIN or tcp else ["--host=localhost", f"--socket={self.sock}"]

    def sql(self, text, user=None, password=None, db="", tcp=False, prog=None, opts=("--batch", "--skip-column-names")):
        """As Devid does: root without a password, or an account through an option file."""
        if user is None:
            auth = ["--no-defaults", "-uroot"]
        else:
            cnf = T / f"{self.name}-{threading.get_ident()}.cnf"
            cnf.write_text(f"[client]\nuser={user}\npassword={password}\n")
            auth = [f"--defaults-file={cnf}"]
        return run([prog or self.bin("client"), *auth, *self.target(tcp), *opts, *([db] if db else [])], text)

    def val(self, text, **kw):
        rc, out, err = self.sql(text, **kw)
        return out.strip() if rc == 0 else f"ERROR {err.strip()}"

    def stop(self, how="signal", wait=60):
        t = time.monotonic()
        if how == "admin" or (WIN and how == "signal"):
            run([self.bin("admin"), "--no-defaults", "-uroot", *self.target(), "shutdown"])
        elif how == "event":
            import ctypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenEventW.restype = ctypes.c_void_p
            h = k.OpenEventW(2, False, f"MySQLShutdown{self.proc.pid}")
            if not h or not k.SetEvent(ctypes.c_void_p(h)):
                say(f"event: Windows error {ctypes.get_last_error()}")
        elif how == "kill":
            self.proc.kill()
        else:
            self.proc.send_signal(signal.SIGTERM)
        try:
            self.proc.wait(wait)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
            return False, float(wait)
        took = time.monotonic() - t
        return how == "kill" or (self.proc.returncode == 0 and "Shutdown complete" in self.tail(6)), took


# Without a certificate MariaDB makes an RSA key of 4096 bits at every start: start_times(). This is one
# as Devid's ca.rs makes them. wolfSSL refuses an EC key that spells its curve out.
CERT, KEY = T / "server.crt", T / "server.key"
for cmd in (["ecparam", "-name", "prime256v1", "-genkey", "-noout", "-param_enc", "named_curve", "-out", KEY],
            ["req", "-x509", "-new", "-key", KEY, "-out", CERT, "-days", "3650", "-subj", "/CN=devid"]):
    rc, out, err = run(["openssl", *cmd])
    if rc:
        sys.exit(f"openssl {cmd[0]}: {err}")


def part(fn):
    try:
        return fn()
    except Exception as e:
        import traceback
        check(fn.__name__, False, "".join(traceback.format_exception(e))[-1500:])


ROOT = unpack(ARCHIVE, T / "db" / "mariadb")
print(f"== {WHERE}: Python {platform.python_version()}, {T}")


def setup_variants():
    """mariadb-install-db as Devid would call it, with its own defaults, and with spaces in the path."""
    d = Server(ROOT, "plain")
    rc, out, err = d.init(plain=True)
    if check("install-db with its own defaults", rc == 0, f"{d.took:.1f} s {err[-300:]}") and d.start():
        if WIN:
            info("its defaults: accounts", d.val("SELECT User, Host, plugin FROM mysql.user;").replace("\n", " | "))
        else:
            me = run([d.bin("client"), "--no-defaults", f"--socket={d.sock}", "-N", "-B", "-e", "SELECT User, Host, plugin, authentication_string FROM mysql.user; SHOW DATABASES;"])
            info("its defaults: accounts and databases", (me[1] or me[2]).replace("\t", " ").replace("\n", " | "))
            check("its defaults: root without a password is refused", "ERROR" in d.val("SELECT 1;"), d.val("SELECT 1;"))
        d.stop("kill")
    spaced = unpack(ARCHIVE, T / "with space" / "maria db")
    s = Server(spaced, "spaced")
    s.data = T / "with space" / "data dir"
    rc, out, err = s.init()
    if not WIN:
        info("mariadb-install-db, the shell script, in folders with a space", "works" if rc == 0 else "fails: " + (out + err).strip().splitlines()[0])
        return
    check("install-db in folders with a space", rc == 0, (out + err)[-500:] if rc else f"{s.took:.1f} s")
    if rc == 0:
        check("a server in folders with a space", s.start(*s.devid()), s.tail(5) if not getattr(s, "ready", 0) else "")
        s.stop("kill")


def bootstrap():
    """The other way to set up: mariadbd --bootstrap with MariaDB's own SQL files, as mariadb-install-db
    runs it, but the same on every system: no shell script, no test database, and no root account for
    the computer's name. In folders with a space, too."""
    s = Server(ROOT, "boot")
    s.root = unpack(ARCHIVE, T / "boot space" / "maria db")
    s.data = T / "boot space" / "data dir"
    s.data.mkdir()
    share = s.root / "share"
    files = ["mariadb_system_tables", "mariadb_performance_tables", "mariadb_system_tables_data", "fill_help_tables", "maria_add_gis_sp_bootstrap", "mariadb_sys_schema"]
    gone = [f for f in files if not (share / f"{f}.sql").exists()]
    if not check("MariaDB's setup SQL is in share/", not gone, " ".join(gone)):
        return
    text = "create database if not exists mysql;\nuse mysql;\nSET @auth_root_socket=NULL;\n" + "".join((share / f"{f}.sql").read_text(encoding="utf-8") + "\n" for f in files)
    text = "".join(l for l in text.splitlines(True) if "@current_hostname" not in l) + "-- end."
    t = time.monotonic()
    rc, out, err = run([s.bin("server"), "--no-defaults", "--bootstrap", f"--basedir={s.root}", f"--datadir={s.data}", f"--lc-messages-dir={share}", f"--tmpdir={s.tmp}", "--log-warnings=0",
                        "--enforce-storage-engine=", "--max-allowed-packet=8M", "--net-buffer-length=16K"], text)
    if not check("setup by mariadbd --bootstrap, in folders with a space", rc == 0, f"{time.monotonic() - t:.1f} s {(out + err)[-700:] if rc else err[:300]}"):
        return
    if check("its server starts", s.start(*s.devid()), s.tail(8) if s.proc.poll() is not None else f"{s.ready:.2f} s"):
        users = s.val("SELECT CONCAT(User, '@', Host) FROM mysql.user;").split()
        check("it has root for this computer only and no test database", sorted(users) == ["mariadb.sys@localhost", "root@127.0.0.1", "root@::1", "root@localhost"] and "test" not in s.val("SHOW DATABASES;").split(), " ".join(users))
        tables = "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA IN ('mysql', 'sys');"
        info("tables in mysql and sys, by bootstrap", s.val(tables))
        rc, out, err = run([s.root / "bin" / f"mariadb-upgrade{EXE}", "--no-defaults", "-uroot", "--check-if-upgrade-is-needed", *s.target()])
        info("mariadb-upgrade --check-if-upgrade-is-needed after bootstrap", f"exit {rc} {(out + err).strip()[-200:]}")
        ok, took = s.stop("admin")
        check("its server stops cleanly", ok, f"{took:.2f} s")


def early_stop(rounds=30):
    """SIGTERM as soon as the port answers, against SIGTERM once a client has signed in."""
    if WIN:
        return
    for i, when in enumerate(("the port answers", "a client got an answer")):
        s = Server(ROOT, f"early{i}")
        rc, out, err = s.init()
        if rc:
            return check("early stop: install-db", False, out + err)
        hung, first = 0, ""
        for _ in range(rounds):
            if not s.start(*s.devid()):
                return check(f"early stop, {when}: starts", False, s.tail())
            if when.startswith("a client"):
                while run([s.bin("admin"), "--no-defaults", "-uroot", *s.target(), "ping"])[0] != 0:
                    time.sleep(0.02)
            ok, took = s.stop("signal", 5)
            if not ok:
                hung += 1
                first = first or f"exit {s.proc.returncode} after {took:.1f} s; the log ends: " + " / ".join(l[20:] for l in s.tail(3).splitlines())
        info(f"SIGTERM as soon as {when}", f"{hung} of {rounds} did not stop cleanly within 5 s. {first}")


def start_times(rounds=6):
    """From the start to a client's first answer, with nothing else running."""
    s = Server(ROOT, "times")
    rc, out, err = s.init()
    if not check("start times: install-db", rc == 0, (out + err)[-300:] if rc else ""):
        return
    for name, args in (("the server's own certificate", ["--bind-address=127.0.0.1"]), ("a ready certificate", s.devid())):
        took = []
        for _ in range(rounds):
            t = time.monotonic()
            if not s.start(*args):
                return check(f"start times, {name}", False, s.tail())
            while run([s.bin("admin"), "--no-defaults", "-uroot", *s.target(), "ping"])[0] != 0:
                time.sleep(0.02)
            took.append(time.monotonic() - t)
            s.stop("admin")
        info(f"start to first answer, {name}", f"median {sorted(took)[rounds // 2]:.2f} s ({' '.join(f'{x:.2f}' for x in took)})")


def shared_tmpdir():
    """What a starting server does to the temporary tables of another one with the same tmpdir."""
    a, b = Server(ROOT, "tmpa"), Server(ROOT, "tmpb")
    b.tmp = a.tmp
    a.init(); b.init()
    if not check("two servers for the tmpdir question", a.start(*a.devid())):
        return
    for second in (False, True):   # the first round is the control
        client = subprocess.Popen([str(a.bin("client")), "--no-defaults", "-uroot", *a.target(), "-N", "--unbuffered", "--force"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, **NOWIN)
        client.stdin.write("CREATE TEMPORARY TABLE mysql.tt (i INT) ENGINE=Aria;\nINSERT INTO mysql.tt VALUES (1);\nSELECT 'made';\n"); client.stdin.flush()
        while (line := client.stdout.readline()) and line.strip() != "made":
            pass
        files = lambda: sorted(p.name for p in a.tmp.iterdir() if p.name.startswith("#sql"))
        before = files()
        if second:
            b.start(*b.devid())
        after = files()
        client.stdin.write("SELECT COUNT(*) FROM mysql.tt;\nDROP TEMPORARY TABLE mysql.tt;\nSELECT 'dropped';\n"); client.stdin.close()
        said = " / ".join(l for l in client.stdout.read().splitlines() if l and not l.startswith("---"))
        info("a second server started with the same tmpdir" if second else "the same without a second server", f"temporary files before: {len(before)}, after: {len(after)}; the client then: {said[:200]!r}")
    a.stop("kill"); b.stop("kill")


def memory_at_idle(mysql_root):
    """Fresh servers side by side, each idle for 25 s: they share nothing but the clock."""
    runs = {"defaults": [], "Devid's settings": None, "Devid's settings, 64 MB pool": ["--innodb-buffer-pool-size=64M"]}
    servers = {}
    def one(label, extra):
        s = Server(ROOT, "mem" + str(len(label)))
        s.init()
        if s.start(*([] if extra == [] else [*s.devid(), *(extra or [])])):
            servers["MariaDB, " + label] = s
    def my():
        s = Server(mysql_root.result(), "memmysql", "mysql")
        s.init()
        if s.start(*s.devid()):
            servers["MySQL 8.4, Devid's settings"] = s
    with cf.ThreadPoolExecutor() as ex:
        list(ex.map(lambda kv: one(*kv), runs.items()))
        if mysql_root:
            ex.submit(my).result()
    time.sleep(25)
    for label, s in servers.items():
        info(f"memory at idle, {label}", memory(s.proc.pid))
        s.stop("kill")
    size = sum(f.stat().st_size for f in servers["MariaDB, Devid's settings"].data.rglob("*") if f.is_file()) >> 20
    info("a new data folder", f"{size} MB")


def main_server(m, first, app, php, mysql_root):
    rc, out, err = first
    if not check("install-db as Devid would call it", rc == 0, f"{m.took:.1f} s; {(out + err)[-700:] if rc else ''}"):
        return
    say("install-db said: " + (out + err).strip().replace("\n", " / ")[:900])
    info("the data folder holds", " ".join(sorted(p.name for p in m.data.iterdir())))
    check("the data folder has mysql/", (m.data / "mysql").is_dir())
    rc, out, err = run([m.bin("server"), "--no-defaults", "--mysqlx=OFF", f"--datadir={T}", "--verbose", "--help"])
    check("--mysqlx=OFF is refused, as the plan says", rc != 0 or "unknown" in (out + err), (err or out)[-160:])
    if not check("starts with Devid's settings", m.start(*m.devid()), m.tail() if m.proc.poll() is not None else f"{m.ready:.2f} s"):
        return
    for v in ("version", "version_ssl_library", "have_ssl", "performance_schema", "log_bin", "bind_address", "character_set_server", "collation_server",
              "sql_mode", "innodb_buffer_pool_size", "max_connections", "tls_version", "plugin_dir", "lower_case_table_names"):
        info(f"@@{v}", m.val(f"SELECT @@{v};"))
    info("accounts", m.val("SELECT User, Host, plugin, authentication_string FROM mysql.user;").replace("\t", " ").replace("\n", " | "))
    dbs = m.val("SHOW DATABASES;").split()
    check("no test database" if not WIN else "a test database, since the Windows program has no --skip-test-db", ("test" in dbs) == WIN, " ".join(dbs))
    info("tables in mysql and sys, by install-db", m.val("SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA IN ('mysql', 'sys');"))
    info("engines", m.val("SELECT GROUP_CONCAT(ENGINE) FROM information_schema.ENGINES;"))

    # Devid's own account, then the account actions of db.rs.
    rc, out, err = m.sql("CREATE USER IF NOT EXISTS 'devid'@'localhost' IDENTIFIED BY 'dev1dPw';\nGRANT ALL ON *.* TO 'devid'@'localhost' WITH GRANT OPTION;\n")
    check("Devid's own account is made as root", rc == 0, err)
    info("what a client prints for root over TCP", repr(m.sql("SELECT 1;", tcp=True)[2]))
    dv = lambda q, **kw: m.val(q, user="devid", password="dev1dPw", **kw)
    for tcp in (False, True):
        check(f"devid signs in {'over 127.0.0.1' if tcp else 'through the socket (127.0.0.1 on Windows)'}", dv("SELECT CURRENT_USER();", tcp=tcp) == "devid@localhost", dv("SELECT CURRENT_USER();", tcp=tcp))
    info("TLS between client and server", dv("SHOW STATUS LIKE 'Ssl_cipher';", tcp=True))
    listed = dv("SELECT User FROM mysql.user WHERE User NOT IN ('devid', '') AND User NOT LIKE 'mysql.%' ORDER BY User;").split()
    check("Devid's account list shows mariadb.sys, so it must be left out", "mariadb.sys" in listed, " ".join(listed))
    prefix = "`ana\\_b\\_%`"
    add = ("CREATE DATABASE IF NOT EXISTS `ana_db`;\nCREATE USER 'ana_b'@'%' IDENTIFIED BY 'first1';\nGRANT ALL ON `ana_db`.* TO 'ana_b'@'%';\n"
           f"GRANT ALL ON {prefix}.* TO 'ana_b'@'%';\n")
    check("add an account that may create databases", "ERROR" not in dv(add), dv("SHOW GRANTS FOR 'ana_b'@'%';"))
    ana = lambda q, pw="first1", **kw: m.val(q, user="ana_b", password=pw, **kw)
    check("the account uses its database over TCP", ana("CREATE TABLE t (i INT); INSERT INTO t VALUES (7); SELECT i FROM t;", db="ana_db", tcp=True) == "7")
    check("a wrong password is refused", "1045" in ana("SELECT 1;", "wrong", tcp=True), ana("SELECT 1;", "wrong", tcp=True))
    check("no password is refused", "1045" in ana("SELECT 1;", "", tcp=True))
    check("it makes ana_b_tenant", "ERROR" not in ana("CREATE DATABASE ana_b_tenant; DROP DATABASE ana_b_tenant; CREATE DATABASE ana_b_two;"))
    for other in ("anaXb_tenant", "ana_bXtenant", "other"):
        check(f"it may not make {other}", "1044" in ana(f"CREATE DATABASE {other};"))
    can = lambda: dv("SELECT COUNT(*) FROM mysql.db WHERE User = 'ana_b' AND Db = 'ana\\\\_b\\\\_%' AND Create_priv = 'Y';")
    check("Devid's question whether it may create databases", can() == "1", can())
    r = dv(f"REVOKE IF EXISTS ALL ON {prefix}.* FROM 'ana_b'@'%';")
    check("REVOKE IF EXISTS is refused, as the plan says", "1064" in r, r)
    r = dv(f"REVOKE ALL ON {prefix}.* FROM 'ana_b'@'%';")
    check("REVOKE ALL takes the right away", "ERROR" not in r and can() == "0" and "1044" in ana("CREATE DATABASE ana_b_three;"), r)
    r = dv(f"REVOKE ALL ON {prefix}.* FROM 'ana_b'@'%';")
    check("REVOKE ALL without the grant is an error, so Devid asks first", "1141" in r, r)
    check("the account keeps its own database", ana("SELECT i FROM t;", db="ana_db") == "7")
    hosts = dv("SELECT Host FROM mysql.user WHERE User = 'ana_b';")
    check("a new password", hosts == "%" and "ERROR" not in dv("ALTER USER 'ana_b'@'%' IDENTIFIED BY 'second2';") and ana("SELECT 1;", "second2", tcp=True) == "1")
    check("the old password is refused", "1045" in ana("SELECT 1;", tcp=True))
    roots = dv("SELECT Host FROM mysql.user WHERE User = 'root';").split()
    r = dv("ALTER USER " + ", ".join(f"'root'@'{h}' IDENTIFIED BY 'r00t'" for h in roots) + ";")
    check(f"root gets a password on its {len(roots)} hosts ({' '.join(roots)}) at once", "ERROR" not in r and "1045" in m.val("SELECT 1;"), r)
    dv("ALTER USER " + ", ".join(f"'root'@'{h}' IDENTIFIED BY ''" for h in roots) + ";")
    check("and back to none", m.val("SELECT 1;") == "1", m.val("SELECT 1;"))
    check("remove the account; its data stays", "ERROR" not in dv("DROP USER 'ana_b'@'%';") and dv("SELECT i FROM ana_db.t;") == "7" and "1045" in ana("SELECT 1;", "second2", tcp=True))

    # Kill it with writes behind it, then start on the same folder.
    dv("CREATE TABLE ana_db.k (i INT PRIMARY KEY) ENGINE=InnoDB; INSERT INTO ana_db.k SELECT seq FROM seq_1_to_20000;", db="ana_db")
    m.stop("kill")
    ok = m.start(*m.devid())
    n = dv("SELECT COUNT(*) FROM ana_db.k;") if ok else m.tail()
    check("starts after a kill with its data", n == "20000", f"{m.ready:.2f} s, {n} rows" if ok else n)
    say("log after the kill: " + " / ".join(l for l in m.log.read_text(errors="replace").splitlines() if re.search("recover|crash", l, re.I))[:600])
    for how in (("event", "admin") if WIN else ("admin", "signal")):
        dv("SELECT 1;")   # a SIGTERM before the first sign-in can hang the server: early_stop()
        ok, took = m.stop(how)
        check(f"clean stop by {how}", ok, f"{took:.2f} s, exit {m.proc.returncode}" + ("" if ok else "\n" + m.tail()))
        if not check("starts again", m.start(*m.devid()), m.tail(8) if m.proc.poll() is not None else f"{m.ready:.2f} s"):
            return
    if not app:
        m.stop()
        return

    # PHP, Laravel and the move from MySQL.
    php, app = php.result(), app.result()
    dv("CREATE DATABASE shop; CREATE USER 'shop'@'%' IDENTIFIED BY 's3cret'; GRANT ALL ON `shop`.* TO 'shop'@'%';")
    pdo = ("$p = new PDO($argv[1], 'shop', 's3cret'); $p->exec('CREATE TEMPORARY TABLE x (i INT, j JSON)'); $s = $p->prepare('INSERT INTO x VALUES (?, ?)');"
           "$s->execute([5, '{\"a\":1}']); echo $p->query('SELECT CONCAT(i, JSON_VALUE(j, \"$.a\")) FROM x')->fetchColumn(), ' ', $p->getAttribute(PDO::ATTR_SERVER_VERSION);")
    for dsn in [f"mysql:host=127.0.0.1;port={m.port};dbname=shop", *([] if WIN else [f"mysql:unix_socket={m.sock};dbname=shop"])]:
        rc, out, err = php("-r", pdo, "--", dsn)
        check(f"pdo_mysql through {dsn.split(';')[0][6:].split('=')[0]}", out.startswith("51 "), out + err)
    rc, out, err = php("-r", "try { new PDO($argv[1], 'shop', 'no'); echo 'in'; } catch (PDOException $e) { echo $e->getCode(); }", "--", f"mysql:host=127.0.0.1;port={m.port}")
    check("pdo_mysql with a wrong password", out == "1045", out + err)

    def env(conn, p, user, password, db):
        text = re.sub(r"^#? ?DB_.*\n", "", (app / ".env").read_text(), flags=re.M)
        (app / ".env").write_text(text + f"\nDB_CONNECTION={conn}\nDB_HOST=127.0.0.1\nDB_PORT={p}\nDB_DATABASE={db}\nDB_USERNAME={user}\nDB_PASSWORD={password}\n")
    users = "require 'vendor/autoload.php'; $a = require 'bootstrap/app.php'; $a->make(Illuminate\\Contracts\\Console\\Kernel::class)->bootstrap(); "
    for conn in ("mariadb", "mysql"):
        env(conn, m.port, "shop", "s3cret", "shop")
        rc, out, err = php("artisan", "migrate:fresh", "--force", cwd=app)
        check(f"artisan migrate:fresh with DB_CONNECTION={conn}", rc == 0, (out + err)[-500:] if rc else f"{out.count('DONE')} steps done")
        rc, out, err = php("-r", users + "App\\Models\\User::factory(3)->create(); echo App\\Models\\User::where('email', 'like', '%@%')->count(), ' ', DB::connection()->getDriverName();", cwd=app)
        check(f"Eloquent with DB_CONNECTION={conn}", out.startswith("3 "), (out + err)[-300:])
    env("mariadb", m.port, "shop", "s3cret", "shop")
    path = {**os.environ, "PATH": str(ROOT / "bin") + os.pathsep + os.environ["PATH"]}
    rc, out, err = php("artisan", "schema:dump", cwd=app, env=path)
    check("artisan schema:dump with mariadb-dump in PATH", rc == 0, (out + err)[-400:] if rc else "")
    shutil.rmtree(app / "database/schema", ignore_errors=True)
    info("memory after the Laravel checks, MariaDB", memory(m.proc.pid))

    y = Server(mysql_root.result(), "mysql84", "mysql")
    y.init()
    if not check("MySQL 8.4 to move from", y.start(*y.devid()), y.tail(8) if y.proc.poll() is not None else y.val("SELECT VERSION();")):
        return
    y.sql("CREATE DATABASE shop; CREATE USER 'shop'@'%' IDENTIFIED BY 's3cret'; GRANT ALL ON `shop`.* TO 'shop'@'%';")
    env("mysql", y.port, "shop", "s3cret", "shop")
    rc, out, err = php("artisan", "migrate:fresh", "--force", cwd=app)
    php("-r", users + "App\\Models\\User::factory(25)->create();", cwd=app)
    def move(label, db, target):
        rc, dump, err = run([y.bin("dump"), "--no-defaults", "-uroot", *y.target(True), db])
        say(f"{label}: mysqldump {len(dump)} bytes {err.strip()}; collations {sorted(set(re.findall(r'utf8mb4_[0-9a-z_]+', dump)))}")
        dv(f"DROP DATABASE IF EXISTS {target}; CREATE DATABASE {target};")
        rc, out, err = m.sql(dump, user="devid", password="dev1dPw", db=target)
        return rc == 0, err, dump
    ok, err, dump = move("Laravel", "shop", "moved")
    n = dv("SELECT COUNT(*) FROM moved.users;")
    check("a mysqldump of a Laravel database from MySQL 8.4 loads", ok and n == "25", err or f"{n} users")
    same = all(sorted(y.val(f"SELECT * FROM shop.{t};").splitlines()) == sorted(dv(f"SELECT * FROM moved.{t};").splitlines()) for t in ("users", "migrations"))
    check("its rows are the same", same)
    env("mariadb", m.port, "devid", "dev1dPw", "moved")
    rc, out, err = php("artisan", "migrate", "--force", cwd=app)
    check("artisan sees nothing left to migrate", "Nothing to migrate" in out, (out + err)[-300:])
    y.sql("CREATE DATABASE own; USE own; CREATE TABLE a (id INT AUTO_INCREMENT PRIMARY KEY, name VARCHAR(50), UNIQUE (name)); INSERT INTO a (name) VALUES ('Ünïcode'), ('b');"
          "CREATE TABLE j (id INT PRIMARY KEY, doc JSON, n INT GENERATED ALWAYS AS (doc->>'$.n') STORED); INSERT INTO j (id, doc) VALUES (1, '{\"n\": 4, \"s\": [1, 2]}');"
          "CREATE TABLE d (id BINARY(16) DEFAULT (UUID_TO_BIN(UUID())) PRIMARY KEY, x INT);"
          "CREATE VIEW v AS SELECT name FROM a; CREATE TABLE i (id INT, KEY (id DESC), KEY k2 (id) INVISIBLE);")
    ok, err, dump = move("MySQL's own collation", "own", "own")
    check("info only: a database with MySQL 8's default collation, JSON, a view and an invisible index", True, "loads" if ok else err)
    for t in ("a", "j", "d", "i", "v"):
        y.sql(f"CREATE DATABASE IF NOT EXISTS one_{t}")
        rc, dump, _ = run([y.bin("dump"), "--no-defaults", "-uroot", *y.target(True), "own", t])
        dv(f"DROP DATABASE IF EXISTS one; CREATE DATABASE one; CREATE TABLE one.a (name VARCHAR(50));")
        rc, out, err = m.sql(dump, user="devid", password="dev1dPw", db="one")
        info(f"MySQL table {t} alone", ("loads: " + dv(f"SHOW CREATE TABLE one.{t};").replace("\\n", " ")[:420]) if rc == 0 else err.strip()[-300:])
    rc, out, err = run([m.bin("dump"), f"--defaults-file={T / ('main-' + str(threading.get_ident()) + '.cnf')}", *m.target(True), "moved"])
    y.sql("CREATE DATABASE back;")
    r2 = run([y.bin("client"), "--no-defaults", "-uroot", *y.target(True), "back"], out)
    info("back to MySQL 8.4 with mariadb-dump", "loads" if r2[0] == 0 else (err + r2[2]).strip()[-300:])
    y.sql("CREATE USER 'sha'@'%' IDENTIFIED BY 'shapw';")
    info("the mariadb client on MySQL 8.4 (caching_sha2_password)", y.val("SELECT CURRENT_USER();", user="sha", password="shapw", tcp=True, prog=m.bin("client")))
    info("the same with --plugin-dir", y.val("SELECT CURRENT_USER();", user="sha", password="shapw", tcp=True, prog=m.bin("client"), opts=("-N", f"--plugin-dir={ROOT / 'lib/plugin'}")))
    info("the mysql client of MySQL 8.4 on MariaDB", m.val("SELECT CURRENT_USER();", user="shop", password="s3cret", tcp=True, prog=y.bin("client")))
    y.stop("kill")
    ok, took = m.stop()
    check("clean stop at the end", ok, f"{took:.2f} s")


def get_php():
    m = json.load(urllib.request.urlopen("https://github.com/hadziqmtqn/devid-binaries/releases/download/runtime-latest/manifest.json"))
    a = m["php"]["8.5"]["arch"]["windows-x86_64" if WIN else platform.machine() if MAC else "linux-x86_64"]
    fetch(a["url"], a["sha256"], T / "php.tgz")
    root = unpack(T / "php.tgz", T / "php")
    ini = T / "ini"; ini.mkdir()
    lines = ["memory_limit=512M"]
    if WIN:
        lines += [f'extension_dir="{root / "ext"}"'] + [f"extension={e}" for e in ("openssl", "curl", "mbstring", "fileinfo", "pdo_mysql", "pdo_sqlite", "mysqli", "zip", "intl", "sodium")
                                                        if (root / "ext" / f"php_{e}.dll").exists()]
    (ini / "php.ini").write_text("\n".join(lines) + "\n")
    exe = root / ("php.exe" if WIN else "php")
    def php(*args, cwd=None, env=None):
        return run([exe, *args], cwd=cwd, env={**(env or os.environ), "PHPRC": str(ini), "COMPOSER_NO_INTERACTION": "1"}, timeout=400)
    say("PHP: " + php("-v")[1].splitlines()[0])
    return php


def get_app(php):
    sha = urllib.request.urlopen("https://getcomposer.org/download/latest-stable/composer.phar.sha256sum").read().decode().split()[0]
    fetch("https://getcomposer.org/download/latest-stable/composer.phar", sha, T / "composer.phar")
    t = time.monotonic()
    rc, out, err = php.result()(T / "composer.phar", "create-project", "laravel/laravel", T / "app", "--prefer-dist", "--no-progress", cwd=T)
    check("a new Laravel app", rc == 0, (out + err)[-800:] if rc else f"{time.monotonic() - t:.0f} s, " + (re.search(r"laravel/framework \((\S+)\)", out + err) or ["", "?"])[1])
    return T / "app"


def get_mysql():
    m = json.load(urllib.request.urlopen("https://github.com/hadziqmtqn/devid-binaries/releases/download/db-latest/manifest.json"))
    a = m["mysql"]["8.4"]["arch"]["windows-x86_64" if WIN else platform.machine() if MAC else "linux-x86_64"]
    fetch(a["url"], a["sha256"], T / "mysql.tgz")
    return unpack(T / "mysql.tgz", T / "db" / "mysql")


main = Server(ROOT, "main")
first = main.init()
part(bootstrap)   # alone, for its time
part(start_times)
try:
    with cf.ThreadPoolExecutor(8) as ex:
        php = app = mysql_root = None
        if not QUICK:
            php, mysql_root = ex.submit(get_php), ex.submit(get_mysql)
            app = ex.submit(get_app, php)
        jobs = [ex.submit(part, f) for f in (setup_variants, shared_tmpdir, early_stop, lambda: main_server(main, first, app, php, mysql_root), lambda: memory_at_idle(mysql_root))]
        cf.wait(jobs)
finally:
    if BAD and (T / "main.log").exists():
        print("== the end of the server's log\n" + "\n".join((T / "main.log").read_text(errors="replace").splitlines()[-30:]))
summary = [f"## {WHERE}", "", *[f"- **BAD** {b}" for b in BAD], *[f"- {k}: `{v[:300]}`" for k, v in INFO], ""]
if os.environ.get("GITHUB_STEP_SUMMARY"):
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
        f.write("\n".join(summary))
print(f"== {WHERE}: {len(BAD)} unexpected")
for b in BAD:
    print("  BAD", b)
shutil.rmtree(T, ignore_errors=True)
sys.exit(1 if BAD else 0)
