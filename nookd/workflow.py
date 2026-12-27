"""Reads workflow files: a small, strict subset of GitHub Actions syntax plus a `deploy:` block.

Anything not supported is reported as an error rather than silently ignored.
"""
import fnmatch
import re
import time

import yaml

FOLDER = ".nook/workflows"


class WorkflowError(Exception):
    pass


def _map(v, what):
    if v is None:
        return {}
    if not isinstance(v, dict):
        raise WorkflowError(f"{what} should be a list of “name: value” lines.")
    return {("on" if k is True else str(k)): x for k, x in v.items()}


def _only(d, allowed, where):
    for k in d:
        if k not in allowed:
            raise WorkflowError(f"“{k}” in {where} isn't supported. You can use: {', '.join(allowed)}.")


def _list(v):
    return [] if v is None else [str(x) for x in v] if isinstance(v, list) else [str(v)]


def _str(v):
    return ("true" if v else "false") if isinstance(v, bool) else "" if v is None else str(v)


def _env(v, where):
    out = {}
    for k, x in _map(v, f"env in {where}").items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", k):
            raise WorkflowError(f"“{k}” isn't a valid variable name in {where}.")
        if isinstance(x, (dict, list)):
            raise WorkflowError(f"“{k}” in {where} should be a single value.")
        out[k] = _str(x)
    return out


def _int(v, where, lo, hi):
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise WorkflowError(f"{where} should be a number from {lo} to {hi}.")
    return v


def parse(source):
    try:
        doc = yaml.safe_load(source)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" on line {mark.line + 1}" if mark else ""
        raise WorkflowError(f"The YAML can't be read{where}: {getattr(e, 'problem', None) or e}.")
    if not isinstance(doc, dict):
        raise WorkflowError("The file is empty. It needs at least “on:” and “jobs:”.")
    doc = _map(doc, "The file")
    _only(doc, ["name", "on", "env", "jobs"], "the file")
    warnings = []
    wf = dict(name=_str(doc.get("name")) or "Pipeline", on=_triggers(doc.get("on"), warnings),
              env=_env(doc.get("env"), "the file"), jobs={}, warnings=warnings)
    jobs = _map(doc.get("jobs"), "“jobs”")
    if not jobs:
        raise WorkflowError("Add at least one job under “jobs:”.")
    for key, spec in jobs.items():
        wf["jobs"][key] = _job(key, _map(spec, f"Job “{key}”"))
    for key, job in wf["jobs"].items():
        for n in job["needs"]:
            if n not in wf["jobs"]:
                raise WorkflowError(f"Job “{key}” needs “{n}”, but there is no job with that name.")
    _order(wf["jobs"])
    return wf


def _order(jobs):
    done, left = set(), dict(jobs)
    while left:
        ready = [k for k, j in left.items() if set(j["needs"]) <= done]
        if not ready:
            raise WorkflowError(f"These jobs wait for each other in a circle: {', '.join(left)}.")
        for k in ready:
            done.add(k)
            del left[k]


def _triggers(on, warnings):
    if on is None:
        raise WorkflowError("Add “on:” to say when this runs, for example “on: push”.")
    if isinstance(on, (str, list)):
        on = {k: None for k in _list(on)}
    out = {}
    for ev, conf in _map(on, "“on”").items():
        if ev == "push":
            c = _map(conf, "“push”")
            _only(c, ["branches", "branches-ignore", "paths", "paths-ignore"], "“push”")
            out["push"] = {"branches": _list(c.get("branches")), "ignore": _list(c.get("branches-ignore")),
                           "paths": _list(c.get("paths")), "paths-ignore": _list(c.get("paths-ignore"))}
            if out["push"]["paths"] and out["push"]["paths-ignore"]:
                raise WorkflowError("“push” can't have both “paths” and “paths-ignore”. Keep one of them.")
            for key in ("paths", "paths-ignore"):
                for p in out["push"][key]:
                    if p.startswith(("!", "/", "./")):
                        raise WorkflowError(f"“{p}” in “{key}” isn't supported. Use files inside the repo, such as app/** or '*.md'.")
        elif ev == "workflow_dispatch":
            if conf:
                warnings.append("Inputs for manual runs aren't supported, so they are ignored.")
            out["manual"] = True
        elif ev == "schedule":
            crons = [str(_map(c, "“schedule”").get("cron", "")) for c in (conf if isinstance(conf, list) else [])]
            if not crons:
                raise WorkflowError("“schedule” needs a list with at least one “- cron:” line.")
            for c in crons:
                parse_cron(c)
            out["schedule"] = crons
        elif ev == "pull_request":
            warnings.append("Nook has no pull requests, so the “pull_request” trigger never fires. Use “push” to test every branch.")
        else:
            raise WorkflowError(f"The trigger “{ev}” isn't supported. You can use: push, schedule, workflow_dispatch.")
    return out


