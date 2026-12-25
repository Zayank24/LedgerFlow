from uuid import UUID
from pydantic import BaseModel, Field, field_validator

from backend.core.enums import TxStatus, TxType


#transfer request class containing the data required to submit a transfer
class TransferRequest(BaseModel):
    source_account_id: UUID
    destination_account_id: UUID
    amount_cents: int = Field(gt=0, description="Amount in integer minor units (cents)")
    currency: str = Field(min_length=3, max_length=3, default="CAD")
    idempotency_key: str = Field(min_length=8, max_length=128)

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, v: str) -> str:
        return v.upper()


#transaction read class containing the transaction data returned to clients
class TransactionRead(BaseModel):
    id: UUID
    tx_type: TxType
    status: TxStatus
    currency: str
    amount_cents: int
    idempotency_key: str