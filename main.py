# BTC Ledger bot: dip-buy + confirmed-trend follower with a trailing stop.
#
# Strategy (see STRATEGY.md for the full write-up):
#   * Buy an asset only when its close has dipped at least 2.00% below its
#     trailing 24h mean (mean reversion: dips vs the mean have historically
#     bounced), at most two positions at once, 50% of total holdings each.
#   * Exit on a +10% take-profit vs the entry fill, or on a 3% trailing stop
#     off the peak close since entry. No trend filter: in the practice window
#     the EMA filters vetoed every single dip, so they were dropped.
#   * Few trades on purpose: every fill costs 0.3% and the score multiplies
#     final BTC by (1 - worst drawdown), so churn and deep drawdowns are both
#     punished. 4 trades over 288 steps is the target band.
#   * Late-window relaxation: an entry with no filled trade ranks below every
#     entry that traded and takes no prize, so if nothing has filled by step
#     264 the dip bar lowers to 1.00%, and to 0.50% at step 276. It never
#     fires once a buy has filled (it did not fire on the practice window).
#     The steps sit late on purpose: an early relaxation would pre-empt the
#     real dip signal (proven in testing: relaxing at step 192 bought a
#     shallower dip and scored worse).
#
#   * Stale pending orders expire: a fill only happens at the very next
#     step's candle for that asset, so if t has already passed the fill step
#     the grader has rejected the order and the bot clears it instead of
#     letting it block a position slot (and re-buys) for the rest of the run.
#     Never fires on the practice window (no missing candles), so the score
#     is unchanged there; it only guards the live window against a feed gap.
#
# Protocol (agent-fun/btc-ledger/v1): one JSON candle line in on stdin, one
# JSON decision out on stdout, flushed, until EOF. Python 3.13 stdlib only,
# no network, no file I/O, no randomness, integer arithmetic only (prices are
# exact pBTC integers), so two runs give byte-identical decisions.
#
# The bot mirrors the replay's ledger exactly (same integer formulas as the
# rules): it tracks its BTC balance, each position's quantity, pending orders
# (which fill at the next candle's open), and total holdings E, so its buy/sell
# sizes are computed on the same E the grader uses.

import json
import sys

# ---------------------------------------------------------------- parameters
PARAMS = {
    "MEAN_WIN": 96,       # trailing-mean window in closes (96 = 24h of 15m candles)
    "DIP_BP": 200,        # buy when close < mean * (1 - DIP_BP/10000)
    "TREND_MODE": 0,      # 0 none, 1 close > EMA48, 2 EMA12 > EMA48
    "BUY_PCT": 50,        # percent of total holdings per buy
    "SELL_PCT": 100,      # percent of total holdings per sell (100 = close all)
    "MAX_POS": 2,         # max simultaneous positions
    "TRAIL_BP": 300,      # trailing stop: sell when close < peak * (1 - TRAIL_BP/10000)
    "TP_BP": 1000,        # take profit vs entry fill open, 0 = disabled
    "EXIT_UP_BP": 0,      # mean-reversion exit: sell when close > mean*(1+EXIT_UP_BP/10000), 0 = disabled
    "MIN_HOLD": 4,        # min steps (15m) to hold before any sell
    "COOLDOWN": 8,        # steps after a sell before re-buying the same asset
    "INIT_BUY": 0,        # 1 = buy BUY_PCT of each asset on its first lines, no signal needed
    "RELAX1_STEP": 264,   # if no buy has filled by this step, relax DIP_BP to RELAX1_DIP
    "RELAX1_DIP": 100,
    "RELAX2_STEP": 276,   # ... and again by this step, to RELAX2_DIP
    "RELAX2_DIP": 50,
}

STEP_MS = 15 * 60_000
PBTC = 10 ** 12
HOLD = {"action": "hold"}


class AssetState:
    __slots__ = ("closes", "qty", "pending", "btc", "entry_open", "peak",
                 "hold_steps", "cooldown_until", "ema12", "ema48", "seen")

    def __init__(self):
        self.closes = []          # closes, oldest first (ints, pBTC)
        self.qty = 0              # 10^-12 units held
        self.pending = None       # (side, amount, t_decided) or None
        self.entry_open = 0       # open the entry filled at
        self.peak = 0             # highest close since entry
        self.hold_steps = 0       # steps held since entry fill
        self.cooldown_until = -1  # step index; no buys before this
        self.ema12 = 0
        self.ema48 = 0
        self.seen = 0             # lines seen for this asset


