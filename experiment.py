#!/usr/bin/env python3
"""DartLab hardening game experiment (POIDH #1618 / discussion #8).

Stdlib only. Reads the six-engine preview from --engines, generates deterministic
scenarios, computes exact Fraction ground truth and the engine-composed agent
pipeline, and writes results.json.

Usage:
  python3 experiment.py --engines ./engines/six-engine-preview --out results.json
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import sys
import time
from fractions import Fraction

CAP = Fraction(100)
ENGINE_FILES = [
    "regret_matching.py",
    "push_sum.py",
    "ramsey.py",
    "connectivity.py",
    "queue_mm1.py",
    "causal.py",
]


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def load_engines(path: str):
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        raise SystemExit(f"engine directory not found: {path}")
    hashes = {}
    for name in ENGINE_FILES:
        p = os.path.join(path, name)
        if not os.path.isfile(p):
            raise SystemExit(f"missing engine file: {p}")
        hashes[name] = sha256_file(p)
    sums_path = os.path.join(path, "SHA256SUMS.json")
    published = None
    if os.path.isfile(sums_path):
        with open(sums_path, "r", encoding="utf-8") as f:
            published = json.load(f)
        for name, digest in hashes.items():
            if published.get(name) != digest:
                raise SystemExit(f"engine hash mismatch for {name}")
    sys.path.insert(0, path)
    from connectivity import graph  # type: ignore
    from queue_mm1 import queue  # type: ignore
    from regret_matching import regret  # type: ignore

    return graph, queue, regret, hashes, path, published is not None


def components(n, edges, removed):
    """Deterministic connected components of G - removed (sorted lists)."""
    removed = set(removed)
    adj = [set() for _ in range(n)]
    for a, b in edges:
        if a != b and a not in removed and b not in removed:
            adj[a].add(b)
            adj[b].add(a)
    unseen = set(range(n)) - removed
    out = []
    while unseen:
        start = min(unseen)
        unseen.remove(start)
        stack = [start]
        comp = []
        while stack:
            v = stack.pop()
            comp.append(v)
            new = adj[v] & unseen
            unseen -= new
            stack.extend(sorted(new, reverse=True))
        out.append(sorted(comp))
    out.sort(key=lambda c: (-len(c), c[0]))
    return out


def incident_count(edges, j, comp):
    cs = set(comp)
    return sum(1 for a, b in edges if (a == j) != (b == j) and (b if a == j else a) in cs)


def degree(edges, j):
    return sum(1 for a, b in edges if a == j or b == j)


def exact_model(edges, lam, mu, n):
    """Exact Fraction ground truth for the pooled-component M/M/1 model.

    Returns (W0, losses, risks, parts, unstable, over_cap). losses are raw
    Fractions (None where a component is unstable); risks are raw loss - W0
    (negative values kept so callers can classify).
    """
    M, L = sum(mu), sum(lam)
    W0 = Fraction(1, M - L)
    losses, risks, parts = [], [], []
    unstable = []
    for j in range(n):
        cs = components(n, edges, [j])
        parts.append(cs)
        deg = degree(edges, j)
        worst = Fraction(0)
        bad = False
        for c in cs:
            arr = Fraction(sum(lam[i] for i in c))
            cap = Fraction(sum(mu[i] for i in c))
            inc = incident_count(edges, j, c)
            if inc:
                arr += Fraction(lam[j] * inc, deg)
            if arr >= cap:
                bad = True
                break
            worst = max(worst, Fraction(1, 1) / (cap - arr))
        unstable.append(bad)
        losses.append(None if bad else worst)
        risks.append(None if bad else worst - W0)
    over_cap = any(l is not None and l > CAP for l in losses)
    return W0, losses, risks, parts, unstable, over_cap


def engine_model(graph, queue, edges, lam, mu, parts, n):
    """Engine-composed loss computation (connectivity + queue_mm1)."""
    base = queue({"arrival_rate": sum(lam), "service_rate": sum(mu)})
    assert base["stable"] is True
    W0e = base["mean_system_time"]
    losses, risks = [], []
    calls = {"connectivity": 0, "queue": 0, "size_mismatch": 0, "unstable": 0}
    for j in range(n):
        deg = degree(edges, j)
        g = graph({"nodes": n, "edges": edges, "removed": [j]})
        calls["connectivity"] += 1
        if g["component_sizes"] != sorted([len(c) for c in parts[j]], reverse=True):
            calls["size_mismatch"] += 1
        worst = 0.0
        for c in parts[j]:
            arr = Fraction(sum(lam[i] for i in c))
            cap = Fraction(sum(mu[i] for i in c))
            inc = incident_count(edges, j, c)
            if inc:
                arr += Fraction(lam[j] * inc, deg)
            q = queue({"arrival_rate": float(arr), "service_rate": float(cap)})
            calls["queue"] += 1
            if not q["stable"]:
                calls["unstable"] += 1
                worst = float(CAP)
            else:
                worst = max(worst, q["mean_system_time"])
        losses.append(worst)
        risks.append(worst - W0e)
    return W0e, losses, risks, calls


def waterfill(risks):
    """Exact mixed-strategy solution of the inspection game with baseline 0.

    Risks may be Fraction or float. Returns (v, p list of same type).
    """
    zero = risks[0] - risks[0] if risks else 0
    pos = sorted([r for r in risks if r > 0], reverse=True)
    m = len(pos)
    if m == 0:
        return zero, [zero for _ in risks]
    for kk in range(1, m + 1):
        v = (kk - 1) / sum(1 / r for r in pos[:kk])
        if kk == m or v >= pos[kk]:
            k = kk
            break
    active = set(pos[:k])
    p = [(1 - v / r) if r in active else zero for r in risks]
    return v, p


def worst_case_risk(risks, p):
    return max(risks[j] * (1 - p[j]) for j in range(len(risks)))


def generate_scenarios(graph, want, seed, n=6, max_candidates=20000):
    rng = random.Random(seed)
    scenarios = []
    reject = {"disconnected": 0, "unstable": 0, "cap": 0, "baseline_not_worse": 0, "lt2positive": 0}
    candidates = 0
    while len(scenarios) < want and candidates < max_candidates:
        candidates += 1
        p = rng.uniform(0.45, 0.8)
        edges = [[i, j] for i in range(n) for j in range(i + 1, n) if rng.random() < p]
        g0 = graph({"nodes": n, "edges": edges})
        if g0["component_sizes"] != [n]:
            reject["disconnected"] += 1
            continue
        mu = [rng.randint(4, 10) for _ in range(n)]
        lam = [max(1, int(round(mu[i] * rng.uniform(0.2, 0.6)))) for i in range(n)]
        W0, losses, raw_risks, parts, unstable, over_cap = exact_model(edges, lam, mu, n)
        if any(unstable):
            reject["unstable"] += 1
            continue
        if over_cap:
            reject["cap"] += 1
            continue
        if any(l <= W0 for l in losses):
            reject["baseline_not_worse"] += 1
            continue
        if sum(1 for r in raw_risks if r > 0) < 2:
            reject["lt2positive"] += 1
            continue
        scenarios.append({"id": len(scenarios), "edges": edges, "lam": lam, "mu": mu})
    return scenarios, {"candidates": candidates, "accepted": len(scenarios), "reject": reject}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--engines", required=True)
    ap.add_argument("--out", default="results.json")
    ap.add_argument("--scenarios", type=int, default=300)
    ap.add_argument("--seed", type=int, default=20261220)
    ap.add_argument("--steps", type=int, default=10000)
    ap.add_argument("--conv-scenarios", type=int, default=30)
    args = ap.parse_args()

    t_start = time.time()
    graph, queue, regret, engine_hashes, engine_path, sums_verified = load_engines(args.engines)

    scen, gen_info = generate_scenarios(graph, args.scenarios, args.seed, n=6)

    verify = {
        "connectivity_calls": 0,
        "connectivity_size_mismatch": 0,
        "queue_calls": 0,
        "queue_unstable": 0,
        "max_rel_err_loss": 0.0,
        "max_rel_err_W0": 0.0,
        "max_abs_bound_discrepancy": 0.0,
        "bounds_cover_exact_value": 0,
    }
    records = []
    for sc in scen:
        edges, lam, mu = sc["edges"], sc["lam"], sc["mu"]
        n = 6
        W0, losses, risks, parts, unstable, over_cap = exact_model(edges, lam, mu, n)
        assert not any(unstable) and not over_cap and all(r > 0 for r in risks)
        W0e, losses_e, risks_e, calls = engine_model(graph, queue, edges, lam, mu, parts, n)
        verify["connectivity_calls"] += calls["connectivity"]
        verify["connectivity_size_mismatch"] += calls["size_mismatch"]
        verify["queue_calls"] += calls["queue"]
        verify["queue_unstable"] += calls["unstable"]
        verify["max_rel_err_W0"] = max(verify["max_rel_err_W0"], abs(W0e - float(W0)) / float(W0))
        for le, lx in zip(losses_e, losses):
            verify["max_rel_err_loss"] = max(verify["max_rel_err_loss"], abs(le - float(lx)) / float(lx))

        v_exact, p_exact = waterfill(risks)
        scale = max(risks_e)
        A = [[0.0 if i == j else -risks_e[j] / scale for j in range(n)] for i in range(n)]
        res = regret({"payoffs": A, "steps": args.steps})
        p_hat = res["row_policy"]
        q_hat = res["column_policy"]
        # independent recomputation of the certificate bounds
        indep_lower = min(sum(p_hat[i] * A[i][j] for i in range(n)) for j in range(n))
        indep_upper = max(sum(A[i][j] * q_hat[j] for j in range(n)) for i in range(n))
        disc = max(abs(indep_lower - res["lower_value"]), abs(indep_upper - res["upper_value"]))
        verify["max_abs_bound_discrepancy"] = max(verify["max_abs_bound_discrepancy"], disc)
        upper_risk_engine = -res["lower_value"] * scale
        lower_risk_engine = -res["upper_value"] * scale
        b_lo = Fraction(lower_risk_engine)
        b_hi = Fraction(upper_risk_engine)
        tol = Fraction(1, 10**9)
        if b_lo - tol <= v_exact <= b_hi + tol:
            verify["bounds_cover_exact_value"] += 1

        frac_p = [Fraction(x) for x in p_hat]
        worst_hat_exact = max(risks[j] * (1 - frac_p[j]) for j in range(n))
        rel_subopt = float((worst_hat_exact - v_exact) / v_exact) if v_exact > 0 else 0.0
        l1_policy = sum(abs(float(frac_p[j] - p_exact[j])) for j in range(n))
        max_policy = max(abs(float(frac_p[j] - p_exact[j])) for j in range(n))

        # exact-risk baselines
        deg = [degree(edges, i) for i in range(n)]
        d_deg = max(range(n), key=lambda i: (deg[i], -i))
        d_load = max(range(n), key=lambda i: (lam[i], -i))
        d_util = max(range(n), key=lambda i: (Fraction(lam[i], mu[i]), -i))
        d_risk = max(range(n), key=lambda i: (risks[i], -i))
        baselines = {
            "best_pure": max(risks[j] for j in range(n) if j != d_risk),
            "max_degree": max(risks[j] for j in range(n) if j != d_deg),
            "max_load": max(risks[j] for j in range(n) if j != d_load),
            "max_utilization": max(risks[j] for j in range(n) if j != d_util),
            "uniform_random": max(risks) * Fraction(n - 1, n),
        }
        active_exact = sum(1 for x in p_exact if x > 0)
        active_hat = sum(1 for x in p_hat if x > 1e-6)
        positive_risks = sum(1 for r in risks if r > 0)
        zero_protected_positive = sum(1 for r, pj in zip(risks, p_exact) if r > 0 and pj == 0)
        records.append({
            "id": sc["id"],
            "edges": edges,
            "lam": lam,
            "mu": mu,
            "W0": str(W0),
            "losses_exact": [str(x) for x in losses],
            "risks_exact": [str(x) for x in risks],
            "losses_engine": losses_e,
            "risks_engine": risks_e,
            "v_exact": str(v_exact),
            "p_exact": [str(x) for x in p_exact],
            "p_hat": p_hat,
            "q_hat": q_hat,
            "worst_hat_exact": str(worst_hat_exact),
            "rel_subopt": rel_subopt,
            "l1_policy": l1_policy,
            "max_policy": max_policy,
            "gap_engine_risk_units": res["duality_gap"] * scale,
            "bounds_risk_units": [lower_risk_engine, upper_risk_engine],
            "active_exact": active_exact,
            "active_hat": active_hat,
            "positive_risks": positive_risks,
            "zero_protected_positive": zero_protected_positive,
            "baselines_exact": {k: str(v) for k, v in baselines.items()},
            "argmax_risk": d_risk,
            "argmax_degree": d_deg,
            "argmax_load": d_load,
            "argmax_util": d_util,
            "sizes_match": calls["size_mismatch"] == 0,
        })

    nrec = len(records)

    def mean(vals):
        return sum(vals) / len(vals) if vals else 0.0

    def pct(vals, q):
        if not vals:
            return 0.0
        s = sorted(vals)
        idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * q))))
        return s[idx]

    rel_sub = [r["rel_subopt"] for r in records]
    l1s = [r["l1_policy"] for r in records]
    gaps = [r["gap_engine_risk_units"] for r in records]
    vs = [float(Fraction(r["v_exact"])) for r in records]
    worst_hats = [float(Fraction(r["worst_hat_exact"])) for r in records]
    active_dist = {}
    zero_fracs = []
    for r in records:
        active_dist[str(r["active_exact"])] = active_dist.get(str(r["active_exact"]), 0) + 1
        if r["positive_risks"]:
            zero_fracs.append(r["zero_protected_positive"] / r["positive_risks"])
    baseline_names = ["best_pure", "max_degree", "max_load", "max_utilization", "uniform_random"]
    baseline_stats = {}
    for name in baseline_names:
        vals = [float(Fraction(r["baselines_exact"][name])) for r in records]
        imp = [float((Fraction(r["baselines_exact"][name]) - Fraction(r["v_exact"])) / Fraction(r["baselines_exact"][name])) if Fraction(r["baselines_exact"][name]) > 0 else 0.0 for r in records]
        imp_vs_hat = [float((Fraction(r["baselines_exact"][name]) - Fraction(r["worst_hat_exact"])) / Fraction(r["baselines_exact"][name])) if Fraction(r["baselines_exact"][name]) > 0 else 0.0 for r in records]
        baseline_stats[name] = {
            "mean_risk": mean(vals),
            "median_risk": pct(vals, 0.5),
            "mean_improvement_vs_exact_pct": 100 * mean(imp),
            "median_improvement_vs_exact_pct": 100 * pct(imp, 0.5),
            "p90_improvement_vs_exact_pct": 100 * pct(imp, 0.9),
            "max_improvement_vs_exact_pct": 100 * max(imp),
            "mean_improvement_vs_regret_pct": 100 * mean(imp_vs_hat),
            "median_improvement_vs_regret_pct": 100 * pct(imp_vs_hat, 0.5),
            "fraction_strictly_worse_than_exact": sum(1 for a, b in zip(vals, vs) if a > b + 1e-12) / nrec,
        }
    # heuristic node-choice agreement with argmax risk
    agree = {}
    for key, name in [("argmax_degree", "max_degree"), ("argmax_load", "max_load"), ("argmax_util", "max_utilization")]:
        agree[name] = sum(1 for r in records if r[key] == r["argmax_risk"]) / nrec

    # convergence by step count on first conv_scenarios
    conv = {}
    subset = records[: min(args.conv_scenarios, nrec)]
    for steps in (100, 300, 1000, 3000, 10000):
        vals = []
        for r in subset:
            risks = [Fraction(x) for x in r["risks_exact"]]
            risks_e = r["risks_engine"]
            scale = max(risks_e)
            A = [[0.0 if i == j else -risks_e[j] / scale for j in range(6)] for i in range(6)]
            res = regret({"payoffs": A, "steps": steps})
            ph = [Fraction(x) for x in res["row_policy"]]
            w = max(risks[j] * (1 - ph[j]) for j in range(6))
            v = Fraction(r["v_exact"])
            vals.append(float((w - v) / v))
        conv[str(steps)] = {"mean_rel_subopt": mean(vals), "median_rel_subopt": pct(vals, 0.5), "max_rel_subopt": max(vals)}

    # payoff-offset check on first conv_scenarios (mathematically equivalent encoding)
    offset_check = []
    for r in subset:
        risks_e = r["risks_engine"]
        scale = max(risks_e)
        A = [[0.0 if i == j else -risks_e[j] / scale for j in range(6)] for i in range(6)]
        B = [[1.0 + A[i][j] for j in range(6)] for i in range(6)]
        rb = regret({"payoffs": B, "steps": args.steps})
        phb = [Fraction(x) for x in rb["row_policy"]]
        risks = [Fraction(x) for x in r["risks_exact"]]
        wb = max(risks[j] * (1 - phb[j]) for j in range(6))
        v = Fraction(r["v_exact"])
        offset_check.append(float((wb - v) / v))
    encoding = {
        "offset_C": 1.0,
        "mean_rel_subopt": mean(offset_check),
        "max_rel_subopt": max(offset_check),
        "scenarios": len(offset_check),
    }

    summary = {
        "scenarios": nrec,
        "mean_v_exact": mean(vs),
        "median_v_exact": pct(vs, 0.5),
        "mean_regret_worst_exact": mean(worst_hats),
        "median_regret_worst_exact": pct(worst_hats, 0.5),
        "regret_rel_subopt_mean": mean(rel_sub),
        "regret_rel_subopt_median": pct(rel_sub, 0.5),
        "regret_rel_subopt_p90": pct(rel_sub, 0.9),
        "regret_rel_subopt_max": max(rel_sub),
        "regret_within_1pct": sum(1 for x in rel_sub if x <= 0.01) / nrec,
        "regret_within_2pct": sum(1 for x in rel_sub if x <= 0.02) / nrec,
        "policy_l1_mean": mean(l1s),
        "policy_l1_median": pct(l1s, 0.5),
        "policy_l1_max": max(l1s),
        "engine_gap_risk_mean": mean(gaps),
        "engine_gap_risk_median": pct(gaps, 0.5),
        "bounds_cover_exact_fraction": verify["bounds_cover_exact_value"] / nrec,
        "active_nodes_distribution": active_dist,
        "mean_active_nodes": mean([r["active_exact"] for r in records]),
        "mean_positive_risk_nodes": mean([r["positive_risks"] for r in records]),
        "mean_fraction_positive_risk_zero_protected": mean(zero_fracs),
        "baselines": baseline_stats,
        "heuristic_pick_argmax_risk_fraction": agree,
        "convergence": conv,
        "encoding_offset_check": encoding,
    }

    out = {
        "experiment": "dartlab-hardening-game",
        "bounty": {"poidh": 1618, "github_discussion": 8, "engine_release": "v0.1.0-preview"},
        "config": {
            "seed": args.seed,
            "scenarios_requested": args.scenarios,
            "nodes": 6,
            "steps": args.steps,
            "cap": str(CAP),
            "conv_scenarios": args.conv_scenarios,
        },
        "environment": {
            "python": sys.version.split()[0],
            "implementation": platform.python_implementation(),
            "platform": platform.platform(),
            "machine": platform.machine(),
        },
        "engines": {"sha256": engine_hashes, "sha256sums_verified": sums_verified},
        "generation": gen_info,
        "verification": verify,
        "summary": summary,
        "case_study_id": 0,
        "scenarios": records,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(out, f, indent=1, sort_keys=True)
        f.write("\n")
    print("wrote", args.out, "scenarios", nrec, "elapsed", round(time.time() - t_start, 2), "s")
    print("verification:", json.dumps(verify, sort_keys=True))
    print("summary:", json.dumps({k: v for k, v in summary.items() if k not in ("convergence",)}, indent=1, sort_keys=True))
    print("convergence:", json.dumps(conv, sort_keys=True))


if __name__ == "__main__":
    main()
