"""Coverage reporting and paging - no live API."""

import httpx
import pytest

from lunch_money_mcp import server
from lunch_money_mcp.client import LunchMoney


def _client(handler) -> LunchMoney:
    client = LunchMoney.__new__(LunchMoney)
    client.version = "v1"
    client._http = httpx.Client(base_url="https://x.test", transport=httpx.MockTransport(handler))
    return client


def _ledger(size: int, page: int):
    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", 0))
        rows = [
            {"id": i, "date": "2026-01-01", "amount": "1.00", "category_id": 7}
            for i in range(offset, min(offset + page, size))
        ]
        return httpx.Response(200, json={"transactions": rows, "has_more": offset + page < size})

    return handler


def test_summary_totals_every_page(monkeypatch):
    monkeypatch.setattr(server, "_client", _client(_ledger(5, 2)))
    summary = server.spending_summary("2026-01-01", "2026-01-31")
    assert summary["total"] == 5.0
    assert summary["transaction_count"] == 5


def test_list_states_coverage_ahead_of_the_rows(monkeypatch):
    monkeypatch.setattr(server, "_client", _client(_ledger(5, 2)))
    result = server.list_transactions("2026-01-01", "2026-01-31")
    assert list(result)[-1] == "transactions"
    assert (result["scanned"], result["has_more"], result["next_offset"]) == (2, True, 2)
    assert "partial" in result["warning"]
    last = server.list_transactions("2026-01-01", "2026-01-31", offset=4)
    assert (last["has_more"], last["next_offset"]) == (False, None)
    assert "warning" not in last


def test_a_filtered_page_says_what_it_scanned(monkeypatch):
    monkeypatch.setattr(server, "_client", _client(_ledger(5, 2)))
    result = server.list_transactions("2026-01-01", "2026-01-31", uncategorized_only=True)
    assert (result["scanned"], result["returned"], result["has_more"]) == (2, 0, True)


def test_an_empty_page_that_claims_more_is_an_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"transactions": [], "has_more": True})

    with pytest.raises(RuntimeError, match="every transaction"):
        _client(handler).all_transactions("2026-01-01", "2026-01-31")


@pytest.mark.parametrize("read", ["categories", "tags", "assets", "crypto", "plaid_accounts"])
def test_an_error_answered_with_200_is_not_an_empty_list(read):
    client = _client(lambda request: httpx.Response(200, json={"error": "token expired"}))
    with pytest.raises(RuntimeError, match="token expired"):
        getattr(client, read)()


def test_an_empty_list_is_still_empty():
    client = _client(lambda request: httpx.Response(200, json=[]))
    assert client.tags() == []


def test_summary_adds_the_primary_currency_amount(monkeypatch):
    rows = [{"amount": "10.00", "to_base": 7.5}, {"amount": "2.00", "to_base": None}]

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"transactions": rows, "has_more": False})

    monkeypatch.setattr(server, "_client", _client(handler))
    assert server.spending_summary("2026-01-01", "2026-01-31")["total"] == 9.5
