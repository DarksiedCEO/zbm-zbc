"""The checks this service offers, in the order the client document lists them. One line per wired module."""

from __future__ import annotations

from checks import (
    ai_crawlers, directory_listings, duplicate_listings, feed_pages, profile_posts, question_answers, redirects,
    review_replies, shopping_feed, structured_data,
)

CHECKS = {c.kind: c for c in (
    directory_listings.CHECK, duplicate_listings.CHECK, redirects.CHECK, review_replies.CHECK, shopping_feed.CHECK,
    ai_crawlers.CHECK, feed_pages.CHECK, structured_data.CHECK, question_answers.CHECK, profile_posts.CHECK,
)}