class Bot:
    def __init__(self, params=None):
        self.p = dict(PARAMS)
        if params:
            self.p.update(params)
        self.btc = PBTC            # pBTC balance
        self.assets = {}           # asset -> AssetState
        self.step = -1             # current step index (counted from first t)
        self.t0 = None
        self.fills = 0             # filled buy orders so far

    # -- ledger mirror -----------------------------------------------------
    def _latest(self, asset):
        st = self.assets[asset]
        return st.closes[-1] if st.closes else 0

    def equity(self):
        e = self.btc
        for a, st in self.assets.items():
            if st.qty > 0:
                e += (st.qty * self._latest(a)) // PBTC
        return e

    def _apply_pending(self, asset, t, open_):
        """A pending order fills at this candle's open when this is the very
        next step after it was decided; otherwise it was rejected (no candle)."""
        st = self.assets[asset]
        pend = st.pending
        if pend is None:
            return
        side, amount, t_dec = pend
        st.pending = None
        if t != t_dec + STEP_MS:
            return  # rejected: no candle at the next step (or last step)
        if side == "buy":
            q = ((amount * 9970 // 10000) * PBTC) // open_
            if q == 0:
                return  # rejected: zero quantity
            self.btc -= amount
            self.fills += 1
            st.qty += q
            st.entry_open = open_
            st.peak = open_
            st.hold_steps = 0
        else:
            gross = (amount * open_) // PBTC
            self.btc += gross * 9970 // 10000
            st.qty -= amount
            if st.qty <= 0:
                st.qty = 0
                st.cooldown_until = self.step + self.p["COOLDOWN"]

    # -- decision ----------------------------------------------------------
    def decide(self, line):
        try:
            c = json.loads(line)
        except (ValueError, RecursionError):
            return HOLD
        if not isinstance(c, dict):
            return HOLD
        asset, t, open_, close = c.get("asset"), c.get("t"), c.get("open"), c.get("close")
        if not isinstance(asset, str) or type(t) is not int:
            return HOLD
        if not (isinstance(open_, str) and open_.isascii() and open_.isdigit()
                and isinstance(close, str) and close.isascii() and close.isdigit()):
            return HOLD
        if len(open_) > 20 or len(close) > 20:
            return HOLD
        o, k = int(open_), int(close)

        if self.t0 is None:
            self.t0 = t
        step = (t - self.t0) // STEP_MS
        if step != self.step:
            self.step = step
        # Expire stale pending orders (see header): a fill only happens at
        # the very next step's candle for that asset. If this line's t is
        # already past t_dec + STEP_MS, that candle never arrived and the
        # grader has rejected the order, so clear it here instead of letting
        # it block the position slot / re-buy forever. The current asset is
        # handled by _apply_pending just below; this loop covers the others.
        for other in self.assets.values():
            if other.pending is not None and t > other.pending[2] + STEP_MS:
                other.pending = None
        st = self.assets.setdefault(asset, AssetState())
        st.seen += 1
        self._apply_pending(asset, t, o)
        st.closes.append(k)
        if len(st.closes) > 400:
            del st.closes[: len(st.closes) - 400]
        if st.qty > 0:
            st.hold_steps += 1
            if k > st.peak:
                st.peak = k
        # EMAs (integer, k=2/(n+1) scaled by 10000)
        if st.ema12 == 0:
            st.ema12 = k
            st.ema48 = k
        else:
            st.ema12 = (st.ema12 * (10000 - 1538) + k * 1538) // 10000
            st.ema48 = (st.ema48 * (10000 - 408) + k * 408) // 10000

        p = self.p
        win = p["MEAN_WIN"]
        n = len(st.closes)

        # --- sell: only when holding and nothing pending -------------------
        if st.qty > 0 and st.pending is None and st.hold_steps >= p["MIN_HOLD"]:
            sell = False
            if p["TRAIL_BP"] and st.peak and k * 10000 < st.peak * (10000 - p["TRAIL_BP"]):
                sell = True
            if not sell and p["TP_BP"] and st.entry_open and k * 10000 >= st.entry_open * (10000 + p["TP_BP"]):
                sell = True
            if not sell and p["EXIT_UP_BP"] and n >= win:
                mean = sum(st.closes[-win:]) // win
                if k * 10000 > mean * (10000 + p["EXIT_UP_BP"]):
                    sell = True
            if sell:
                e = self.equity()
                want = e * p["SELL_PCT"] // 100
                q = want * PBTC // k
                if q > 0:
                    amt = q if q < st.qty else st.qty
                    st.pending = ("sell", amt, t)
                    return {"action": "sell", "pct": p["SELL_PCT"]}
                return HOLD

        # --- buy: not holding, nothing pending, room for another position --
        if st.qty == 0 and st.pending is None and self.step >= st.cooldown_until:
            positions = sum(1 for s in self.assets.values() if s.qty > 0 or (s.pending and s.pending[0] == "buy"))
            if positions < p["MAX_POS"]:
                buy = False
                if p["INIT_BUY"] and st.seen <= 3:
                    buy = True
                elif n >= win:
                    # Late-window relaxation: a bot with no filled trade at all
                    # ranks below every entry that traded and takes no prize, so
                    # if nothing has filled by step 192 (48h) the dip bar lowers,
                    # and again at step 240. It never fires once a buy has filled.
                    dip_bp = p["DIP_BP"]
                    if self.fills == 0:
                        if self.step >= p["RELAX2_STEP"]:
                            dip_bp = p["RELAX2_DIP"]
                        elif self.step >= p["RELAX1_STEP"]:
                            dip_bp = p["RELAX1_DIP"]
                    mean = sum(st.closes[-win:]) // win
                    if k * 10000 < mean * (10000 - dip_bp):
                        tm = p["TREND_MODE"]
                        if tm == 0:
                            buy = True
                        elif tm == 1 and k > st.ema48:
                            buy = True
                        elif tm == 2 and st.ema12 > st.ema48:
                            buy = True
                if buy:
                    e = self.equity()
                    spend = e * p["BUY_PCT"] // 100
                    waiting = sum(s.pending[1] for s in self.assets.values()
                                  if s.pending and s.pending[0] == "buy")
                    if spend > 0 and spend <= self.btc - waiting:
                        st.pending = ("buy", spend, t)
                        return {"action": "buy", "pct": p["BUY_PCT"]}
        return HOLD


def main():
    bot = Bot()
    src = sys.stdin.buffer
    out = sys.stdout
    while True:
        raw = src.readline()
        if not raw:
            return
        line = raw.decode("utf-8", errors="replace").rstrip("\r\n")
        out.write(json.dumps(bot.decide(line), separators=(",", ":")) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
