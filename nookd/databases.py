"""Finds the PostgreSQL databases in your Docker containers, saves them and puts them back."""
import json
import re
import subprocess
import time

from . import config, deploy

SETASIDE = re.compile(r"_(before|incoming)_\d{8}_\d{6}$")


class DatabaseError(Exception):
    pass


def _run(args, stdin=None, stdout=subprocess.PIPE, what="Docker didn't answer."):
    try:
        p = subprocess.run([config.DOCKER, *args], input=stdin if isinstance(stdin, bytes) else None, stderr=subprocess.PIPE, stdout=stdout,
                           **({} if isinstance(stdin, bytes) else {"stdin": stdin or subprocess.DEVNULL}))
    except OSError:
        raise DatabaseError("Docker isn't running.")
    if p.returncode:
        lines = p.stderr.decode("utf-8", "replace").strip().splitlines()
        raise DatabaseError(f"{what} {lines[-1][:300] if lines else ''}".strip())
    return p.stdout


def _inspect():
    ids = _run(["ps", "-aq", "--no-trunc"], what="Docker isn't running.").decode().split()
    if not ids:
        return []
    try:
        return json.loads(_run(["inspect", *ids]))
    except DatabaseError:   # one went away since it was listed, such as a pipeline's: ask for the others one by one
        out = []
        for i in ids:
            try:
                out += json.loads(_run(["inspect", i]))
            except DatabaseError as e:
                if "no such object" not in str(e).lower():
                    raise
        return out


def find():
    """Every container with data that isn't Nook's own: {name: ...}. Never send `env` or `recipe` to the browser; they hold passwords."""
    out = {}
    for c in _inspect():
        labels, conf, host = c["Config"].get("Labels") or {}, c["Config"], c["HostConfig"]
        if "nook.app" in labels or "nook.job" in labels or labels.get("nook.test") != config.TEST or labels.get("com.docker.compose.oneoff") == "True":
            continue
        env = dict(e.split("=", 1) for e in conf.get("Env") or [] if "=" in e)
        postgres = "PG_MAJOR" in env or bool(re.search(r"postgres|postgis|pgvector|timescale|alloydb", conf["Image"]))
        mounts = [m for m in c["Mounts"] if m["Type"] in ("volume", "bind")]
        if not postgres and not any(m["Type"] == "volume" for m in mounts):
            continue
        name, project = c["Name"].lstrip("/"), labels.get("com.docker.compose.project")
        out[name] = {
            "name": name, "postgres": postgres, "running": c["State"]["Status"] == "running", "image": conf["Image"], "project": project,
            "user": env.get("POSTGRES_USER", "postgres"),
            "recipe": None if project or not postgres else {
                "image": conf["Image"], "env": env, "cmd": conf.get("Cmd") or [], "restart": (host.get("RestartPolicy") or {}).get("Name") or "no",
                "ports": [[b.get("HostIp", ""), b.get("HostPort", ""), inner] for inner, bs in (host.get("PortBindings") or {}).items() for b in bs or []],
                "mounts": [[None if re.fullmatch(r"[0-9a-f]{64}", m.get("Name", "")) else m.get("Name") or m["Source"], m["Destination"]] for m in mounts],
                "labels": {k: v for k, v in labels.items() if not k.startswith("com.docker.")}}}
    return out


def sql(c, text, db="template1", **values):
    args = [x for k, v in values.items() for x in ("-v", f"{k}={v}")]
    return _run(["exec", "-i", c["name"], "psql", "-XqAt", "-v", "ON_ERROR_STOP=1", *args, "-U", c["user"], "-d", db, "-f", "-"],
                text.encode(), what=f"{c['name']} refused that:").decode().strip()


LIST = """SELECT json_build_object('name', d.datname, 'size', pg_database_size(d.oid), 'owner', pg_get_userbyid(d.datdba),
  'encoding', pg_encoding_to_char(d.encoding), 'provider', d.datlocprovider, 'collate', d.datcollate, 'ctype', d.datctype,
  'set', (SELECT s.setconfig FROM pg_db_role_setting s WHERE s.setdatabase = d.oid AND s.setrole = 0),
  'grants', (SELECT json_agg(json_build_array(a.privilege_type, CASE WHEN a.grantee = 0 THEN NULL ELSE pg_get_userbyid(a.grantee) END, a.is_grantable))
             FROM aclexplode(d.datacl) a))
  FROM pg_database d WHERE d.datallowconn AND NOT d.datistemplate ORDER BY 1"""


def names(c):
    """The databases of a running container worth saving."""
    out = []
    for line in sql(c, LIST.replace("ORDER BY 1", "ORDER BY d.datname") if major(c) >= 15 else
                    LIST.replace("ORDER BY 1", "ORDER BY d.datname").replace("d.datlocprovider", "'c'")).splitlines():
        d = json.loads(line)
        if SETASIDE.search(d["name"]):
            continue
        if d["name"] == "postgres" and sql(c, "SELECT count(*) FROM pg_class WHERE relnamespace NOT IN (SELECT oid FROM pg_namespace WHERE nspname ~ '^pg_' OR nspname = 'information_schema')", "postgres") == "0":
            continue    # every server has this one, and it is nearly always empty
        out.append(d)
    return out