def _job(key, d):
    where = f"job “{key}”"
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", key):
        raise WorkflowError(f"“{key}” isn't a valid job name. Use letters, numbers, - and _.")
    _only(d, ["name", "runs-on", "container", "needs", "if", "env", "timeout-minutes", "steps", "deploy"], where)
    on = _str(d.get("runs-on")).lower()
    has_steps = bool(d.get("steps"))
    if on.startswith("mac"):
        runner = "mac"
    elif on == "" or on == "docker" or on.startswith("ubuntu"):
        runner = "docker"
    else:
        raise WorkflowError(f"“runs-on: {on}” in {where} isn't supported. Use “docker” or “mac”.")
    box = d.get("container")
    if isinstance(box, dict):
        _only(box, ["image"], f"“container” in {where}")
        box = box.get("image")
    box = _str(box)
    if runner == "docker" and has_steps and not box:
        raise WorkflowError(f"Choose a Docker image for {where}, for example “container: node:22-slim”, or use “runs-on: mac”.")
    if box and not re.fullmatch(r"[A-Za-z0-9][\w./:@-]*", box):
        raise WorkflowError(f"“{box}” in {where} isn't a valid Docker image name.")
    steps = d.get("steps") or []
    if not isinstance(steps, list):
        raise WorkflowError(f"“steps” in {where} should be a list, with each step starting with “- ”.")
    job = dict(name=_str(d.get("name")) or key, runner=runner, container=box, needs=_list(d.get("needs")),
               cond=_cond(d.get("if"), where), env=_env(d.get("env"), where),
               timeout=_int(d.get("timeout-minutes", 60), f"“timeout-minutes” in {where}", 1, 1440),
               steps=[_step(s, f"{where}, step {i}") for i, s in enumerate(steps, 1)],
               deploy=_deploy(d["deploy"], where) if "deploy" in d else None)
    if not steps and not job["deploy"]:
        raise WorkflowError(f"Give {where} some “steps:” or a “deploy:” block.")
    return job


def _step(s, where):
    s = _map(s, where)
    _only(s, ["name", "run", "uses", "with", "env", "working-directory", "if", "continue-on-error", "shell"], where)
    if "uses" in s:
        if not re.match(r"^actions/checkout(@|$)", _str(s["uses"])):
            raise WorkflowError(f"“uses: {s['uses']}” in {where} isn't supported. Marketplace actions don't run here; use “run:” with the commands you need.")
        return dict(name=_str(s.get("name")) or "Check out code", run=None, env={}, cwd="", cond="", soft=False, shell="sh")
    if not _str(s.get("run")).strip():
        raise WorkflowError(f"Add a “run:” command to {where}.")
    shell = _str(s.get("shell")) or "sh"
    if shell not in ("sh", "bash"):
        raise WorkflowError(f"“shell: {shell}” in {where} isn't supported. Use sh or bash.")
    cmd = _str(s["run"])
    cwd = _str(s.get("working-directory"))
    if cwd.startswith("/") or ".." in cwd.split("/"):
        raise WorkflowError(f"“working-directory” in {where} should be a folder inside the repo.")
    return dict(name=_str(s.get("name")) or cmd.strip().split("\n")[0][:80], run=cmd, env=_env(s.get("env"), where),
                cwd=cwd, cond=_cond(s.get("if"), where), soft=s.get("continue-on-error") is True, shell=shell)


def _deploy(d, where):
    where = f"“deploy” in {where}"
    d = _map(d, where)
    allowed = {"docker": ["container-port", "dockerfile", "context", "volumes"], "static": ["folder"], "process": ["run"]}
    kind = _str(d.get("type"))
    if kind not in allowed:
        raise WorkflowError(f"Set “type:” in {where} to docker, static or process.")
    _only(d, ["type", "name", "port", "health", "health-timeout", "env", *allowed[kind]], f"{where} ({kind})")
    if "port" not in d:
        raise WorkflowError(f"Add “port:” to {where}. It's where you will open the app, such as 3000.")
    port = _int(d["port"], f"“port” in {where}", 1024, 65535)
    name = _str(d.get("name"))
    if name and not re.fullmatch(r"[A-Za-z0-9][\w-]{0,40}", name):
        raise WorkflowError(f"“name” in {where} can only use letters, numbers, - and _.")
    out = dict(type=kind, name=name, port=port, health=_str(d.get("health")) or "/", env=_env(d.get("env"), where),
               health_timeout=_int(d.get("health-timeout", 60), f"“health-timeout” in {where}", 1, 1800))
    if not re.fullmatch(r"/\S*", out["health"]):
        raise WorkflowError(f"“health” in {where} should be a path that starts with /.")
    for k in ("folder", "dockerfile", "context"):
        v = _str(d.get(k))
        if v.startswith("/") or ".." in v.split("/"):
            raise WorkflowError(f"“{k}” in {where} should be inside the repo.")
    if kind == "docker":
        out.update(container_port=_int(d.get("container-port", port), f"“container-port” in {where}", 1, 65535),
                   dockerfile=_str(d.get("dockerfile")) or "Dockerfile", context=_str(d.get("context")) or ".", volumes=[])
        for v in _list(d.get("volumes")):
            m = re.fullmatch(r"([A-Za-z0-9][\w-]*):(/[^:,\s]+)", v)
            if not m:
                raise WorkflowError(f"“{v}” in {where} should look like “data:/app/data”.")
            out["volumes"].append([m.group(1), m.group(2)])
    elif kind == "static":
        out["folder"] = _str(d.get("folder")) or "."
    else:
        if not _str(d.get("run")).strip():
            raise WorkflowError(f"Add a “run:” command to {where} that starts your app. It gets the port as $PORT.")
        out["run"] = _str(d["run"])
    return out


