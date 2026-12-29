"""Validated request and response shapes for deposit and transfer operations.

Used by backend/services/transaction_service.py and the transaction router;
field names mirror the JSON payloads sent by frontend/app/TransactionForms.tsx.
"""

from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from backend.core.enums import TxStatus, TxType


# Transfer request containing the source and destination accounts.
class TransferRequest(BaseModel):
    source_account_id: UUID
    destination_account_id: UUID
    amount_cents: int = Field(
        gt=0,
        description="Amount in integer minor units (cents)",
    )
    currency: str = Field(min_length=3, max_length=3, default="CAD")
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        """Normalize currency codes before comparing account currencies."""
        return value.upper()


# Deposit request containing only the destination account.
class DepositRequest(BaseModel):
    destination_account_id: UUID
    amount_cents: int = Field(
        gt=0,
        description="Amount in integer minor units (cents)",
    )
    currency: str = Field(min_length=3, max_length=3, default="CAD")
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        """Normalize currency codes before comparing account currencies."""
        return value.upper()


# Transaction data returned to API clients.
class TransactionRead(BaseModel):
    """Transaction fields returned by deposit and transfer endpoints."""

    id: UUID
    tx_type: TxType
    status: TxStatus
    source_account_id: UUID | None = None
    destination_account_id: UUID | None = None
    currency: str
    amount_cents: int
    idempotency_key: str
