"""Round 23 (rt-nemesis shapes.py of round 19): production does not look exactly like the export the plan was made for. A sitting and an admission run frozen from a production with
all these differences at once (26 of its 27; the names of retired paths, which the plan deletes, are not among them: the test's own model of Railway does not delete them) go through to the end, by the real commands: none of them is a refusal in the middle of a sitting. Synthetic data only."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parents[1] / "deploy/gate5"))
sys.path.insert(0, str(TESTS))
import test_gate5_runner2_round12 as r12  # noqa: E402

FOUR = ("detection", "ledger", "orchestrator", "stripe-gateway")
REAL = r12.live_shape_export


def another_shape(b):
    of = {s["service"]["name"]: s for s in b["services"]}
    deploy = lambda n: of[n]["config"]["deploy"]  # noqa: E731

    def names(n, *more):
        of[n]["variableNames"] = sorted({*of[n]["variableNames"], *more})
    of["legal"]["domains"]["customDomains"].append("legal.example.com")
    of["ledger"]["tcpProxies"].append({"domain": "x.proxy.rlwy.net", "proxyPort": 12345, "applicationPort": 8090})
    for n in FOUR:
        of[n]["config"]["build"] = {"builder": "DOCKERFILE", "buildEnvironment": "V3", "dockerfilePath": "services/x/Dockerfile", "watchPatterns": ["services/x/**"]}
        of[n]["config"]["source"]["branch"] = "production"
    b["environment"].update(region="us-west2", buckets=[], sharedVariableNames=["A_B"])
    b["environment"]["project"].update(workspaceName="ws")
    b["environment"]["environment"].update(isEphemeral=False)
    for v in b["environment"]["volumes"]:
        v.update(name="data", state="READY")
    for s in b["services"]:
        s["service"].update(state="ACTIVE")
    deploy("backup-trigger").update(cronSchedule="0 11 * * *")
    deploy("legal").update(limitOverride={"containers": {"cpu": 8, "memoryBytes": 8000000000}})
    deploy("ledger").update(restartPolicyType="ON_FAILURE", restartPolicyMaxRetries=10)
    for n in ("coordinator", "observer", "backup-trigger"):
        deploy(n).pop("startCommand", None)
    for n in ("coordinator", "observer", "backup-trigger", "compliance"):
        of[n]["config"].update(source=None)
    deploy("coordinator").update(healthcheckPath="/x", healthcheckTimeout=300)
    deploy("detection").update(preDeployCommand=["python -m x"])
    deploy("seo").update(multiRegionConfig={"us-west2": {"numReplicas": 1}}, runtime="V2")
    deploy("orchestrator").update(sleepApplication=True)
    of["client-portal"]["config"].update(build={})
    for n in ("legal", "finance", "seo", "ledger", "detection", "orchestrator", "coordinator", "observer"):
        names(n, "EXTRA_ONE")
    names("compliance", "COMPLIANCE_CALLER_TOKENS", "RAILWAY_DOCKERFILE_PATH")
    names("legal", "LEGAL_COMPLIANCE_URL", "RAILWAY_DOCKERFILE_PATH")
    names("seo", "SEO_COMPLIANCE_URL")
    names("finance", "FIN_COMPLIANCE_URL")
    names("coordinator", "BACKUP_B2_KEY_ID", "BACKUP_B2_APPLICATION_KEY", "BACKUP_RESTIC_PASSWORD")
    names("ledger", "RAILWAY_DOCKERFILE_PATH", "LEDGER_DATA_DIR")
    # round 28: never BACKUP_COORD_TOKEN here, nor LEDGER_SERVICE_URL on compliance: a one-time step was started then (credential_plan.WITNESS)
    names("detection", "DETECTION_LEDGER_TOKEN")
    return b


class AnotherShape(r12.WalkThroughLiveShape):
    def setUp(self):
        def shaped(*a, **k):
            b, more = REAL(*a, **k)
            return another_shape(b), more
        self.enterContext(patch.object(r12, "live_shape_export", shaped))
        super().setUp()


for _n in [n for n in dir(AnotherShape) if n.startswith("test_") and n != "test_full_run"]:
    setattr(AnotherShape, _n, None)
del _n


if __name__ == "__main__":
    unittest.main()
