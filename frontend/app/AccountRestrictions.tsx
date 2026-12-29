import { formatCAD } from "./api";
import type { Account } from "./api";

export default function AccountRestrictions({
  account,
}: {
  account: Account;
}) {
  const policy = account.permissions;

  if (!policy) {
    return (
      <p className="mt-4 text-xs text-gray-500">
        Account permissions unavailable.
      </p>
    );
  }

  const operations = [
    {
      name: "Deposits",
      allowed: policy.allow_deposit,
      limit: policy.max_deposit_cents
    },
    {
      name: "Transfers",
      allowed: policy.allow_transfer,
      limit: policy.max_transfer_cents
    },
    {
      name: "Withdrawals",
      allowed: policy.allow_withdraw,
      limit: policy.max_withdraw_cents
    }
  ];

  return (
    <div className="mt-5 border-t border-gray-200 pt-4">

      <h4 className="text-sm font-medium mb-3">
        Account permissions
      </h4>

      <div className="space-y-2">
        {operations.map((operation) => (
          <div
            key={operation.name}
            className="flex justify-between text-sm"
          >
            <span className="text-gray-600">
              {operation.name}
            </span>

            <span className={
              operation.allowed
                ? "text-green-700"
                : "text-red-600"
            }>
              {operation.allowed
                ? operation.limit === null
                  ? "Allowed"
                  : `Up to ${formatCAD(operation.limit)}`
                : "Blocked"}
            </span>
          </div>
        ))}
      </div>

      <p className="mt-4 text-xs text-gray-500">
        Daily volume cap: {
          policy.daily_volume_cap_cents === null
            ? "No configured limit"
            : formatCAD(policy.daily_volume_cap_cents)
        }
      </p>

      <p className="mt-2 text-xs text-gray-500">
        Additional balance and risk checks apply.
      </p>
    </div>
  );
}