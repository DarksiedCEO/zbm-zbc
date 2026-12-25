"""Round 17 (class H, class G): one full production export (every optional field and every nullable field present) and ONE
literal row table: a change to it and the exact outcome. Outcomes are written by hand: a refusal code, 'OK' (accepted, no
difference) or the exact list of comparison labels. Never computed by the code under test. Synthetic values only."""
import copy
import uuid

U1, U2, U3 = ("%s-1111-4111-8111-111111111111" % (c * 8) for c in "123")
CTL = "\u0000"
AT_CAPTURE, AFTER_CAPTURE = "2026-12-22T18:00:00.5Z", "2026-12-22T18:00:00.500001Z"  # full_export is captured at the first


def svc(b, n):
    return next(s for s in b["services"] if s["service"]["name"] == n)


def vol(b, n):
    return next(v for v in b["environment"]["volumes"] if v["mountedOn"]["serviceName"] == n)


def cfg(b, n):
    return svc(b, n)["config"]


def full_export():
    """The live-shape fixture with every optional and nullable field filled in."""
    from runner2_support import live_shape_export
    b, _ = live_shape_export("sitting", captured="2026-12-22T18:00:00.5Z")
    b["limitations"] = ["Backup schedules are not shown by the connector"]
    e = b["environment"]
    e.update(region="us-west2", buckets=[{"id": U2, "name": "exports"}, {"id": U1, "name": "backups"}],
             sharedVariableNames=["SHARED_B", "SHARED_A"])
    e["project"]["workspaceName"], e["environment"]["isEphemeral"] = "Damon's Projects", False
    for v in e["volumes"]:
        v["name"], v["state"] = v["mountedOn"]["serviceName"] + "-data", "READY"
    for s in b["services"]:
        s["service"]["state"], s["environment"], s["tracing"] = "ACTIVE", {}, {}
    x = svc(b, "detection")
    x["config"]["build"] = {"builder": "NIXPACKS", "buildEnvironment": "V2", "dockerfilePath": "a/Dockerfile",
                            "watchPatterns": ["/services/**", "!docs/*.md"], "buildCommand": "npm run build",
                            "nixpacksConfigPath": "a/nixpacks.toml", "nixpacksVersion": "1.29.0", "railpackVersion": "0.2"}
    x["config"]["deploy"] = {
        "startCommand": "python -m app", "preDeployCommand": ["python -m migrate"], "preDeployTimeoutSeconds": 60,
        "healthcheckPath": "/health", "healthcheckTimeout": 120, "sleepApplication": False, "restartPolicyType": "ON_FAILURE",
        "restartPolicyMaxRetries": 3, "cronSchedule": "0 11 * * *", "requiredMountPath": "/data", "overlapSeconds": 0,
        "drainingSeconds": 15, "ipv6EgressEnabled": False, "multiRegionConfig": {"us-west2": {"numReplicas": 1}},
        "limitOverride": {"containers": {"cpu": 1, "memoryBytes": 512000000}}, "useLegacyStacker": False, "runtime": "V2"}
    x["domains"] = {"serviceDomains": ["det.up.railway.app:8080"], "customDomains": ["det.example.com"]}
    x["tcpProxies"] = [{"domain": "x.proxy.rlwy.net", "proxyPort": 1234, "applicationPort": 8420}]
    return b


# Round 18 (class F): texts that carry a credential, and texts that do not (the live start commands' flags among them).
_JWT = "eyJ" + "hbGciOiJI"
SECRET_TEXTS = ("Authorization Bearer " + _JWT, _JWT, "bearer abcdef12", "Bearer " + "q" * 20, "BASIC dXNlcjpwYXNz",
                "x --password hunter2", "x --token abc", "x --db-secret v", "x --api-key k", "x -p hunter2", "x --Password v")
PLAIN_TEXTS = ["Bearer authentication is on", "a bearer token is used", "Bearer authentication.", "basic health check passed",
               "mkdir -p /data", "run -p 8080", "x --port-var COMPLIANCE_PORT --state-dir-var COMPLIANCE_DATA_DIR",
               "x --token-file /x", "x --token-var NAME", "no --password", "the --password --force", "a -path x", "step -p"]
# What begin of secret-commit lets an export list as staged: a new name, one that exists already, and another service's.
STAGEABLE = ("legal.LEGAL_LINK_TAG_KEY", "legal.LEGAL_DATA_DIR", "seo.SEO_NEW_KEY")


