"""Build the self-contained dashboard page.

    python -m dashboard.build           # writes docs/index.html

Plain HTML + inline SVG + a little vanilla JS (hover readouts and the position
calculator). No external requests, so it works from GitHub Pages, from a
file:// path, or as an attachment. Reads only data/reports/*.json, which
research.portfolio, research.sweep and signals.live write.

Colour roles (validated with the dataviz palette checker, light and dark):
series-1/2/3 are identity (book, BTC, ETH); long/short is polarity, so it uses
the diverging blue/red pair and ALWAYS ships with the word LONG/SHORT or a
triangle shape, so colour never carries the meaning alone.
"""

import datetime as dt
import html
import json
import math

import pandas as pd

from pipeline import config
from research import common

OUT = config.DOCS / "index.html"
W, H = 880, 300
M = {"l": 64, "r": 70, "t": 16, "b": 30}

CSS = """
:root{color-scheme:light;--surface:#fcfcfb;--plane:#f4f4f1;--ink:#0b0b0b;--ink-2:#52514e;
--muted:#898781;--grid:#e1e0d9;--axis:#c3c2b7;--border:rgba(11,11,11,.10);
--series-1:#2a78d6;--series-2:#eb6834;--series-3:#1baf7a;--long:#2a78d6;--short:#e34948;
--neutral:#f0efec;--warning:#fab219}
@media (prefers-color-scheme:dark){:root:not([data-theme=light]){color-scheme:dark;
--surface:#1a1a19;--plane:#0d0d0d;--ink:#fff;--ink-2:#c3c2b7;--muted:#898781;--grid:#2c2c2a;
--axis:#383835;--border:rgba(255,255,255,.10);--series-1:#3987e5;--series-2:#d95926;
--series-3:#199e70;--long:#3987e5;--short:#e66767;--neutral:#383835}}
*{box-sizing:border-box}
body{margin:0;background:var(--plane);color:var(--ink);font:14px/1.45 system-ui,-apple-system,
"Segoe UI",Roboto,sans-serif}
main{max-width:960px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 2px}h2{font-size:16px;margin:32px 0 8px}
.sub{color:var(--ink-2);margin:0 0 16px}
.card{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:16px;
margin:12px 0}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:12px}
@media (max-width:760px){.grid2{grid-template-columns:1fr}}
.coin h3{margin:0;font-size:16px;display:flex;justify-content:space-between;align-items:baseline}
.price{font-size:26px;font-weight:600;font-variant-numeric:tabular-nums}
.meta{color:var(--ink-2);font-size:12.5px}
.bias{display:inline-block;font-weight:700;padding:2px 10px;border-radius:999px;margin:8px 0;
border:1.5px solid currentColor}
.LONG{color:var(--long)}.SHORT{color:var(--short)}.FLAT,.MIXED{color:var(--muted)}
.sleeve{border-top:1px solid var(--border);padding:8px 0;font-size:13px}
.sleeve b{font-weight:600}.sleeve .trig{color:var(--ink-2);font-size:12.5px}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;font-size:13px}
th,td{text-align:right;padding:5px 8px;border-bottom:1px solid var(--border)}
th:first-child,td:first-child,td.t,th.t{text-align:left}th{color:var(--ink-2);font-weight:600}
tr.hl td{background:var(--neutral);font-weight:600}
.pos{}.neg{}
svg text{fill:var(--muted);font-size:11px}
svg .lbl{fill:var(--ink-2);font-size:11.5px}
.legend{display:flex;gap:16px;font-size:12.5px;color:var(--ink-2);margin:4px 0 0}
.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;vertical-align:middle;
margin-right:6px}
.tip{position:fixed;pointer-events:none;background:var(--surface);border:1px solid var(--border);
border-radius:8px;padding:6px 9px;font-size:12px;box-shadow:0 2px 10px rgba(0,0,0,.12);
display:none;z-index:9;font-variant-numeric:tabular-nums;white-space:nowrap}
.chartwrap{position:relative}
input{font:inherit;padding:4px 8px;border:1px solid var(--border);border-radius:6px;
background:var(--plane);color:var(--ink);width:120px}
.note{color:var(--ink-2);font-size:12.5px}
details summary{cursor:pointer;color:var(--ink-2)}
.warn{border-left:3px solid var(--warning);padding-left:10px}
#stale{display:none;border:1.5px solid var(--warning);background:var(--surface);border-radius:10px;
padding:10px 14px;margin:0 0 12px;font-weight:600}
.ev{font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;white-space:pre-wrap;margin:0;
padding:8px 0;border-bottom:1px solid var(--border);color:var(--ink-2)}
"""