# ---------- conditions and ${{ }} values ----------

_CMP = re.compile(r"^([\w.-]+)\s*(==|!=)\s*'([^']*)'$")
STATUS = {"always()", "success()", "failure()"}


def _cond(v, where):
    if v is None:
        return ""
    s = _str(v).strip()
    m = re.fullmatch(r"\$\{\{(.*)\}\}", s)
    s = (m.group(1) if m else s).strip()
    for part in s.split("&&"):
        if part.strip() not in STATUS and not _CMP.match(part.strip()):
            raise WorkflowError(f"The condition “{s}” in {where} isn't supported. Use always(), failure() or comparisons such as nook.branch == 'main', joined with &&.")
    return s


def check(cond, ok, ctx):
    """Should this step or job run? `ok` says whether everything before it succeeded."""
    parts = [p.strip() for p in cond.split("&&")] if cond else []
    if not any(p in STATUS for p in parts) and not ok:
        return False
    for p in parts:
        if p in STATUS:
            if (p == "success()" and not ok) or (p == "failure()" and ok):
                return False
        else:
            left, op, right = _CMP.match(p).groups()
            if (_lookup(left, ctx) == right) != (op == "=="):
                return False
    return True


GITHUB = {"sha": "sha", "ref_name": "branch", "repository": "repo", "run_number": "run", "event_name": "event"}


def _lookup(name, ctx):
    group, _, key = name.partition(".")
    if group == "github" and key in GITHUB:
        group, key = "nook", GITHUB[key]
    if group in ctx and key in ctx[group]:
        return ctx[group][key]
    if group == "secrets":
        raise WorkflowError(f"The secret “{key}” isn't set. Add it under Settings, then run this again.")
    raise WorkflowError(f"“{name}” isn't a value Nook knows.")


def fill(s, ctx):
    return re.sub(r"\$\{\{\s*(.*?)\s*\}\}", lambda m: _lookup(m.group(1), ctx), s)


def fill_env(env, ctx):
    return {k: fill(v, ctx) for k, v in env.items()}


def _path_pattern(p):
    """As on GitHub: * stays inside one folder, ** goes into every folder below."""
    out = ""
    for bit in re.split(r"(\*\*/|\*\*|\*|\?)", p):
        out += {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}.get(bit, re.escape(bit))
    return re.compile(out, re.S)


def matches_paths(wf, changed):
    """Whether a push that changed these files should run it. None means that isn't known, so it runs.
    As on GitHub, “paths-ignore” leaves out only a push whose every file is in it."""
    push = wf["on"]["push"]
    pats = [_path_pattern(p) for p in push["paths"] or push["paths-ignore"]]
    if not pats or changed is None:
        return True
    hits = [any(p.fullmatch(f) for p in pats) for f in changed]
    return any(hits) if push["paths"] else not hits or not all(hits)


def matches_push(wf, branch):
    p = wf["on"].get("push")
    if p is None:
        return False

    def hit(pats):
        return any(fnmatch.fnmatchcase(branch, x.replace("**", "*")) for x in pats)
    return (not p["branches"] or hit(p["branches"])) and not hit(p["ignore"])


# ---------- schedules (local time) ----------

_CRON = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


def parse_cron(expr):
    fields = expr.split()
    bad = WorkflowError(f"“{expr}” isn't a valid schedule. It needs five parts, such as “0 3 * * *” for 3:00 every day.")
    if len(fields) != 5:
        raise bad
    out = []
    for f, (lo, hi) in zip(fields, _CRON):
        vals = set()
        for part in f.split(","):
            m = re.fullmatch(r"(\*|\d+(?:-\d+)?)(?:/(\d+))?", part)
            if not m or m.group(2) == "0":
                raise bad
            if m.group(1) == "*":
                a, b = lo, hi
            else:
                a, _, b = m.group(1).partition("-")
                a = int(a)
                b = int(b) if b else (hi if m.group(2) else a)
            if not lo <= a <= b <= hi:
                raise bad
            vals.update(range(a, b + 1, int(m.group(2) or 1)))
        out.append(vals)
    if 7 in out[4]:
        out[4].add(0)
    return out, fields[2].startswith("*"), fields[4].startswith("*")


def cron_due(expr, when):
    (mi, ho, dom, mon, dow), any_dom, any_dow = parse_cron(expr)
    t = time.localtime(when)
    d, w = t.tm_mday in dom, (t.tm_wday + 1) % 7 in dow
    day = (d and w) if any_dom or any_dow else (d or w)
    return t.tm_min in mi and t.tm_hour in ho and t.tm_mon in mon and day
