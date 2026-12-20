"""Shared offline helpers for the Gate 5 sitting-runner tests (no TestCase here). Synthetic data only."""
import sitting_runner as sr

IMAGE = 'a' * 64


def chain_pass(run_dir, plan_path, *names, images=None):
    """Record a legitimate begun-and-passed history for `names` in a bound run (creating the manifest if needed).

    This stands in for earlier steps a test does not exercise; it goes through the runner's own chained,
    run-bound record writer, so the result is indistinguishable from a real history of this run and nothing else.
    """
    run, frozen, plan_sha, code = sr.open_run(run_dir, plan_path, create=True)
    if run is None:
        m, m_sha = sr.create_manifest(run_dir, plan_sha, frozen, code)
        run = sr.Run(run_dir, m, m_sha, [])
    for n in names:
        run.append(n, 'UNKNOWN')
        facts = None
        if n == 'production-branch-repoint':
            facts = {'images': images or {s: IMAGE for s in sr.pt.REPO_SOURCED}}
        run.append(n, 'PASS', facts=facts)
    return run
