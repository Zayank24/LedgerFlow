"""Shared enum values for account state, transaction flow, and ledger entries."""

from enum import StrEnum

#user account status
class AccountStatus(StrEnum):
    UNVERIFIED = "unverified"
    VERIFIED = "verified"
    UNDER_REVIEW = "under_review"
    FROZEN = "frozen"
    CLOSED = "closed"

# all users are either a customer or an admin
class UserRole(StrEnum):
    CUSTOMER = "customer"
    ADMIN = "admin"

# transaction type
class TxType(StrEnum):
    DEPOSIT = "deposit"
    WITHDRAWAL = "withdrawal"
    TRANSFER = "transfer"
    COMPENSATION = "compensation"

#transaction status
class TxStatus(StrEnum):
    PENDING = "pending"
    UNDER_REVIEW = "under_review"
    APPROVED = "approved"
    POSTED = "posted"
    REJECTED = "rejected"
    FAILED = "failed"

#risk decision based on regression model
class RiskDecision(StrEnum):
    APPROVE = "approve"
    REVIEW = "review"
    REJECT = "reject"

#entry type
class EntrySide(StrEnum):
    DEBIT = "debit"
    CREDIT = "credit"