def staged(legal, flags=(True, True), seo=(), seo_flag=None, written=None):
    """A mutation: the export in the staged form. written: the writer's names (default: those of STAGEABLE this row
    stages, i.e. all of them are staged; STAGEABLE itself when it stages none). A flag of None is left out."""
    mine = ["legal." + n for n in legal if type(n) is str] if type(legal) is list else []
    mine = tuple(x for x in mine + ["seo." + n for n in seo] if x in STAGEABLE)

    def change(b):
        for x, names, flag in ((svc(b, "legal"), legal, flags[0]), (svc(b, "seo"), list(seo), seo_flag)):
            x["stagedChanges"] = names
            x.pop("staged", None)
            if flag is not None:
                x["staged"] = flag
        b["environment"].pop("staged", None)
        if flags[1] is not None:
            b["environment"]["staged"] = flags[1]
        return ("STAGED", written or mine or STAGEABLE)
    return change


def rows():
    """[(name, mutate(export), outcome)] for kind 'sitting'."""
    R = []

    def bad(name, code, *mutations):
        for i, m in enumerate(mutations):
            R.append((name + "#%d" % i, m, code))

    def put(get, key, *values):
        return [lambda b, v=v: get(b).__setitem__(key, copy.deepcopy(v)) for v in values]

    def drop(get, key):
        return [lambda b: get(b).pop(key)]
    top = lambda b: b  # noqa: E731
    env = lambda b: b["environment"]  # noqa: E731
    prj = lambda b: b["environment"]["project"]  # noqa: E731
    en2 = lambda b: b["environment"]["environment"]  # noqa: E731
    det = lambda b: svc(b, "detection")  # noqa: E731
    dep = lambda b: cfg(b, "detection")["deploy"]  # noqa: E731
    bld = lambda b: cfg(b, "detection")["build"]  # noqa: E731
    img = lambda b: cfg(b, "legal")["source"]  # noqa: E731
    src = lambda b: cfg(b, "detection")["source"]  # noqa: E731
    v0 = lambda b: vol(b, "legal")  # noqa: E731
    mnt = lambda b: vol(b, "legal")["mountedOn"]  # noqa: E731
    R.append(("unchanged", lambda b: None, []))
    # ---- shape: missing keys (named), unknown keys, wrong containers
    for path, get, keys in (("", top, ("captured_at", "environment", "services")),
                            ("environment.", env, ("project", "environment", "volumes", "services", "region", "buckets",
                                                   "sharedVariableNames")),
                            ("environment.project.", prj, ("id", "name", "workspaceName")),
                            ("environment.environment.", en2, ("id", "name", "isEphemeral")),
                            ("volume.", v0, ("id", "mountedOn", "region", "sizeMB", "stagedChangeCount", "name", "state")),
                            ("volume.mountedOn.", mnt, ("serviceId", "serviceName", "mountPath")),
                            ("service.", det, ("service", "config", "variableNames", "stagedChanges", "domains", "tcpProxies",
                                               "latestDeployment", "volumes")),
                            ("service.service.", lambda b: det(b)["service"], ("id", "name", "state")),
                            ("service.config.", lambda b: det(b)["config"], ("source", "build", "deploy", "volumeMounts"))):
        for k in keys:
            code = "BASELINE_FIELD_MISSING:" + path + k
            if path == "" and k in ("environment", "services"):
                code = "BASELINE_SCHEMA"
            bad("missing " + path + k, code, *drop(get, k))
        bad("unknown " + path, "BASELINE_UNKNOWN_KEY", *put(get, "zz", 1))
    for name, get in (("source", src), ("build", bld), ("deploy", dep), ("service environment", lambda b: det(b)["environment"]),
                      ("tracing", lambda b: det(b)["tracing"])):
        bad("unknown " + name, "BASELINE_UNKNOWN_KEY", *put(get, "zz", 1))
    bad("containers", "BASELINE_SCHEMA", *put(top, "environment", None, []), *put(top, "services", None, {}, ""),
        *put(env, "project", None, []), *put(env, "environment", None, ""), *put(env, "volumes", {}, None, ""),
        *put(env, "services", {}, None, ""), *put(env, "buckets", "", {}, 0), *put(env, "sharedVariableNames", "", {}, 0, [1]),
        lambda b: env(b)["volumes"].append(7), *put(v0, "mountedOn", None, []),
        *put(mnt, "serviceId", None), *put(mnt, "serviceName", 1), *put(mnt, "mountPath", None),
        lambda b: b["services"].append(7), *put(det, "service", None), *put(det, "config", None),
        lambda b: det(b)["service"].update(id=None), lambda b: det(b)["service"].update(name=5),
        *put(lambda b: det(b)["config"], "source", False, "", 0, []), *put(lambda b: det(b)["config"], "build", None, []),
        *put(lambda b: det(b)["config"], "deploy", None, []), *put(lambda b: det(b)["config"], "volumeMounts", None, []),
        lambda b: cfg(b, "legal")["volumeMounts"].update({v0(b)["id"]: None}),
        *put(det, "environment", None, []), *put(det, "tracing", None, []), *put(det, "domains", None, []),
        *put(det, "tcpProxies", None, {}), *put(det, "volumes", None, {}), *put(det, "stagedChanges", None, {}, ""))
    # ---- one credential filter for every string and key
    bad("credential", "BASELINE_MAY_CONTAIN_SECRET", *put(top, "authority", "sk_live_" + "Q" * 20),
        *put(top, "limitations", ["see https://user:pw@host/x"]), lambda b: src(b).update(repo="a/" + "0" * 40),
        lambda b: cfg(b, "legal")["source"].update(image="x/y@sha256:" + "0" * 63 + "g"),
        lambda b: src(b).update(branch="b@sha256:" + "0" * 64), lambda b: cfg(b, "legal")["source"].update(
            image="0" * 40 + "/y@sha256:" + "0" * 64),
        lambda b: det(b)["volumes"].append({"-----BEGIN": 1}),
        # round 18 (rt-mutagen freeze_plan.py:145): the digest's left edge, one character at a time
        *put(img, "image", "0" * 32 + "@sha256:" + "0" * 64, "a/" + "0" * 32 + "@sha256:" + "0" * 64,
             "https://user:pw@sha256:" + "0" * 64, "x/y@sha256:" + "0" * 65, "x/y@sha256:" + "0" * 64 + "\n"),
        # round 18 (class F): an authorization value, a JSON web token, flags with a value
        *put(top, "limitations", *([x] for x in SECRET_TEXTS)), *put(top, "authority", *SECRET_TEXTS))
    bad("image digest", ["legal:source"], *put(img, "image", "0" * 31 + "@sha256:" + "0" * 64, "a/" + "0" * 31 + "@sha256:" + "0" * 64))
    bad("not a secret text", [], *put(top, "limitations", PLAIN_TEXTS))
    # ---- top level
    bad("schema", "BASELINE_VALUE:schema", *put(top, "schema", 2, True, "1", 1.0, None))
    bad("no schema", [], *drop(top, "schema"), *drop(top, "authority"), *drop(top, "limitations"))
    bad("captured_at", "CAPTURED_AT_NOT_CANONICAL", *put(
        top, "captured_at", None, 5, "2026-12-22", "2026-12-22 18:00:00Z", "2026-02-30T00:00:00Z", "2019-12-31T23:59:59Z",
        "9999-12-31T23:59:59Z", "2026-12-22T18:00:00"))
    bad("authority", "BASELINE_VALUE:authority", *put(top, "authority", 5, "", "-x", "w" * 65))
    bad("limitations", "BASELINE_VALUE:limitations", *put(top, "limitations", "x", None, [5], ["a=b"], [""], ["x"] * 17,
                                                          ["w" * 301]))
    bad("not a credential", "BASELINE_VALUE:limitations", *put(top, "limitations", ["://u@h"], ["x ://u@h x"]))
    bad("a plain address", "BASELINE_VALUE:limitations", *put(top, "limitations", ["see https://host/x"], ["a; b"], ["source: x"], ["a|b"]))
    bad("not an object", "BASELINE_SCHEMA", lambda b: ("REPLACE", None), lambda b: ("REPLACE", []))
    bad("limitations 16", [], *put(top, "limitations", ["x"] * 16, []))
    # ---- environment
    # round 18 (class C): the staged form, with the writer's names allowed
    new, old = "LEGAL_LINK_TAG_KEY", "LEGAL_DATA_DIR"
    bad("staged names", ["legal:names-extra:" + new], staged([new, old]), staged([new], (None, None)), staged([new], (True, None)))
    bad("staged existing name", [], staged([old]), staged([], (False, False)), staged([], (None, None)))
    bad("staged two services", ["legal:names-extra:" + new, "seo:names-extra:SEO_NEW_KEY"],
        staged([new], seo=["SEO_NEW_KEY"], seo_flag=True))
    bad("staged some of them", "STAGED_INCOMPLETE:seo.SEO_NEW_KEY", staged([new, old], written=STAGEABLE))
    bad("staged one of them", "STAGED_INCOMPLETE:legal.LEGAL_DATA_DIR,legal.LEGAL_LINK_TAG_KEY",
        staged([], (None, True), seo=["SEO_NEW_KEY"], seo_flag=True, written=STAGEABLE))
    bad("staged foreign", "STAGED_CHANGES_PRESENT", staged(["OTHER"]), staged([new, "OTHER"]), staged([], seo=[new]),
        staged(["SEO_NEW_KEY"]))
    bad("staged not plain names", "BASELINE_VALUE:stagedChanges", staged([{new: None}]), staged([new, new]), staged([5]),
        staged([None]), staged(["legal." + new]), staged([[new]]))
    bad("staged object", "BASELINE_SCHEMA", staged({new: None}), staged({new: {"isDeleted": True}}), staged(new), staged(None))
    bad("staged flag", "BASELINE_VALUE:staged", staged([new], (7, True)), staged([new], (True, 9)), staged([new], (True, {"x": 1})),
        staged([], (0, False)), staged([], (False, 0)), staged([new], ("true", True)), staged([], (False, "")))
    bad("staged flag alone", "BASELINE_STAGED", staged([], (False, True)), staged([], (None, True)))
    bad("staged flags disagree", "BASELINE_INCONSISTENT:STAGED", staged([new], (False, True)), staged([new], (True, False)),
        staged([], (True, False)), staged([new], (None, False)), staged([new], seo_flag=True))
    bad("env staged", "BASELINE_STAGED", *put(env, "staged", True, None, 0), *put(det, "staged", True, None, 0))
    bad("staged absent", [], *drop(env, "staged"), *drop(det, "staged"))
    bad("region", "BASELINE_VALUE:region", *put(env, "region", "", "US", 5))
    bad("region differs", ["environment:region"], *put(env, "region", "us-east4"))
    bad("env services", "BASELINE_VALUE:environment.services", lambda b: env(b)["services"].append(7),
        lambda b: env(b)["services"][0].update(zz=1), lambda b: env(b)["services"][0].update(id="x"),
        lambda b: env(b)["services"][0].update(name="X"), lambda b: env(b)["services"][0].pop("id"))
    bad("env services list", "BASELINE_INCONSISTENT:ENVIRONMENT_SERVICES", lambda b: env(b)["services"].pop(),
        lambda b: env(b)["services"][0].update(id=U1), lambda b: env(b)["services"][0].update(name="other"),
        *put(env, "services", []))
    bad("buckets", "BASELINE_VALUE:buckets", *put(
        env, "buckets", [7], [{"id": U1}], [{"id": "x", "name": "a"}], [{"id": U1, "name": 5}], [{"id": U1, "name": ""}],
        [{"id": U1, "name": "a", "zz": 1}], [{"id": U1, "name": "a"}, {"id": U1, "name": "b"}]))
    bad("bucket name differs", ["environment:buckets"], lambda b: env(b)["buckets"][0].update(name="other"))
    bad("bucket id differs", ["environment:buckets"], lambda b: env(b)["buckets"][0].update(id=U3))
    bad("bucket gone", ["environment:buckets"], lambda b: env(b)["buckets"].pop())
    bad("bucket order", [], lambda b: env(b)["buckets"].reverse())
    bad("buckets null", ["environment:buckets-reported"], *put(env, "buckets", None))
    bad("shared names", "BASELINE_VARIABLE_NAME", *put(env, "sharedVariableNames", ["a"], [""]))
    bad("shared names twice", "BASELINE_VARIABLE_NAME_DUPLICATE", *put(env, "sharedVariableNames", ["A", "A"]))
    bad("shared name differs", ["environment:sharedVariableNames"], *put(env, "sharedVariableNames", ["SHARED_A"]))
    bad("shared order", [], *put(env, "sharedVariableNames", ["SHARED_A", "SHARED_B"]))
    bad("workspace", "BASELINE_VALUE:workspaceName", *put(prj, "workspaceName", 5, "", "a=b"))
    bad("workspace differs", ["environment:workspaceName"], *put(prj, "workspaceName", "Other"))
    bad("ephemeral", "BASELINE_EPHEMERAL", *put(en2, "isEphemeral", True, 0, 0.0, "", []))
    bad("nulls", ["environment:isEphemeral-reported"], *put(en2, "isEphemeral", None))
    bad("target names", "TARGET_NAMES", *put(prj, "name", "x", None), *put(en2, "name", "staging", None))
    bad("target ids", "TARGET_IDS", *put(prj, "id", "x", None), *put(en2, "id", "x", 5))
    # ---- volumes
    bad("volume", "BASELINE_VALUE:volume", *put(v0, "name", 5, {"x": 1}, ""), *put(v0, "state", 5, "", "a b"),
        *put(v0, "sizeMB", "5000", 5000.0, True), *put(v0, "stagedChangeCount", "0", 0.0, False),
        *put(v0, "region", 5, "x", None))
    bad("volume name differs", ["volume:legal:name"], *put(v0, "name", "other"))
    bad("volume state differs", ["volume:legal:state"], *put(v0, "state", "DETACHED"))
    bad("volume name null", ["volume:legal:name-reported"], *put(v0, "name", None))
    bad("volume state null", ["volume:legal:state-reported"], *put(v0, "state", None))
    bad("mountedOn", "BASELINE_VALUE:mountedOn", *put(mnt, "serviceId", "x"), *put(mnt, "serviceName", "X"),
        *put(mnt, "mountPath", "/elsewhere"))
    bad("volume owner", "BASELINE_INCONSISTENT:VOLUME_OWNER_NOT_A_SERVICE", *put(mnt, "serviceName", "nobody"))
    bad("volume attachment", "VOLUME_ATTACHMENT", *put(mnt, "serviceId", U1))
    bad("volume twice", "VOLUME_OWNERS", lambda b: env(b)["volumes"].append(copy.deepcopy(v0(b))))
    bad("volume id", "BASELINE_SCHEMA", *put(v0, "id", "x", None))

    def same_id(b):
        a, c = vol(b, "legal"), vol(b, "finance")
        c["id"] = a["id"]
        cfg(b, "finance")["volumeMounts"] = {a["id"]: {"mountPath": "/data"}}
        svc(b, "finance")["volumes"] = [{"id": a["id"], "mountPath": "/data"}]
    bad("volume ids unique", "VOLUME_IDS", same_id)

    def new_id(b):
        old, v = v0(b)["id"], v0(b)
        v["id"] = U1
        cfg(b, "legal")["volumeMounts"] = {U1: {"mountPath": "/data"}}
        svc(b, "legal")["volumes"] = [{"id": U1, "mountPath": "/data"}]
        assert old != U1
    bad("volume id differs", ["legal:mounts", "volume:legal:id"], new_id)

    def no_volume(b):
        i = v0(b)["id"]
        env(b)["volumes"] = [v for v in env(b)["volumes"] if v["id"] != i]
        cfg(b, "legal")["volumeMounts"], svc(b, "legal")["volumes"] = {}, []
    bad("volume set", "VOLUME_OWNERS", no_volume)
    bad("volume staged", "STAGED_VOLUME_CHANGES", *put(v0, "stagedChangeCount", 1, -1))
    bad("volume facts", "VOLUME_FACTS:legal", *put(v0, "region", "us-east4"), *put(v0, "sizeMB", 5001))

    def wrong_path(b):
        v0(b)["mountedOn"]["mountPath"] = "/volume"
        cfg(b, "legal")["volumeMounts"] = {v0(b)["id"]: {"mountPath": "/volume"}}
        svc(b, "legal")["volumes"] = [{"id": v0(b)["id"], "mountPath": "/volume"}]
    bad("volume path", "VOLUME_FACTS:legal", wrong_path)
    # ---- a service's mounts, seen three times
    mounts = lambda b: cfg(b, "legal")["volumeMounts"]  # noqa: E731
    bad("volumeMounts", "BASELINE_VALUE:volumeMounts", lambda b: mounts(b).update(x={"mountPath": "/data"}),
        lambda b: mounts(b)[v0(b)["id"]].update(zz=1), lambda b: mounts(b)[v0(b)["id"]].pop("mountPath"),
        lambda b: mounts(b)[v0(b)["id"]].update(mountPath=5), lambda b: mounts(b)[v0(b)["id"]].update(mountPath=[]),
        lambda b: mounts(b)[v0(b)["id"]].update(mountPath="/x"))
    vols = lambda b: svc(b, "legal")["volumes"]  # noqa: E731
    bad("volumes", "BASELINE_VALUE:volumes", lambda b: vols(b).append(7), lambda b: vols(b)[0].update(zz=1),
        lambda b: vols(b)[0].update(id="x"), lambda b: vols(b)[0].update(mountPath=[]),
        lambda b: vols(b)[0].update(mountPath="/x"))
    bad("mounts agree", "BASELINE_INCONSISTENT:VOLUME_MOUNTS:legal", lambda b: vols(b).append(dict(vols(b)[0])),
        lambda b: vols(b).clear(), lambda b: vols(b)[0].update(mountPath="/volume"))

    def unmounted(b):
        mounts(b).clear()
        vols(b).clear()
    bad("mounted volume", "BASELINE_INCONSISTENT:VOLUME_MOUNTS:legal", unmounted)
    # ---- service identity and state
    name = lambda b: det(b)["service"]  # noqa: E731
    bad("service", "BASELINE_VALUE:service", *put(name, "name", "X", ""), *put(name, "state", 7, "", "a b"))
    bad("service id", "SERVICE_IDS", *put(name, "id", "x"))
    bad("service state differs", ["detection:state"], *put(name, "state", "REMOVED"))
    bad("service state null", ["detection:state-reported"], *put(name, "state", None))

    def same_service_id(b):
        name(b)["id"] = svc(b, "orchestrator")["service"]["id"]
    bad("service ids unique", "SERVICE_IDS", same_service_id)
    bad("service twice", "EXISTING_SERVICE_SET", lambda b: b["services"].append(copy.deepcopy(det(b))))

    def renamed(b):
        i = name(b)["id"]
        name(b)["name"] = "other"
        next(x for x in env(b)["services"] if x["id"] == i)["name"] = "other"
    bad("service set", "EXISTING_SERVICE_SET", renamed)
    # ---- source
    bad("source", "BASELINE_VALUE:source", *put(lambda b: det(b)["config"], "source", {}), *put(src, "repo", None, "x", 5),
        *put(src, "branch", None, "-x", 5), *put(src, "image", None, "UPPER", 5))
    bad("source differs", ["detection:source"], *put(src, "repo", "a/b"), *put(src, "branch", "other"), *put(src, "image", "x"),
        *put(lambda b: det(b)["config"], "source", None))
    # ---- deploy: each key's bad values, and a differing good one
    B = "BASELINE_VALUE:deploy"
    good = {"startCommand": ("BASELINE_VALUE:startCommand", ("A=b", 5, None, "", "/bin/sh", []), "python -m other"),
            "preDeployCommand": (B, (["a", "b"], [], ["A=b"], [5], "A=b", 5, None), "python -m other"),
            "preDeployTimeoutSeconds": (B, (0, 3601, 1.0, True, None), 61),
            "healthcheckPath": (B, ("health", "/../x", "/a/./b", 5, None, "/" + "w" * 129), "/other"),
            "healthcheckTimeout": (B, (0, 3601, True, "5", None, float("inf")), 121),
            "sleepApplication": (B, (0, "false", None), True),
            "restartPolicyType": ("BASELINE_VALUE:restartPolicyType", ("SOMETIMES", 5, None), "NEVER"),
            "restartPolicyMaxRetries": (B, (0, 1001, 1.0, True, None), 4),
            "cronSchedule": (B, (5, None, "* * * *", "* * * * * *", "x * * * *", "60 * * * *", "* 24 * * *", "* * 0 * *",
                                 "* * * 13 *", "* * * * 8", "5-1 * * * *", "*/0 * * * *", "*/60 * * * *", "0,60 * * * *",
                                 "0" + ",0" * 60 + " * * * *"), "*/5 0-3,7 1 1 0"),
            "requiredMountPath": (B, ("/x", 5, None, []), "/volume"),
            "overlapSeconds": (B, (-1, 3601, 0.0, False, None), 1), "drainingSeconds": (B, (-1, 3601, 15.0, True, None), 3600),
            "ipv6EgressEnabled": (B, (0, None), True), "useLegacyStacker": (B, (0, None), True),
            "multiRegionConfig": (B, (None, {}, [], "x", 5, {"X": {"numReplicas": 1}}, {"us-west2": 1}, {"us-west2": {}},
                                      {"us-west2": {"numReplicas": 0}}, {"us-west2": {"numReplicas": 17}},
                                      {"us-west2": {"numReplicas": True}}, {"us-west2": {"numReplicas": 1, "zz": 1}},
                                      {"us-west%d" % i: {"numReplicas": 1} for i in range(9)}),
                                  {"us-west2": {"numReplicas": 16}}),
            "runtime": (B, ("v2", 5, None, ""), "V3")}
    for k, (code, values, other) in good.items():
        bad("deploy." + k, code, *put(dep, k, *values))
        bad("deploy." + k + " differs", ["detection:deploy:" + k], *put(dep, k, other), *drop(dep, k))
    ctn = lambda **c: {"containers": c}  # noqa: E731
    bad("deploy.limitOverride", B, *put(dep, "limitOverride", None, [], 5, ["containers"], {"containers": ["cpu"]}, {}, {"x": 1}, {"containers": None}, ctn(), ctn(zz=1),
                                        ctn(cpu=0), ctn(cpu=33), ctn(cpu=True), ctn(cpu="1"), ctn(cpu=float("nan")),
                                        ctn(memoryBytes=0), ctn(memoryBytes=2 ** 40 + 1), ctn(memoryBytes=1.0),
                                        ctn(memoryBytes=True), dict(ctn(cpu=1), zz=1)))
    bad("deploy.cpu differs", ["detection:deploy:cpu"], *put(dep, "limitOverride", ctn(cpu=0.5, memoryBytes=512000000),
                                                              ctn(memoryBytes=512000000)))
    bad("deploy.memory differs", ["detection:deploy:memoryBytes"], *put(dep, "limitOverride", ctn(cpu=1, memoryBytes=2 ** 40),
                                                                         ctn(cpu=1)))
    # ---- build
    V = "BASELINE_VALUE:build"
    for k, values, other in (("builder", ("MAGIC", 5, None, []), "HEROKU"), ("buildEnvironment", ("V9", 5, None, []), "V3"),
                             ("dockerfilePath", ("../x", "a/./b", 5, None, ""), "b/Dockerfile"),
                             ("nixpacksConfigPath", ("../../x", "a/./b", 5, None, ""), "b.toml"),
                             ("watchPatterns", ("x", None, [5], [[]], [""], ["a", "a"], ["a%d" % i for i in range(65)],
                                                ["NPM_TOKEN=x"], ["w" * 256]), ["services/**"]),
                             ("buildCommand", (5, None, "", "NPM_TOKEN=x npm ci", "a@b", "'x'"), "npm ci"),
                             ("nixpacksVersion", ("latest", 5, None, "1.2.3.4"), "1.30.0"),
                             ("railpackVersion", ("latest", 5, None, ""), "0.3")):
        bad("build." + k, V, *put(bld, k, *values))
        bad("build." + k + " differs", ["detection:build"], *put(bld, k, other), *drop(bld, k))
    # ---- names, staged changes, domains, tcp, deployment
    names = lambda b: det(b)["variableNames"]  # noqa: E731
    bad("names", "BASELINE_VARIABLE_NAME", *put(det, "variableNames", None, "PORT", [5], ["port"], ["W" * 129]))
    bad("names twice", "BASELINE_VARIABLE_NAME_DUPLICATE", lambda b: names(b).append("PORT"))
    bad("names too many", "BASELINE_VARIABLE_NAMES_TOO_MANY", *put(det, "variableNames", ["N%d" % i for i in range(2049)]))
    bad("name missing", ["detection:names-missing:PORT"], lambda b: names(b).remove("PORT"))
    bad("name extra", ["detection:names-extra:NEW"], lambda b: names(b).append("NEW"))
    bad("name order", [], lambda b: names(b).reverse())
    bad("staged changes", "STAGED_CHANGES_PRESENT", *put(det, "stagedChanges", ["PORT"], [{}]))
    dom = lambda b: det(b)["domains"]  # noqa: E731
    bad("domains", "BASELINE_VALUE:domains", *put(dom, "serviceDomains", None, "x.com", [5], ["localhost"], ["x.com:0"],
                                                  ["x.com:65536"], ["x.com:08080"], ["X.com"], ["x.com:1:2"]),
        *put(dom, "customDomains", None, [5]), *put(dom, "zz", []), *drop(dom, "customDomains"))
    bad("domain port 65535", ["detection:domains"], *put(dom, "serviceDomains", ["det.up.railway.app:65535"], []),
        *put(dom, "customDomains", ["other.example.com"]))
    tcp = lambda b: det(b)["tcpProxies"][0]  # noqa: E731
    bad("tcp", "BASELINE_VALUE:tcpProxies", lambda b: det(b)["tcpProxies"].append(7), *put(tcp, "zz", 1), *drop(tcp, "domain"),
        *put(tcp, "domain", "x", 5), *put(tcp, "proxyPort", 0, 65536, "1", 1.0, True),
        *put(tcp, "applicationPort", 0, 65536, "1", True))
    bad("tcp differs", ["detection:tcp"], *put(tcp, "domain", "y.proxy.rlwy.net"), *put(tcp, "proxyPort", 1, 65535),
        *put(tcp, "applicationPort", 8421), lambda b: det(b)["tcpProxies"].clear())
    bad("deployment", "BASELINE_VALUE:latestDeployment", *put(
        det, "latestDeployment", {}, "x", 0, {"id": U1, "status": "SUCCESS"}, {"id": "x", "at": "2026-12-22T10:00:00Z", "status": "SUCCESS"},
        {"id": U1, "at": "x", "status": "SUCCESS"}, {"id": U1, "at": "2019-01-01T00:00:00Z", "status": "SUCCESS"},
        {"id": U1, "at": "2026-02-30T00:00:00Z", "status": "SUCCESS"}, {"id": U1, "at": "2026-12-22T10:00:00Z", "zz": 1, "status": "SUCCESS"},
        *({"id": U1, "at": "2026-12-22T10:00:00Z", "status": x} for x in ("", "success", "S", None, 1, "SUCCESS "))))
    bad("deployment without its status", "BASELINE_FIELD_MISSING:service.latestDeployment.status", *put(
        det, "latestDeployment", {"id": U1, "at": "2026-12-22T10:00:00Z"}))
    bad("deployment with a word nobody listed", "DEPLOYMENT_STATUS_NOT_KNOWN:detection:\"COMPLETED\":ASK_THE_COORDINATOR", *put(
        det, "latestDeployment", {"id": U1, "at": "2026-12-22T10:00:00Z", "status": "COMPLETED"}))
    # round 20: a deployment that did not exist when the export was taken; to the microsecond
    bad("deployment after the export", "BASELINE_DEPLOYMENT_AFTER_THE_EXPORT:detection", *put(
        det, "latestDeployment", {"id": U1, "at": "2026-12-24T18:00:00Z", "status": "SUCCESS"}, {"id": U1, "at": "2026-12-23T17:00:00Z", "status": "SUCCESS"},
        {"id": U1, "at": AFTER_CAPTURE, "status": "SUCCESS"}))
    ld = {"id": U1, "at": "2026-12-22T10:00:00Z", "status": "FAILED"}  # round 23: where the log ends has its place on compliance alone; which place it is, is judged at the freeze (round23b_ended)
    bad("log_ends_at on another service", "BASELINE_VALUE:latestDeployment", *put(det, "latestDeployment", {**ld, "log_ends_at": "config.load"}, {**ld, "log_ends_at": 7}))
    bad("log_ends_at that is no short text", "BASELINE_VALUE:latestDeployment.log_ends_at", *put(lambda b: svc(b, "compliance"), "latestDeployment", *[
        {**ld, "log_ends_at": x} for x in ("", 7, None, ["config.load"], ("in the pull " * 6)[:65], "config.load\n")]))
    bad("log_ends_at", ["compliance:latestDeployment"], *put(lambda b: svc(b, "compliance"), "latestDeployment", {**ld, "log_ends_at": "config.load"},
                                                              {**ld, "log_ends_at": "listening"}, {**ld, "log_ends_at": ("in the pull " * 6)[:64]}))
    bad("deployment differs", ["detection:latestDeployment"], *put(det, "latestDeployment", None, {"id": U1, "at": AT_CAPTURE, "status": "SUCCESS"},
                                                                  {"id": U1, "at": "2026-12-22T10:00:00Z", "status": "CRASHED"}))
    # ---- the plan's own expectations
    bad("owner start", "OWNER_START_COMMAND_PRESENT:legal", lambda b: cfg(b, "legal")["deploy"].update(startCommand="x"))
    admin = "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py "
    bad("admin start", "START_COMMAND_NOT_PLAN:observer",
        lambda b: cfg(b, "observer")["deploy"].update(startCommand="x"),
        lambda b: cfg(b, "observer")["deploy"].update(startCommand=admin + "coordinator"))
    bad("admin start elsewhere", "START_COMMAND_NOT_PLAN:detection", *put(dep, "startCommand", admin + "observer"))
    bad("admin start absent", ["observer:deploy:startCommand"], lambda b: cfg(b, "observer")["deploy"].pop("startCommand"))
    portal = lambda b: svc(b, "client-portal")  # noqa: E731
    pdep = lambda b: cfg(b, "client-portal")["deploy"]  # noqa: E731
    bad("portal", "BASELINE_PORTAL_NOT_EMPTY", lambda b: cfg(b, "client-portal").update(source={"image": "x"}),
        *put(portal, "variableNames", ["PORT"]), *put(lambda b: portal(b)["domains"], "serviceDomains", ["x.com"]),
        *put(lambda b: portal(b)["domains"], "customDomains", ["x.com"]),
        *put(portal, "tcpProxies", [{"domain": "x.y", "proxyPort": 1, "applicationPort": 1}]),
        *put(portal, "latestDeployment", {"id": U1, "at": "2026-12-22T10:00:00Z", "status": "SUCCESS"}),
        lambda b: cfg(b, "client-portal").update(build={"builder": "RAILPACK"}),
        *put(pdep, "healthcheckPath", "/health"), *put(pdep, "runtime", "V3"), *put(pdep, "ipv6EgressEnabled", True))
    bad("portal build absent", ["client-portal:build"], lambda b: cfg(b, "client-portal").update(build={}))
    bad("portal setting absent", ["client-portal:deploy:runtime"], *drop(pdep, "runtime"))
    return R


def admission_rows():
    """Rows for kind 'admission' (production after sitting 1), over the live admission fixture."""
    admin = "/opt/venv/bin/python -I -B /opt/zbm-maintenance/admin_launcher.py "
    return [("unchanged", lambda b: None, "OK"),
            ("owner start allowed", lambda b: cfg(b, "legal")["deploy"].update(startCommand="python -m app"), "OK"),
            ("admin start absent", lambda b: cfg(b, "observer")["deploy"].pop("startCommand"),
             "START_COMMAND_NOT_PLAN:observer"),
            ("admin start elsewhere", lambda b: cfg(b, "legal")["deploy"].update(startCommand=admin + "observer"),
             "START_COMMAND_NOT_PLAN:legal"),
            ("unknown kind", lambda b: ("KIND", "other"), "KIND")]


def new_uuid():
    return str(uuid.uuid4())
