"""Verifies the exact order calls the bot uses, on TESTNET, before you trust it."""
import time

from .paper import fmt_price


def run(client, symbol, roundtrip=False):
    pr = client.product_map([symbol])[symbol]
    pid, tick = pr["id"], pr["tick_size"]
    tk = client.ticker(symbol)
    mark = float(tk.get("mark_price") or tk.get("close"))
    print(f"[1] {symbol}: product_id={pid} contract_value={pr['contract_value']} tick={tick} "
          f"settling={pr['settling']} mark={mark}")
    print(f"[2] balances: {client.wallet_balances()}")
    print(f"[3] positions call ok: {len(client.positions() or [])} open")
    client.set_leverage(pid, 3)
    print("[4] set_leverage ok")

    px = fmt_price(mark * 0.5, tick)
    o = client.place_order(pid, 1, "buy", "limit_order", limit_price=px, time_in_force="gtc",
                           client_order_id=f"cqsmoke{int(time.time())}")
    print(f"[5] far-from-market limit order placed: id={o.get('id')} state={o.get('state')}")
    ids = [str(x["id"]) for x in client.get_orders(pid)]
    assert str(o["id"]) in ids, "order not visible in open orders"
    client.cancel_order(pid, o["id"])
    time.sleep(1)
    assert str(o["id"]) not in [str(x["id"]) for x in client.get_orders(pid)], "cancel failed"
    print("[6] order visible in open orders and cancelled: ok")

    if not roundtrip:
        print("\nBasic smoke test passed. Run with --roundtrip to also test market entry + stop + close.")
        return
    print("[7] roundtrip: market buy 1 contract")
    client.place_order(pid, 1, "buy", "market_order", client_order_id=f"cqrt{int(time.time())}e")
    time.sleep(2)
    pos = [p for p in client.positions() if int(p["product_id"]) == pid]
    assert pos and float(pos[0]["size"]) != 0, "no position after market order"
    print(f"    position: size={pos[0]['size']} entry={pos[0].get('entry_price')}")
    stop = client.place_order(pid, 1, "sell", "market_order", stop_price=fmt_price(mark * 0.6, tick),
                              stop_order_type="stop_loss_order", reduce_only=True,
                              client_order_id=f"cqrt{int(time.time())}s")
    print(f"[8] stop-loss order placed: id={stop.get('id')}")
    client.cancel_order(pid, stop["id"])
    client.place_order(pid, 1, "sell", "market_order", reduce_only=True,
                       client_order_id=f"cqrt{int(time.time())}x")
    time.sleep(2)
    left = [p for p in client.positions() if int(p["product_id"]) == pid and float(p["size"]) != 0]
    assert not left, "position still open!"
    print("[9] closed; position flat. Roundtrip passed.")
