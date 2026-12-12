"""Falcon sweep C6-01 contract check (docs/rr/contracts/coverage-means-ran.md): both sides give the same reason for a
fed-but-not-run check, the orchestrator applies it to the scan result, and the contract names every check file."""

from __future__ import annotations

import re
from pathlib import Path

import rr_report

REPO = Path(__file__).resolve().parents[3]
GO = REPO / "services" / "orchestrator-go" / "internal" / "orchestrator"
CONTRACT = REPO / "docs" / "rr" / "contracts" / "coverage-means-ran.md"


def test_the_go_reason_is_the_report_reason():
    src = (GO / "coverage_honest.go").read_text(encoding="utf-8")
    (go_text,) = re.findall(r'^const NotRunWhy = "([^"]*)"$', src, re.M)
    assert go_text == rr_report.NOT_RUN_WHY


def test_the_orchestrator_passes_the_corrected_coverage_on():
    src = (GO / "orchestrator.go").read_text(encoding="utf-8")
    assert "honestCoverage(src.coverage, src.covered, agentsRun)" in src
    assert "StoreCoverage: coverage," in src and "StoreCoverage: src.coverage" not in src


def test_the_contract_names_every_check_and_each_exists():
    text = CONTRACT.read_text(encoding="utf-8")
    paths = re.findall(r"`(services/[^`]+_test\.go|services/[^`]+\.py)`", text)
    assert len(paths) >= 4
    for p in paths:
        assert (REPO / p).is_file(), p