def major(c):
    return int(sql(c, "SHOW server_version_num")) // 10000


def dump(c, folder):
    """Save every database of a container into a folder. Returns what is needed to put them back."""
    folder.mkdir(parents=True)
    found = names(c)
    with open(folder / "roles.sql", "wb") as f:
        _run(["exec", c["name"], "pg_dumpall", "-U", c["user"], "--roles-only"], stdout=f, what="Its users couldn't be saved:")
    for i, d in enumerate(found):
        d["file"] = f"{i}.dump"
        with open(folder / d["file"], "wb") as f:
            _run(["exec", c["name"], "pg_dump", "-U", c["user"], "-Fc", "-d", d["name"]], stdout=f, what=f"{d['name']} couldn't be saved:")
        with open(folder / d["file"], "rb") as f:    # PostgreSQL itself can read what it wrote
            _run(["exec", "-i", c["name"], "pg_restore", "-l"], stdin=f, what=f"The copy of {d['name']} can't be read:")
    return {"name": c["name"], "user": c["user"], "image": c["image"], "project": c["project"], "recipe": c["recipe"], "databases": found}


# ---------- putting them back ----------

def ready(c, seconds=90):
    end = time.time() + seconds
    while True:
        try:
            # Over TCP: while it sets itself up the first time, it only listens on its own socket.
            _run(["exec", c["name"], "pg_isready", "-q", "-h", "127.0.0.1", "-U", c["user"]])
            return sql(c, "SELECT 1")
        except DatabaseError:
            if time.time() > end:
                raise DatabaseError(f"{c['name']} didn't start.")
            time.sleep(0.5)


def recreate(saved):
    """Make a container again the way it was. Its volume is used again if it is still there."""
    r = saved["recipe"]
    flags, env = deploy.docker_env(r["env"])
    cmd = ["run", "-d", "--name", saved["name"], "--restart", r["restart"]]
    for ip, port, inner in r["ports"]:
        cmd += ["-p", f"{ip + ':' if ip else ''}{port}:{inner}"]
    for source, where in r["mounts"]:
        cmd += ["-v", f"{source}:{where}" if source else where]
    for k, v in r["labels"].items():
        cmd += ["--label", f"{k}={v}"]
    p = subprocess.run([config.DOCKER, *cmd, *flags, r["image"], *r["cmd"]], capture_output=True, env=env)
    if p.returncode:
        subprocess.run([config.DOCKER, "rm", "-f", saved["name"]], capture_output=True)
        raise DatabaseError(f"{saved['name']} couldn't be made again: {p.stderr.decode('utf-8', 'replace').strip()[-300:]}")


def wake(saved):
    """(the container, running; whether it was off before). Makes it again if it is gone."""
    c = find().get(saved["name"])
    was_off = bool(c) and not c["running"]
    if not c:
        if not saved["recipe"]:
            raise DatabaseError(f"There is no container called {saved['name']} on this Mac. Start the project it belongs to ({saved['project']}) first, then restore it here.")
        recreate(saved)
    elif not c["postgres"]:
        raise DatabaseError(f"{saved['name']} isn't a PostgreSQL container any more.")
    elif was_off:
        _run(["start", saved["name"]], what=f"{saved['name']} didn't start:")
    c = c or find()[saved["name"]]
    ready(c)
    return c, was_off


def sleep(c):
    _run(["stop", "-t", "60", c["name"]])


