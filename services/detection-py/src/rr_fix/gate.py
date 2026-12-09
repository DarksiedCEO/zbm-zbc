"""The human-approval token for fix plans: the repo's ``FounderGate`` pattern (creative-py / bizdev-py ``founder.py``).

Approving a plan and recording that a person applied it need a SEPARATE secret from the service bearer token, so a
caller that merely has API access (orchestrator-go) can neither approve a store change nor claim one was made.

Fail closed:
- no token configured, or configured equal to the service token -> every approval refused (APPROVAL_NOT_CONFIGURED);
- header missing -> APPROVAL_TOKEN_REQUIRED; wrong or non-ASCII (``compare_digest`` TypeError) ->
  APPROVAL_TOKEN_INVALID, never a 500.

Configuration: ``RR_FIX_APPROVAL_TOKEN_FILE`` names the token file under the repo's ``*_FILE`` rules
(``store_connector.config.read_secret_file``: absolute path, regular file, no symlink, owned by the service user, mode
0600/0400). Read once, when the service starts.

Limitation (stated): this is one shared approval secret, not a per-person signature. The approval record names the
approver reference the caller supplies; nothing here proves which person held the token. Moving approvals to signed,
per-person credentials is the upgrade path (as for every FounderGate in the repo).
"""

from __future__ import annotations

import hmac
from collections.abc import Mapping
from dataclasses import dataclass

from store_connector.config import read_secret_file
from store_connector.reasons import StoreError

from .errors import FixError

HEADER = "X-Andre-Approval-Token"
ENV_TOKEN_FILE = "RR_FIX_APPROVAL_TOKEN_FILE"


@dataclass(frozen=True)
class ApprovalGate:
    """Holds the approval token (or None: not configured) and checks a supplied one against it."""

    token: str | None

    def __repr__(self) -> str:
        return f"ApprovalGate(configured={self.configured})"

    @classmethod
    def build(cls, approval_token: str | None, service_token: str | None) -> "ApprovalGate":
        """A gate for ``approval_token``; not configured when it is empty or equal to the service token."""
        if not approval_token or approval_token == service_token:
            return cls(None)
        return cls(approval_token)

    @classmethod
    def from_env(cls, env: Mapping[str, str], service_token: str | None) -> "ApprovalGate":
        """The gate from ``RR_FIX_APPROVAL_TOKEN_FILE``; unset or unreadable: not configured (fail closed)."""
        path = (env.get(ENV_TOKEN_FILE) or "").strip()
        if not path:
            return cls(None)
        try:
            secret = read_secret_file(path)
        except StoreError:
            return cls(None)
        return cls.build(secret.reveal(), service_token)

    @property
    def configured(self) -> bool:
        """True when approvals are possible at all."""
        return self.token is not None

    def verify(self, supplied: str | None) -> None:
        """Return when ``supplied`` is the approval token; otherwise raise FixError."""
        if self.token is None:
            raise FixError("APPROVAL_NOT_CONFIGURED")
        if not supplied:
            raise FixError("APPROVAL_TOKEN_REQUIRED")
        try:
            ok = hmac.compare_digest(supplied, self.token)
        except TypeError:
            ok = False
        if not ok:
            raise FixError("APPROVAL_TOKEN_INVALID")
