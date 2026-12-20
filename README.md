# Minimax node-hardening from a DartLab-composed risk model

**POIDH bounty #1618** — *Give Your Agent a Computational Research Laboratory* (Base, frontend ID 1618 / v3 bounty 632).
Official discussion: <https://github.com/ivxxbeats/DartLab-Genome/discussions/8>.

This repository contains the full experiment, exact rational oracle, deterministic results and report for an original agent-directed computational investigation using three DartLab Genome v0.1.0-preview engines:

- `connectivity.graph` — components after removing each candidate failed node;
- `queue_mm1.queue` — stationary M/M/1 mean system time per surviving component;
- `regret_matching.regret` — mixed-strategy minimax hardening game.

## Headline result

In 300 seeded 6-node service networks (all single-node outages stable; risk measured as worst-component mean system time above baseline), an agent that composes the three engines and solves the resulting inspection game:

- improves worst-case risk over the **matched-information best pure strategy** (protect the highest-risk node, same engine-computed risk table) by **27.0% on average** (median 30.6%, p90 40.3%, max 50.0%);
- improves over static no-game heuristics by **40.3%** (max-degree), **47.2%** (max-load), **48.8%** (max-utilization) and **44.4%** (uniform random) on average;
- leaves **44.9%** of positive-risk nodes with zero protection at the optimum: only the high-risk tail is protected (water-filling threshold; mean 3.30 of 6 nodes active);
- lands within **0.50% on average** (median 0.44%, max 1.54%) of the exact Fraction minimax value; 86.7% of scenarios are within 1% and 100% within 2%;
- is verified against an independent exact `Fraction` oracle: 1,800 connectivity calls with 0 component-size mismatches, 1,934 queue calls with 0 stability disagreements, maximum relative loss error 2.96e-16, and exact value inside the engine certificate bounds in 300/300 scenarios.

The exact equilibrium is derived in closed form as a water-filling rule, which gives the study a rigorous ground truth and yields a reusable decision rule.

## Files

| File | Purpose |
|---|---|
| `experiment.py` | Deterministic stdlib-only experiment: scenario generation, exact rational oracle, engine pipeline, baselines, convergence and checks. |
| `results.json` | Complete machine-readable results for all 300 scenarios (inputs, exact losses/risks, exact policies, engine policies, bounds, baselines, checks). |
| `run-output.txt` | Captured stdout of the final run. |
| `REPORT.md` | Full report: model, theorem, agent workflow, verification, results, integration feedback, limitations, reproduction. |

## Reproduce

Requires Python 3.12+ (tested on CPython 3.14.4) and a checkout of the public executable release `v0.1.0-preview` (commit `31a25e2038fe7c1e89965b9f1e69ca21f9af3a29`):

```bash
git clone --depth 1 --branch v0.1.0-preview https://github.com/ivxxbeats/DartLab-Genome.git /tmp/dartlab-genome
python3 experiment.py --engines /tmp/dartlab-genome/engines/six-engine-preview --out results.json
sha256sum results.json
# 0d28a4d5fc28fb0acd97651c0431bd77aebdfdc067e1ced58a9b319c0d8daccc
```

The script verifies all six engine files against the release's `SHA256SUMS.json` before importing them and refuses to run on a hash mismatch. Engine files are not redistributed here.

Engine SHA-256 (v0.1.0-preview):

```text
regret_matching.py  9b524cadaf796bfb3c9f306426b9f63a6dfa6e8636b0c7a256b33c2088290465
connectivity.py     3d5ed7aa6b630c657829f6d65555d081b695b74b577cfe8e554ccf0bd48e93ef
queue_mm1.py        256990b922d652127838d79b98d0bab56ea82835dc93fdc53d0cd5650232e0fc
push_sum.py         1db48f98867196b4a06b88eddbe13304253e36007993b9267b3d4257e3f9b3f0
ramsey.py           36b28a056340738cce63f95f434a0d00bb076e596a3280bda3552eb6581cc488
causal.py           d854169ed8d7c5bbf63a3ed2dfdba8340973c77857abf65518656fdf8e415197
```