JS = r"""
const tip=document.querySelector('.tip');
document.querySelectorAll('svg[data-hover]').forEach(svg=>{
  const pts=JSON.parse(svg.dataset.hover);const line=svg.querySelector('.xhair');
  const wrap=svg.getBoundingClientRect.bind(svg);
  svg.addEventListener('mousemove',e=>{
    const r=wrap();const x=(e.clientX-r.left)*(svg.viewBox.baseVal.width/r.width);
    let lo=0,hi=pts.length-1;while(hi-lo>1){const m=(lo+hi)>>1;if(pts[m][0]<x)lo=m;else hi=m}
    const p=(x-pts[lo][0]<pts[hi][0]-x)?pts[lo]:pts[hi];
    line.setAttribute('x1',p[0]);line.setAttribute('x2',p[0]);line.style.display='';
    tip.innerHTML=p[1];tip.style.display='block';
    tip.style.left=Math.min(e.clientX+14,innerWidth-tip.offsetWidth-8)+'px';
    tip.style.top=(e.clientY+14)+'px';});
  svg.addEventListener('mouseleave',()=>{tip.style.display='none';line.style.display='none'});
});
function calc(){
  const acct=+document.getElementById('acct').value||0;
  const risk=(+document.getElementById('risk').value||0)/100;
  document.querySelectorAll('tr[data-dist]').forEach(tr=>{
    const dist=+tr.dataset.dist,price=+tr.dataset.price,side=+tr.dataset.side;
    const notional=dist>0?acct*risk/dist:0;const lev=acct>0?notional/acct:0;
    // isolated margin posted = notional/levIso; choose isolated leverage so liq sits
    // beyond the stop with a 50% buffer: liq distance = 1.5*dist -> L = 1/(1.5*dist+mmr)
    const iso=Math.max(1,Math.floor(1/(1.5*dist+0.004)));
    const liq=side>0?price*(1-1/iso+0.004):price*(1+1/iso-0.004);
    const f=(v,d=0)=>v.toLocaleString(undefined,{maximumFractionDigits:d,minimumFractionDigits:d});
    tr.querySelector('.n').textContent='$'+f(notional);
    tr.querySelector('.q').textContent=f(notional/price,price>1000?4:2);
    tr.querySelector('.l').textContent=f(lev,2)+'x';
    tr.querySelector('.m').textContent=iso+'x  ($'+f(notional/iso)+')';
    tr.querySelector('.lq').textContent=f(liq,price>1000?0:2);
    tr.querySelector('.rk').textContent='$'+f(acct*risk);
  });}
document.querySelectorAll('#acct,#risk').forEach(i=>i.addEventListener('input',calc));calc();
{const b=document.getElementById('stale');const age=(Date.now()-Date.parse(b.dataset.asof))/36e5;
 if(age>6){b.style.display='block';b.querySelector('span').textContent=Math.floor(age);}}
"""


def esc(x):
    return html.escape(str(x))


def pct(x, d=1, sign=False):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return "–"
    return f"{x:+.{d}%}" if sign else f"{x:.{d}%}"


def num(x, d=2):
    if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
        return "–"
    return f"{x:,.{d}f}"


def fmt_px(p):
    return f"{p:,.0f}" if p >= 1000 else f"{p:,.2f}"


# ---------------------------------------------------------------------------
# SVG
# ---------------------------------------------------------------------------

def nice_ticks(lo, hi, n=5, log=False):
    if log:
        ticks, base = [], 10 ** math.floor(math.log10(lo))
        for mult in (1, 2, 5):
            pass
        k = base
        while k <= hi * 1.0001:
            for m in (1, 2, 5):
                v = k * m
                if lo <= v <= hi:
                    ticks.append(v)
            k *= 10
        if len(ticks) > 7:
            ticks = [t for t in ticks if str(t).lstrip("0.").startswith("1")]
        return ticks
    span = hi - lo
    step = 10 ** math.floor(math.log10(span / n))
    for m in (1, 2, 2.5, 5, 10):
        if span / (step * m) <= n:
            step *= m
            break
    first = math.ceil(lo / step) * step
    return [first + i * step for i in range(int((hi - first) / step) + 1)]