def prepare(c, saved, folder, stamp):
    """Load every database under another name, next to the ones in use. Nothing changes for your apps yet."""
    have = set(sql(c, "SELECT rolname FROM pg_roles").splitlines())
    lines = []
    for line in (folder / "roles.sql").read_text().splitlines():
        m = re.match(r'(?:CREATE|ALTER) ROLE ("(?:[^"]|"")+"|\S+?)(?:;| )', line)
        # Users that exist keep the password they have now, as your apps use it.
        if m and (m[1][1:-1].replace('""', '"') if m[1][0] == '"' else m[1]) in have or line.startswith("\\"):
            continue
        lines.append(line)
    sql(c, "\\set ON_ERROR_STOP 0\n" + "\n".join(lines))
    done = []
    try:
        for d in saved["databases"]:
            t = f"{d['name'][:36]}_incoming_{stamp}"
            place = " LC_COLLATE :'co' LC_CTYPE :'ct'" if d["provider"] == "c" else ""
            sql(c, f"CREATE DATABASE :\"t\" OWNER :\"o\" TEMPLATE template0 ENCODING :'e'{place}", t=t, o=d["owner"], e=d["encoding"], co=d["collate"], ct=d["ctype"])
            done.append(t)
            with open(folder / d["file"], "rb") as f:
                _run(["exec", "-i", c["name"], "pg_restore", "-U", c["user"], "--exit-on-error", "--single-transaction", "-d", t], stdin=f,
                     what=f"{d['name']} couldn't be loaded:")
            for s in d["set"] or []:
                key, value = s.split("=", 1)
                # some settings are lists, which must not be quoted as one word
                sql(c, "SELECT format('ALTER DATABASE %I SET %s TO %s', :'t', :'k', CASE WHEN :'k' IN ('search_path','DateStyle','temp_tablespaces','session_preload_libraries','local_preload_libraries') THEN :'v' ELSE quote_literal(:'v') END) \\gexec", t=t, k=key, v=value)
            if d["grants"] is not None:
                sql(c, 'REVOKE ALL ON DATABASE :"t" FROM PUBLIC', t=t)
                for what, who, again in d["grants"]:
                    if re.fullmatch(r"[A-Z ]+", what):
                        sql(c, f"GRANT {what} ON DATABASE :\"t\" TO {':' + chr(34) + 'w' + chr(34) if who else 'PUBLIC'}{' WITH GRANT OPTION' if again else ''}", t=t, w=who or "")
    except DatabaseError:
        drop(c, done)
        raise
    return [(d["name"], t) for d, t in zip(saved["databases"], done)]


def drop(c, prepared):
    for t in prepared:
        try:
            sql(c, 'DROP DATABASE IF EXISTS :"t"', t=t)
        except DatabaseError:
            pass


def switch(c, pairs, stamp):
    """Put the loaded databases in place of the ones in use, which are kept under another name."""
    kept = []
    for name, t in pairs:
        exists = sql(c, "SELECT count(*) FROM pg_database WHERE datname = :'n'", n=name) == "1"
        old = f"{name[:38]}_before_{stamp}"
        for attempt in range(20):
            try:
                if exists:
                    sql(c, 'ALTER DATABASE :"n" WITH ALLOW_CONNECTIONS false', n=name)
                    sql(c, "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :'n'", n=name)
                sql(c, "BEGIN;" + (' ALTER DATABASE :"n" RENAME TO :"o";' if exists else "") + ' ALTER DATABASE :"t" RENAME TO :"n"; COMMIT;', n=name, o=old, t=t)
                break
            except DatabaseError:
                if attempt == 19:
                    if exists:
                        sql(c, 'ALTER DATABASE :"n" WITH ALLOW_CONNECTIONS true', n=name)
                    drop(c, [x for _, x in pairs])
                    raise
                time.sleep(0.5)
        if exists:
            sql(c, 'ALTER DATABASE :"o" WITH ALLOW_CONNECTIONS true', o=old)
            kept.append(old)
    return kept


# ---------- the volumes of apps Nook runs ----------

def save_volume(container, where, file):
    """A copy of a folder in a container, which stands still for that moment so its files fit together."""
    paused = subprocess.run([config.DOCKER, "pause", container], capture_output=True).returncode == 0
    try:
        with open(file, "wb") as f:
            _run(["cp", f"{container}:{where}", "-"], stdout=f, what="Its files couldn't be read:")
    finally:
        if paused:
            subprocess.run([config.DOCKER, "unpause", container], capture_output=True)


def load_volume(volume, where, file):
    """Fill a new volume. The helper container is never started; it only lets Docker reach the volume."""
    _run(["volume", "create", volume])
    images = _run(["images", "-q", "--no-trunc"]).decode().split()
    top = where.rstrip("/").rsplit("/", 1)[-1]
    helper = _run(["create", "-v", f"{volume}:/restore/{top}", images[0] if images else "busybox", "true"], what="Its files couldn't be put back:").decode().split()[-1]
    try:
        with open(file, "rb") as f:
            _run(["cp", "-a", "-", f"{helper}:/restore"], stdin=f, what="Its files couldn't be put back:")
    finally:
        subprocess.run([config.DOCKER, "rm", "-f", helper], capture_output=True)


def save_any(volume, where, file):
    """A copy of a volume that no container may be using."""
    images = _run(["images", "-q", "--no-trunc"]).decode().split()
    top = where.rstrip("/").rsplit("/", 1)[-1]
    helper = _run(["create", "-v", f"{volume}:/restore/{top}", images[0] if images else "busybox", "true"]).decode().split()[-1]
    try:
        save_volume(helper, f"/restore/{top}", file)
    finally:
        subprocess.run([config.DOCKER, "rm", "-f", helper], capture_output=True)


def drop_volume(volume):
    _run(["volume", "rm", volume], what="Its old files are still in use:")


def volume_exists(volume):
    return subprocess.run([config.DOCKER, "volume", "inspect", volume], capture_output=True).returncode == 0
