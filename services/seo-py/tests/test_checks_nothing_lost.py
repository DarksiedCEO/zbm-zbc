"""Every field a module reports is either shown by its check or left out for a written reason. A field added to a module
fails here until somebody decides. That "shown" fields really arrive is proved in each check's own test file."""

from __future__ import annotations

import dataclasses

import pytest

import ai_crawler_gate
import ask_readiness
import citation_audit
import crawl_rules
import duplicate_listings
import feed_page_check
import feed_validator
import gbp_posts
import redirect_planner
import review_responder
import schema_markup
from checks.registry import CHECKS

SHOWN = "shown"
OURS = "the adapter's own constant"
COUNTED = "how many items were judged is shown instead"
REPORTS = {
    "directory-listings": {citation_audit.CitationVerdict: {
        "citation_id": SHOWN, "verdict": SHOWN, "differences": SHOWN, "proposed": SHOWN}},
    "duplicate-listings": {duplicate_listings.PairVerdict: {
        "pair_id": SHOWN, "action": SHOWN, "old_listing": SHOWN,
        "reason": SHOWN,                                    # not for a merge or a move, where it repeats the action
        "is_duplicate": "the action says it", "requires_owner_approval": "the document asks for it every time"}},
    "redirects": {
        redirect_planner.UrlVerdict: {
            "old_url": SHOWN, "state": SHOWN, "action": SHOWN, "target": SHOWN, "reason": SHOWN,
            "hops": "their number is shown; the addresses are in the supplier's own crawl and may be personal"},
        redirect_planner.SitePlan: {
            "site_id": OURS, "urls": SHOWN, "redirects": "the same rows as urls", "for_person": "the same rows as urls",
            "not_found": "the state of each url", "soft_404s": "the state of each url",
            "chains": "the hops of each url", "loops": "the state of each url"},
        redirect_planner.Redirect: {
            "source": "old_url in normal form", "target": SHOWN, "reason": SHOWN, "key": "the supplier's own key",
            "was": "needed for a rollback, and nothing is applied from here", "code": "the document says permanent"}},
    "review-replies": {review_responder.ReplyDraft: {
        "review_id": SHOWN, "reply": SHOWN, "flag_suspected_fake": SHOWN, "route_to_owner": SHOWN, "notes": SHOWN,
        "owner_approval_before_posting": "the document asks for it every time"}},
    "shopping-feed": {
        feed_validator.FeedReport: {
            "store_id": "never given to the module", "status": SHOWN, "reasons": SHOWN, "unmatched_diagnostics": SHOWN,
            "products": SHOWN},
        feed_validator.ProductResult: {
            "row": SHOWN, "offer_id": SHOWN, "verdict": SHOWN, "errors": SHOWN, "reviews": SHOWN, "notices": SHOWN},
        feed_validator.Finding: {"attribute": SHOWN, "text": SHOWN, "code": "the text says it in words"}},
    "ai-crawlers": {
        ai_crawler_gate.GateReport: {
            "config_id": OURS, "verdicts": SHOWN, "handoffs": "the same as each verdict's handoff",
            "network_calls": "always 0", "llm_calls": "always 0"},
        ai_crawler_gate.CrawlerVerdict: {
            "crawler": SHOWN, "finding": SHOWN, "reasons": SHOWN, "blocked_paths": SHOWN, "handoff": SHOWN,
            "notes": SHOWN, "want": "the finding says it", "verdict": "the finding says it",
            "evidence": "it can quote robots.txt or headers, which are not kept"},
        ai_crawler_gate.Handoff: {
            "layers": SHOWN, "crawler": SHOWN, "change": "the finding says it", "to": "SEO-X1 is not connected",
            "requires_approval": "the document asks for it every time", "applied": "always false"}},
    "feed-pages": {
        feed_page_check.PairReport: {"pair_id": SHOWN, "matched_variant": SHOWN, "fields": SHOWN},
        feed_page_check.FieldVerdict: {
            "field": SHOWN, "verdict": SHOWN, "reason": SHOWN, "feed_value": SHOWN, "page_value": SHOWN,
            "evidence": "more page text than the short extract that is kept"}},
    "structured-data": {
        schema_markup.ScriptVerdict: {"index": SHOWN, "verdict": SHOWN, "findings": SHOWN},
        schema_markup.Finding: {"code": SHOWN, "path": SHOWN}},
    "question-answers": {
        ask_readiness.ReadinessReport: {
            "business_id": OURS, "verdicts": SHOWN, "notice": SHOWN, "language": "never given to the module",
            "fixes": "the fix of each verdict", "handoff": "SEO-L1 and SEO-X1 are not connected",
            "writes": "always empty", "network_calls": "always 0", "model_calls": "always 0"},
        ask_readiness.QuestionVerdict: {
            "question_id": SHOWN, "topic": SHOWN, "verdict": SHOWN, "reason": SHOWN, "cited": SHOWN, "fix": SHOWN},
        ask_readiness.Fix: {
            "action": SHOWN, "targets": SHOWN, "fact": SHOWN, "fact_from": SHOWN, "priority": SHOWN}},
    "profile-posts": {
        gbp_posts.DraftReport: {
            "client_id": OURS, "run_refusal": "only without a pack, and one is required",
            "results": SHOWN, "notice": SHOWN, "writes": "always empty", "network_calls": "always 0",
            "model_calls": "always 0",
            "live_posting": "always false"},
        gbp_posts.ItemResult: {"item_id": SHOWN, "outcome": SHOWN, "reason": SHOWN, "draft": SHOWN},
        gbp_posts.Draft: {
            **dict.fromkeys(("kind", "language", "title", "summary", "start", "start_time", "end", "end_time", "cta",
                             "coupon_code", "terms", "redeem_url", "window_start", "window_end",
                             "approver_checks"), SHOWN),
            "client_id": OURS, "item_id": "the finding's own reference",
            "summary_parts": "the summary is shown whole", "facts": "every value shown is the client's own",
            "approval_required": "the document asks for it every time",
            "draft_sha256": "for an approval, and none can be given here yet",
            "free_text_present": "every draft waits for a person anyway"}},
}


REPORTS["site-crawl"] = {
    crawl_rules.Result: {"version": SHOWN, "findings": SHOWN, "not_judged": SHOWN, "looked": SHOWN},
    crawl_rules.Finding: {
        "rule": SHOWN, "url": SHOWN, "wrong": SHOWN, "proof": SHOWN, "pages": SHOWN, "more": SHOWN,
        "do": "the rule's own instruction, shown once for the rule"},
    crawl_rules.NotJudged: {"rule": SHOWN, "reason": SHOWN, "count": SHOWN, "examples": SHOWN},
    crawl_rules.Looked: {
        "rule": SHOWN, "state": SHOWN, "judged": SHOWN, "not_judged": SHOWN, "found": SHOWN, "not_listed": SHOWN}}


def test_every_check_is_accounted_for():
    assert set(REPORTS) == {*CHECKS, "site-crawl"}


@pytest.mark.parametrize(("kind", "report"), [(k, r) for k, reports in REPORTS.items() for r in reports])
def test_every_field_is_shown_or_left_out_for_a_reason(kind, report):
    said = REPORTS[kind][report]
    assert set(said) == {f.name for f in dataclasses.fields(report)}
    assert all(why == SHOWN or len(why) > 7 for why in said.values())