def line_chart(series, *, log=False, y_fmt=lambda v: f"{v:,.0f}", markers=(), hlines=(),
               vline=None, height=H, area=False, hover_fmt=None):
    """series: list of (label, css_var, pd.Series). One y-axis, always."""
    idx = series[0][2].index
    x0, x1 = idx[0].value, idx[-1].value
    vals = pd.concat([s for _, _, s in series]).dropna()
    extra = [h[0] for h in hlines] + [m[1] for m in markers]
    lo, hi = min(vals.min(), *extra) if extra else vals.min(), max(vals.max(), *extra) if extra else vals.max()
    if area:
        hi = max(hi, 0)
    pad = (hi - lo) * 0.04 if not log else 0
    lo, hi = (lo - pad, hi + pad) if not log else (lo * 0.92, hi * 1.08)
    f = (lambda v: math.log(v)) if log else (lambda v: v)
    pw, ph = W - M["l"] - M["r"], height - M["t"] - M["b"]
    X = lambda t: M["l"] + (t.value - x0) / (x1 - x0) * pw
    Y = lambda v: M["t"] + (f(hi) - f(v)) / (f(hi) - f(lo)) * ph
    out = []
    for t in nice_ticks(lo, hi, log=log):
        y = Y(t)
        out.append(f'<line x1="{M["l"]}" x2="{W - M["r"]}" y1="{y:.1f}" y2="{y:.1f}" '
                   f'stroke="var(--grid)" stroke-width="1"/>'
                   f'<text x="{M["l"] - 8}" y="{y + 4:.1f}" text-anchor="end">{esc(y_fmt(t))}</text>')
    years = pd.date_range(idx[0].normalize(), idx[-1], freq="YS") if (idx[-1] - idx[0]).days > 500 \
        else pd.date_range(idx[0].normalize(), idx[-1], freq="MS")
    for t in years:
        if t < idx[0]:
            continue
        x = X(t)
        label = t.strftime("%Y") if (idx[-1] - idx[0]).days > 500 else t.strftime("%b")
        out.append(f'<text x="{x:.1f}" y="{height - 10}" text-anchor="middle">{label}</text>'
                   f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{height - M["b"]}" y2="{height - M["b"] + 4}" '
                   f'stroke="var(--axis)"/>')
    out.append(f'<line x1="{M["l"]}" x2="{W - M["r"]}" y1="{height - M["b"]}" y2="{height - M["b"]}" '
               f'stroke="var(--axis)"/>')
    if vline is not None:
        t, text = vline
        x = X(t)
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{M["t"]}" y2="{height - M["b"]}" '
                   f'stroke="var(--ink-2)" stroke-dasharray="3 3"/>'
                   f'<text class="lbl" x="{x + 6:.1f}" y="{M["t"] + 12}">{esc(text)}</text>')
    for level, css, text in hlines:
        y = Y(level)
        out.append(f'<line x1="{M["l"]}" x2="{W - M["r"]}" y1="{y:.1f}" y2="{y:.1f}" stroke="var({css})" '
                   f'stroke-width="1.5" stroke-dasharray="5 4"/>'
                   f'<text class="lbl" x="{W - M["r"] + 4}" y="{y + 4:.1f}">{esc(text)}</text>')
    ends = []
    for label, css, s in series:
        s = s.dropna()
        pts = " ".join(f"{X(t):.1f},{Y(v):.1f}" for t, v in s.items())
        if area:
            base = Y(0)
            out.append(f'<polygon points="{X(s.index[0]):.1f},{base:.1f} {pts} {X(s.index[-1]):.1f},{base:.1f}" '
                       f'fill="var({css})" fill-opacity=".18" stroke="none"/>')
        out.append(f'<polyline points="{pts}" fill="none" stroke="var({css})" stroke-width="2" '
                   f'stroke-linejoin="round"/>')
        ends.append([Y(s.iloc[-1]), label])
    if len(series) > 1:                       # direct end labels, de-collided
        ends.sort()
        for i in range(1, len(ends)):
            ends[i][0] = max(ends[i][0], ends[i - 1][0] + 13)
        for y, label in ends:
            out.append(f'<text class="lbl" x="{W - M["r"] + 6}" y="{y + 4:.1f}">{esc(label)}</text>')
    for t, v, side, text in markers:          # triangles: shape + colour
        x, y = X(t), Y(v)
        if side > 0:
            pts = f"{x:.1f},{y - 1:.1f} {x - 5:.1f},{y + 8:.1f} {x + 5:.1f},{y + 8:.1f}"
            css = "--long"
        else:
            pts = f"{x:.1f},{y + 1:.1f} {x - 5:.1f},{y - 8:.1f} {x + 5:.1f},{y - 8:.1f}"
            css = "--short"
        out.append(f'<polygon points="{pts}" fill="var({css})" stroke="var(--surface)" '
                   f'stroke-width="1.5"><title>{esc(text)}</title></polygon>')
    # hover points, thinned to <= 400
    step = max(1, len(idx) // 400)
    hover = []
    hfmt = hover_fmt or (lambda t, vals: "<b>" + t.strftime("%d %b %Y") + "</b><br>" + "<br>".join(
        f"{esc(l)}: {esc(y_fmt(v))}" for l, v in vals))
    for t in idx[::step]:
        vals_t = [(label, s.get(t)) for label, _, s in series if pd.notna(s.get(t))]
        hover.append([round(X(t), 1), hfmt(t, vals_t)])
    out.append(f'<line class="xhair" x1="0" x2="0" y1="{M["t"]}" y2="{height - M["b"]}" '
               f'stroke="var(--ink-2)" stroke-width="1" style="display:none"/>')
    return (f'<svg viewBox="0 0 {W} {height}" width="100%" role="img" '
            f"data-hover='{esc(json.dumps(hover))}'>" + "".join(out) + "</svg>")


def legend(items):
    return '<div class="legend">' + "".join(
        f'<span><i style="background:var({css})"></i>{esc(label)}</span>' for label, css in items) + "</div>"


# ---------------------------------------------------------------------------
# Sections
# ---------------------------------------------------------------------------

def coin_card(sym, c):
    rows = []
    for fam, s in c["sleeves"].items():
        if s["state"] == "FLAT":
            state = '<b class="FLAT">FLAT</b>' + (" · waiting for a fresh signal" if s.get("waiting_rearm") else "")
            detail = ""
        else:
            state = f'<b class="{s["state"]}">{s["state"]}</b> since {s["entry_time"][:10]} @ {fmt_px(s["entry_price"])}'
            detail = (f'<div>stop <b>{fmt_px(s["stop"])}</b> ({pct(s["stop_dist_pct"])} away) · '
                      f'P&amp;L {pct(s["pnl_pct"], sign=True)} ({s["unrealized_r"]:+.1f}R)</div>')
        rows.append(f'<div class="sleeve"><div>{esc(s["label"])} — {state}</div>{detail}'
                    f'<div class="trig">{esc(s["trigger"]["text"])}</div></div>')
    return f"""<div class="card coin">
<h3><span>{sym.replace('USDT', '')} perp</span><span class="meta">{c['agreement']} strategies agree</span></h3>
<div class="price">{fmt_px(c['price'])}</div>
<div class="meta">{pct(c['chg_24h'], sign=True)} 24h · {pct(c['chg_7d'], sign=True)} 7d · 30d vol {pct(c['realized_vol_30d'], 0)}
 · funding, 3-day avg {c['funding_3d_annualized'] / 1095 * 1e4:+.2f}bp/8h ({pct(c['funding_3d_annualized'], 1, True)}/yr{', estimated' if c['funding_source'] == 'estimate' else ''})</div>
<div class="bias {c['bias']}">{c['bias']}</div>
<span class="meta"> net exposure {c['net_leverage']:+.2f}x of account at default risk</span>
{''.join(rows)}</div>"""


def calculator(sig):
    rows = []
    for sym, c in sig["coins"].items():
        for fam, s in c["sleeves"].items():
            if s["state"] == "FLAT" or s.get("stop_beyond_now"):
                continue
            side = 1 if s["state"] == "LONG" else -1
            rows.append(f'<tr data-dist="{s["stop_dist_pct"]:.6f}" data-price="{c["price"]:.6f}" data-side="{side}">'
                        f'<td>{sym.replace("USDT", "")} · {esc(s["label"])}</td>'
                        f'<td class="{s["state"]}">{s["state"]}</td><td>{fmt_px(s["stop"])}</td>'
                        f'<td class="rk"></td><td class="n"></td><td class="q"></td><td class="l"></td>'
                        f'<td class="m"></td><td class="lq"></td></tr>')
    if not rows:
        body = '<p class="note">No open positions right now: the whole book is flat. Sizes appear here when a strategy enters.</p>'
    else:
        body = ("<table><tr><th>position</th><th>side</th><th>stop</th><th>at risk</th><th>notional</th>"
                "<th>qty</th><th>leverage</th><th>isolated lev (margin)</th><th>liq. price</th></tr>"
                + "".join(rows) + "</table>")
    return f"""<div class="card"><b>Position sizer</b> — sizes a position joining <i>now</i> at the live stop.
<p class="note">Account (USD) <input id="acct" type="number" value="10000" step="500">
&nbsp; Risk per position (% of account) <input id="risk" type="number" value="{sig['risk'] * 100:.2f}" step="0.25"></p>
{body}
<p class="note">Notional = account × risk ÷ stop distance, so hitting the stop loses about the "at risk" amount
(plus fees and slippage, worse on gaps). "Isolated lev" is the exchange setting that puts liquidation 1.5× further
away than the stop; the margin shown is what that ties up. The stop does the risk control, not the leverage setting.
Place the stop as a <b>stop-market reduce-only</b> order on the exchange; do not rely on watching the screen.</p></div>"""


def stats_table(p):
    bh = p["buy_and_hold"]
    cols = [("Book 2020–23 (in-sample)", p["is"]), ("Book 2024– (unseen)", p["oos"]),
            ("BTC hold 2024–", bh["BTCUSDT"]["oos"]), ("ETH hold 2024–", bh["ETHUSDT"]["oos"])]
    rows = [("CAGR", "cagr", lambda v: pct(v)), ("Sharpe", "sharpe", lambda v: num(v)),
            ("Sortino", "sortino", lambda v: num(v)), ("Max drawdown", "max_dd", lambda v: pct(v)),
            ("Calmar", "calmar", lambda v: num(v)), ("Volatility", "vol", lambda v: pct(v)),
            ("Trades / year", "trades_per_year", lambda v: num(v, 0)),
            ("Win rate", "win_rate", lambda v: pct(v, 0)),
            ("Avg win / loss (R)", None, None), ("Profit factor", "profit_factor", lambda v: num(v)),
            ("Avg hold (days)", "avg_hold_days", lambda v: num(v, 1)),
            ("Avg / max leverage", None, None)]
    out = ["<table><tr><th></th>" + "".join(f"<th>{esc(c)}</th>" for c, _ in cols) + "</tr>"]
    for label, key, fmt in rows:
        cells = []
        for _, s in cols:
            if label.startswith("Avg win"):
                cells.append(f"{s['avg_win_r']:+.2f} / {s['avg_loss_r']:+.2f}" if "avg_win_r" in s else "–")
            elif label.startswith("Avg / max"):
                cells.append(f"{s['avg_gross_leverage']:.2f}x / {s['max_gross_leverage']:.2f}x"
                             if "avg_gross_leverage" in s else "1.00x")
            else:
                cells.append(fmt(s.get(key)) if s.get(key) is not None else "–")
        out.append(f"<tr><td>{label}</td>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>")
    return "".join(out) + "</table>"


def risk_table(p):
    out = ["<table><tr><th>risk / position</th><th>CAGR 2024–</th><th>max DD 2024–</th><th>CAGR 2020–</th>"
           "<th>max DD 2020–</th><th>Sharpe</th><th>avg / max lev</th><th>bad-year DD (1 in 20)</th>"
           "<th>P(losing year)</th></tr>"]
    for r in p["risk_dial"]:
        hl = ' class="hl"' if abs(r["risk"] - p["default_risk"]) < 1e-9 else ""
        b, o, f = r["bootstrap"], r["oos"], r["full"]
        out.append(f"<tr{hl}><td>{r['risk']:.2%}{' (default)' if hl else ''}</td><td>{pct(o['cagr'])}</td>"
                   f"<td>{pct(o['max_dd'])}</td><td>{pct(f['cagr'])}</td><td>{pct(f['max_dd'])}</td>"
                   f"<td>{num(f['sharpe'])}</td><td>{f['avg_gross_leverage']:.2f}x / {f['max_gross_leverage']:.1f}x</td>"
                   f"<td>{pct(b['dd_p95'])}</td><td>{pct(b['prob_loss_year'], 0)}</td></tr>")
    return "".join(out) + "</table>"


def evidence_table(r):
    out = ["<table><tr><th>strategy family</th><th>configs</th><th>median config, 2020–23</th>"
           "<th>median config, 2024–</th><th>chosen, 2020–23</th><th>chosen, 2024–</th>"
           "<th>walk-forward 2022–</th><th>verdict</th></tr>"]
    names = {"trend": "4h EMA trend", "breakout": "4h Donchian breakout", "tsmom": "Daily momentum vote",
             "pullback": "Dip-buy / rip-sell (RSI)"}
    for fam in ("tsmom", "breakout", "trend", "pullback"):
        f = r["families"][f"{fam}|raw"]
        wf = r["walk_forward"][f"{fam}|raw"]["stats"]
        n = sum(1 for k in r["families"] if k.startswith(fam))
        verdict = "rejected" if fam == "pullback" else "in the book"
        out.append(f"<tr><td>{names[fam]}</td><td>{len(list(__import__('strategies.library', fromlist=['x']).grid(fam)))}</td>"
                   f"<td>{num(f['grid_median_is'])}</td><td>{num(f['grid_median_oos'])}</td>"
                   f"<td>{num(f['pick_is'])}</td><td>{num(f['pick_oos'])}</td><td>{num(wf['sharpe'])}</td>"
                   f"<td>{verdict}</td></tr>")
    return "".join(out) + "</table><p class='note'>All figures are Sharpe ratios, averaged over BTC and ETH.</p>"


def yearly_table(p):
    out = ["<table><tr><th>year</th><th>book</th><th>BTC hold</th><th>ETH hold</th></tr>"]
    for y, row in p["yearly"].items():
        out.append(f"<tr><td>{y}{' (to date)' if int(y) == dt.date.today().year else ''}</td>"
                   f"<td><b>{pct(row['book'], sign=True)}</b></td><td>{pct(row['BTCUSDT'], sign=True)}</td>"
                   f"<td>{pct(row['ETHUSDT'], sign=True)}</td></tr>")
    return "".join(out) + "</table>"


def delay_table(p):
    if "delay_stress" not in p:
        return ""
    out = ["<table><tr><th>act this late</th><th>Sharpe 2020–</th><th>CAGR 2020–</th><th>max DD 2020–</th>"
           "<th>Sharpe 2024–</th><th>CAGR 2024–</th></tr>"]
    for r in p["delay_stress"]:
        hl = ' class="hl"' if r["hours"] == 0 else ""
        label = "next open (as backtested)" if r["hours"] == 0 else f"+{r['hours']} hours"
        out.append(f"<tr{hl}><td>{label}</td><td>{num(r['full']['sharpe'])}</td><td>{pct(r['full']['cagr'])}</td>"
                   f"<td>{pct(r['full']['max_dd'])}</td><td>{num(r['oos']['sharpe'])}</td>"
                   f"<td>{pct(r['oos']['cagr'])}</td></tr>")
    return "".join(out) + "</table>"


def alerts_log(limit=10):
    path = config.REPORTS / "events.jsonl"
    events = []
    if path.exists():
        events = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not events:
        return ('<p class="note">No alerts yet. Every entry, exit, flip and stop move is listed here and sent '
                'as a notification (see the README: GitHub issue, ntfy or Telegram).</p>')
    from signals import alerts
    rows = "".join(f'<pre class="ev">{esc(e["time"][:16].replace("T", " "))} UTC  {esc(alerts.describe(e))}</pre>'
                   for e in events[::-1][:limit])
    return rows


def trades_table(sig):
    out = ["<table><tr><th>closed</th><th>coin</th><th>strategy</th><th>side</th><th>entry</th>"
           "<th>exit</th><th>move</th><th>result</th><th>exit by</th></tr>"]
    for t in sig["recent_trades"]:
        out.append(f"<tr><td>{t['exit_time'][:10]}</td><td>{t['symbol'][:-4]}</td><td>{t['strategy']}</td>"
                   f"<td class='{t['side']}'>{t['side']}</td><td>{fmt_px(t['entry_price'])}</td>"
                   f"<td>{fmt_px(t['exit_price'])}</td><td>{pct(t['ret_pct'], sign=True)}</td>"
                   f"<td>{t['r']:+.2f}R</td><td>{t['reason']}</td></tr>")
    return "".join(out) + "</table>"


def price_chart(sym, sig, trades):
    bars, _ = common.data(sym)
    start = bars.index[-1] - pd.Timedelta(days=180)
    close = bars["close"][bars.index >= start].resample("4h").last().dropna()
    marks = []
    for _, t in trades[(trades["symbol"] == sym) & (trades["entry_time"] >= start)].iterrows():
        side = 1 if t["side"] == "LONG" else -1
        marks.append((t["entry_time"], t["entry_price"], side,
                      f"{t['strategy']} {t['side']} {t['entry_time']:%d %b %H:%M} @ {fmt_px(t['entry_price'])}"
                      f" → {t['reason']} {t['r']:+.2f}R"))
    hl = []
    for fam, s in sig["coins"][sym]["sleeves"].items():
        if s["state"] != "FLAT":
            hl.append((s["stop"], "--long" if s["state"] == "LONG" else "--short", f"{fam} stop"))
    return line_chart([(sym[:-4], "--series-1", close)], markers=marks, hlines=hl,
                      y_fmt=fmt_px, height=260)


def build():
    p = json.loads((config.REPORTS / "portfolio.json").read_text())
    r = json.loads((config.REPORTS / "research.json").read_text())
    sig = json.loads((config.REPORTS / "signals.json").read_text())
    from research import portfolio as pf
    _, _, trades, _ = pf.run_book(sig["risk"])

    eq = pd.Series({pd.Timestamp(t): v for t, v in p["equity"]})
    series = [("Book", "--series-1", eq)]
    for sym, css in (("BTCUSDT", "--series-2"), ("ETHUSDT", "--series-3")):
        c = common.data(sym)[0]["close"].resample("1D").last().reindex(eq.index).ffill()
        series.append((f"{sym[:3]} hold", css, c / c.iloc[0] * eq.iloc[0]))
    eq_chart = line_chart(series, log=True, y_fmt=lambda v: f"${v / 1000:,.0f}k" if v >= 1000 else f"${v:,.0f}",
                          vline=(pd.Timestamp(common.IS_END, tz="UTC"), "unseen data →"))
    dd = eq / eq.cummax() - 1
    dd_chart = line_chart([("Book drawdown", "--short", dd)], area=True, y_fmt=lambda v: f"{v:.0%}",
                          height=180, vline=(pd.Timestamp(common.IS_END, tz="UTC"), ""))
    as_of = pd.Timestamp(sig["as_of"])
    oos, full = p["oos"], p["full"]

    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Marriot — BTC/ETH swing book</title>
<meta name="claude:search" content="A trading dashboard for long and short leveraged swing trades on the Bitcoin and Ether perpetual futures. It shows the live signal for each coin with stops and flip levels, a position sizer, price charts with entries, a backtested track record against buy-and-hold, a leverage risk table and the evidence behind each strategy. Similar to a quant trading terminal or strategy tearsheet.">
<style>{CSS}</style></head><body><main>
<h1>Marriot — BTC/ETH leveraged swing book</h1>
<p class="sub">Signals as of <b>{as_of:%a %d %b %Y, %H:%M} UTC</b> · Binance USD-M perps · three trend strategies × two coins,
long and short · every number below is a backtest of these exact rules after fees, slippage and real funding.</p>

<div id="stale" data-asof="{sig['as_of']}">⚠ These signals are <span></span> hours old: the scheduled
update has not run or has failed. Check the repository's Actions tab before trading on them.</div>
<div class="grid2">{coin_card('BTCUSDT', sig['coins']['BTCUSDT'])}{coin_card('ETHUSDT', sig['coins']['ETHUSDT'])}</div>
{calculator(sig)}

<h2>Price, last 180 days, with the book's entries</h2>
<div class="card">{''.join(f'<div class="chartwrap"><b>{s[:-4]}</b>{price_chart(s, sig, trades)}</div>' for s in config.SYMBOLS)}
<div class="legend"><span><b class="LONG">▲</b> long entry</span><span><b class="SHORT">▼</b> short entry</span>
<span>dashed = live stop of an open position</span><span>hover a triangle for its outcome</span></div></div>

<h2>Track record: $10,000 at the default risk, vs holding the coin</h2>
<div class="card">{eq_chart}
{legend([('Book', '--series-1'), ('BTC buy & hold', '--series-2'), ('ETH buy & hold', '--series-3')])}
<p class="note">Log scale. Parameters were chosen using 2020–2023 only; everything right of the dashed line is data the
selection never saw. 2024 onward: <b>{pct(oos['cagr'])}/yr, Sharpe {num(oos['sharpe'])}, worst drawdown {pct(oos['max_dd'])}</b>.
Full period: {pct(full['cagr'])}/yr, worst drawdown {pct(full['max_dd'])}.</p>
{dd_chart}</div>

<h2>Statistics</h2><div class="card">{stats_table(p)}
<p class="note">On the unseen period, the probability that the true Sharpe ratio is above zero is
<b>{pct(p['prob_sharpe_oos'])}</b>. The in-sample Sharpe, charged for all {r['n_trials']} configurations tried
(deflated Sharpe ratio), clears zero with {pct(p['deflated_sharpe_is_raw'])} confidence if every configuration were
independent, and {pct(p['deflated_sharpe_is_eff'])} with the ~{r['n_effective_trials']:.0f} effectively independent ones
their correlations imply. The unseen-period result is the one to trust.</p></div>

<h2>The leverage dial: what more risk actually buys</h2><div class="card">{risk_table(p)}
<p class="note warn">Leverage scales drawdowns faster than it scales returns. Past ~1% per position, compounding
losses (volatility drag) start eating the gains: on the unseen period, 2% risk made <i>less</i> than 1% while
nearly doubling the drawdown. "Bad-year DD" is the 1-in-20 worst peak-to-trough drop over a 12-month stretch,
from 2,000 bootstrapped years. Size for that number, not for the CAGR.</p></div>

<h2>Acting late: what it costs</h2><div class="card">{delay_table(p)}
<p class="note">The backtest fills at the open right after a signal. Here every entry and exit is instead
filled hours later (stops already on the exchange still fire on time). The result barely moves: the edge
comes from catching multi-day trends, not from split-second timing, so acting when you see the alert,
even half a day late, is fine. Do keep the stop orders live on the exchange.</p></div>

<h2>Year by year</h2><div class="card">{yearly_table(p)}
<p class="note">The book is a trend-follower that holds a small average exposure. It will lag badly in a straight-up
mania (2020–21) and earns its keep in falls and long chops, because it shorts. That is the trade-off.</p></div>

<h2>Evidence: why these three strategies, and not others</h2><div class="card">{evidence_table(r)}
<p class="note">The "median config" columns are what each family earns before anyone picks a winner: if they are
positive out of sample, the family has an edge, not just a lucky parameter set. Mean reversion (buying RSI dips in an
uptrend, selling rips in a downtrend) loses money on both coins in every period after costs, so it is excluded. A
funding-rate crowding filter was also tested and did not reliably help, so it is excluded too. Costs: at 3× the
assumed fees and slippage the full-period Sharpe falls from {num(p['cost_stress'][1]['full']['sharpe'])} to
{num(p['cost_stress'][3]['full']['sharpe'])}, so the edge does not depend on cheap execution.</p></div>

<h2>Recent alerts</h2><div class="card">{alerts_log()}</div>

<h2>Recent trades</h2><div class="card">{trades_table(sig)}</div>

<h2>How to use this</h2><div class="card note">
<p><b>Rules, exactly as backtested.</b> Signals are evaluated on closed 4-hour candles (00, 04, 08, 12, 16, 20 UTC)
and daily candles (00 UTC); act at the next open. Each position gets a stop-market order at the stop shown; trailing
stops only ever move in your favour, so update the order when the page moves the stop. After a stop-out, a strategy
does not re-enter until it gives a fresh signal.</p>
<p><b>Leverage is an output.</b> Every position risks the same slice of the account; leverage is whatever that slice
divided by the stop distance comes to (typically 0.1–1.5× of the account per position, up to ~1.5× in total at
the default). The exchange leverage setting only decides how much margin is posted; the stop decides what you lose.</p>
<p><b>What the backtest cannot promise.</b> Seven years is ~1,000 trades across two highly correlated coins; the
2024–26 test is a single unseen path. Stops can gap (the engine fills gaps at the open, but extreme gaps can be
worse). Exchange risk, platform outages and your own discipline are not in the numbers. None of this is financial
advice — it is a measured, tested system, and the measurements include its losing years.</p></div>

<p class="note">Built {dt.datetime.now(dt.timezone.utc):%Y-%m-%d %H:%M} UTC from Binance's public archive
(data.binance.vision). Source: <code>python -m dashboard.build</code>.</p>
</main><div class="tip"></div><script>{JS}</script></body></html>"""
    config.DOCS.mkdir(parents=True, exist_ok=True)
    OUT.write_text(page)
    print(f"wrote {OUT} ({len(page) / 1024:.0f} KB)")


if __name__ == "__main__":
    build()
