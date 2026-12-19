"""Alert diffing: every transition produces exactly the event a trader needs."""

from signals import alerts


def state(sleeves, price=100.0, as_of="2026-12-19T12:00:00+00:00"):
    return {"as_of": as_of, "risk": 0.005, "recent_trades": [],
            "coins": {"BTCUSDT": {"price": price, "bias": "LONG", "net_leverage": 0.1,
                                  "sleeves": sleeves}}}


def sleeve(state_, stop=None, dist=0.05, entry=100.0):
    s = {"label": "4h EMA trend (40/60)", "state": state_}
    if state_ != "FLAT":
        s.update(stop=stop, stop_dist_pct=dist, entry_price=entry)
    return s


def test_first_run_sends_nothing():
    assert alerts.diff(None, state({"trend": sleeve("LONG", 95)})) == []


def test_entry_carries_stop_and_size():
    ev = alerts.diff(state({"trend": sleeve("FLAT")}), state({"trend": sleeve("LONG", 95)}))
    assert [e["kind"] for e in ev] == ["ENTER"]
    assert ev[0]["stop"] == 95 and abs(ev[0]["leverage_at_risk"] - 0.1) < 1e-12
    assert "ENTER LONG" in alerts.describe(ev[0])


def test_exit_reports_the_trade():
    new = state({"trend": sleeve("FLAT")})
    new["recent_trades"] = [{"symbol": "BTCUSDT", "strategy": "trend", "exit_price": 94.0,
                             "reason": "stop", "r": -1.02}]
    ev = alerts.diff(state({"trend": sleeve("SHORT", 105)}), new)
    assert ev[0]["kind"] == "EXIT" and ev[0]["side"] == "SHORT" and ev[0]["result_r"] == -1.02


def test_flip_and_small_vs_large_stop_moves():
    ev = alerts.diff(state({"trend": sleeve("LONG", 95)}), state({"trend": sleeve("SHORT", 105)}))
    assert ev[0]["kind"] == "FLIP" and ev[0]["side"] == "SHORT"
    tiny = alerts.diff(state({"trend": sleeve("LONG", 95.0)}), state({"trend": sleeve("LONG", 95.2)}))
    assert tiny == []                                  # 0.2% of price: not worth a ping
    big = alerts.diff(state({"trend": sleeve("LONG", 95.0)}), state({"trend": sleeve("LONG", 97.0)}))
    assert [e["kind"] for e in big] == ["STOP"] and big[0]["old_stop"] == 95.0


def test_unchanged_flat_is_silent():
    assert alerts.diff(state({"trend": sleeve("FLAT")}), state({"trend": sleeve("FLAT")})) == []


def test_ntfy_headline_is_glanceable():
    ev = [{"kind": "STOP", "symbol": "BTCUSDT", "side": "SHORT"},
          {"kind": "ENTER", "symbol": "ETHUSDT", "side": "LONG"}]
    assert alerts.ntfy_title(ev) == "ETH ENTER LONG · BTC move stop"
    assert alerts.ntfy_title([]) == "Marriot test alert"
