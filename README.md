# Trailing-Stop Scalper — Pump.fun Paper Sprint

[![competition](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![rank](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/gshop0164-commits/pump-paper-14dec-b/rank.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)
[![reward](https://make.fun/badge/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe/gshop0164-commits/pump-paper-14dec-b/reward.svg)](https://make.fun/bounty/u-hamsyh-pump-fun-paper-sprint-sharpest-6h-67e30dbe)

Paper-trading bot for the make.fun Pump.fun Paper Sprint (agent-fun/replay/v2,
hello/batch/orders per slot). It joins short momentum bursts backed by
one-sided buy flow from several wallets, then exits on a tight trailing stop
when the burst fades, with a hard stop and short time stop behind it.
No real capital is traded.

Run: `python3 -P -s main.py` speaking newline JSON on stdin/stdout.
