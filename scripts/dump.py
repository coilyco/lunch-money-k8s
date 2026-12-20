"""Dump uncategorized transactions as TSV - id, date, amount, payee."""

from datetime import date, timedelta

from lunch_money_mcp.client import LunchMoney


def main() -> None:
    end = date.today()
    start = end - timedelta(days=30)
    every = LunchMoney().all_transactions(start.isoformat(), end.isoformat())
    txns = [t for t in every if not t.get("category_id")]
    for t in sorted(txns, key=lambda x: x.get("payee") or ""):
        print(f"{t['id']}\t{t['date']}\t{t.get('amount')}\t{t.get('payee')}")


if __name__ == "__main__":
    main()
