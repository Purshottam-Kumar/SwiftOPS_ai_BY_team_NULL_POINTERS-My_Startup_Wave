# SwiftOps AI — Proactive Rider Repositioning Benchmark Report

> [!NOTE]
> All metrics, confidence intervals, and hypothesis tests in this report are derived from deterministic, synthetic **SimPy Digital Twin** simulations. They represent controlled simulation outcomes under explicit model assumptions, **not** real-world operational guarantees.

---

## 1. Executive Summary

SwiftOps AI evaluates whether **demand-aware proactive rider repositioning** (`selective_surge`) improves delivery responsiveness over a **no-repositioning baseline** (`BaselineDispatcher` + `BaselineRandomStorePolicy`) without incurring the excessive deadhead travel observed in uncalibrated repositioning.

On **30 completely unseen holdout seeds (`91–120`)** across **3 operating scenarios** (**180 total simulation runs**, 90 paired runs with identical SHA-256 demand fingerprints):

- **Primary outcome (`average_delivery_time_minutes`):** `selective_surge` reduced mean delivery time by **`0.83` to `0.89` minutes (`~9.0%–9.3%`)**, improving in **`30/30` seeds (`100%`)** in every scenario (`p_t < 1e-14`, `p_w = 1.83e-06`).
- **Secondary responsiveness & fairness:** Mean pickup ETA dropped by **`0.85` to `0.89` minutes (`33.5%–45.3%`)** (`30/30` seeds), P95 delivery time dropped by **`0.68` to `0.98` minutes**, and rider busy-time coefficient of variation (CV) dropped by **`0.11` to `0.12` (`16.0%–23.3%`)**.
- **SLA attainment:** Gains were **modest** (**`+0.25` to `+0.57` percentage points**, median `0.00` pp) because baseline SLA attainment was already `92.6%–93.0%`. Under `15`-rider surge, SLA did **not** reach significance on Wilcoxon (`p_w = 0.0801`) or survive multiple-comparison correction.
- **Distance trade-off:** Total rider distance increased by **`+8.25` to `+10.67` km (`+5.88%` to `+6.67%`)** per 4-hour run due to `+30.0` to `+34.0` km of repositioning travel partially offset by `-21.8` to `-23.3` km shorter order-pickup legs.

---

## 2. Problem and Experiment Objective

In quick-commerce delivery, riders who complete a drop-off remain idle at customer locations (`±0.012°` around dark stores) until assigned to a new order. Under localized demand surges or reduced fleet capacity, waiting for assignment at customer locations increases pickup ETA.

An initial uncalibrated repositioning configuration (`aggressive_ref` in [localized-demand-repositioning-30-seeds.json](file:///Users/keshavkumar/Desktop/codered/backend/localized-demand-repositioning-30-seeds.json), seeds `1–30`) cut pickup ETA by `1.71–1.83` min but triggered `61–65` moves per 4-hour run and increased total rider distance by **`+80%` to `+92%`**.

**Objective:** Validate whether the calibrated, cost-aware `selective_surge` strategy preserves meaningful delivery-time and pickup-ETA improvements on **unseen holdout seeds (`91–120`)** while keeping total rider-distance overhead low.

---

## 3. Digital Twin Architecture & Simulation Assumptions

Implemented in [engine.py](file:///Users/keshavkumar/Desktop/codered/backend/app/simulation/engine.py) and [repositioning.py](file:///Users/keshavkumar/Desktop/codered/backend/app/simulation/repositioning.py):

- **Network:** 3 Bengaluru dark stores (`DS-01` Indiranagar, `DS-02` Koramangala, `DS-03` CBD), 6 SKUs (`SKU-001`–`SKU-006`, initial stock `18–30` units/SKU/store, no mid-run replenishment), `2` pickers per store.
- **Travel model:** Straight-line Haversine distance at a constant `18.0 km/h` (no road network routing, traffic, or weather delays).
- **Duration & SLA:** `240.0` simulated minutes (`4` hours); `30.0`-minute SLA target from order creation to delivery.
- **Dispatch & store selection:** Both arms use `BaselineDispatcher` (nearest available rider) and `BaselineRandomStorePolicy` so repositioning is isolated as the sole independent variable.
- **Metric separation:** Repositioning travel is tracked separately in `repositioning_distance_km` and `repositioning_count`; `delivery_distance_km` and `cumulative_busy_minutes` / `rider_utilization` reflect order-fulfilment work only.

---

## 4. Baseline vs. `selective_surge` Configurations

| Parameter | `baseline` (`repositioning_off`) | `selective_surge` (`repositioning_on`) |
|---|---|---|
| `enabled` | `False` | `True` |
| `check_interval_minutes` | — | `5.0` |
| `short_window_minutes` / `baseline_window_minutes` | — | `15.0` / `60.0` |
| `min_observations` | — | `6` |
| `supply_radius_km` | — | `1.0` |
| `min_eta_improvement_minutes` | — | `3.0` |
| `max_in_flight_per_store` / `max_moves_per_interval` | — | `1` / `1` |
| `cooldown_minutes` | — | `25.0` |
| `min_surge_ratio` / `min_deficit` | — | `1.40` / `1.0` |
| `cost_aware` / `repositioning_cost_weight` / `min_net_benefit_minutes` | — | `True` / `1.0` / `1.5` |

---

## 5. Experimental Methodology & Seed Hygiene

- **Seed separation:**
  - **Seeds `1–20`:** Used exclusively for parameter calibration (`training` split in [repositioning-calibration-30-seeds.json](file:///Users/keshavkumar/Desktop/codered/backend/repositioning-calibration-30-seeds.json)).
  - **Seeds `21–30`:** Used for initial calibration holdout (`holdout` split in `repositioning-calibration-30-seeds.json`, and included in `1–30` of `localized-demand-repositioning-30-seeds.json`).
  - **Seeds `91–120`:** **30 completely unseen holdout seeds** used for this final evaluation ([final-demo-selective-surge-seeds-91-120.json](file:///Users/keshavkumar/Desktop/codered/backend/final-demo-selective-surge-seeds-91-120.json)), excluded from all prior calibration or benchmark artifacts.
- **Three scenarios (`30` seeds × `2` arms = `60` runs each; `180` total runs):**
  1. `uniform_normal`: `30` riders, `24.0` orders/hr, uniform store draw.
  2. `surge_30_riders`: `30` riders, `24.0` orders/hr, `DemandSurgeConfig` targeting `DS-01` at `60%` probability during `t = 60–120` min.
  3. `surge_15_riders`: `15` riders, `24.0` orders/hr, same `DS-01` `60–120` min surge.
- **Paired demand fingerprints:** Verified `90/90` pairs shared identical 64-character SHA-256 `demand_fingerprint`s across baseline and `selective_surge`.
- **Statistical methods:** Per-seed paired differences (`selective_surge − baseline`), `10,000`-resample paired percentile bootstrap 95% confidence intervals (`seed=20261211`), two-sided paired `t`-tests (`df = 29`), and continuity-corrected Wilcoxon signed-rank tests.

---

## 6. Results by Scenario (`Seeds 91–120`)

### 6.1 Scenario 1: `uniform_normal` (`30` riders, `24` orders/hr)

| Metric | Baseline Mean | `selective_surge` Mean | Mean Diff (`ON − OFF`) | Median Diff | SD | Improved | 95% Bootstrap CI | `p_t` / `p_w` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Avg delivery (min)** *(Primary)* | `9.1481` | `8.3177` | `-0.8304` (`-9.08%`) | `-0.8521` | `0.1646` | `30/30` | `[-0.8881, -0.7705]` | `7.99e-15` / `1.83e-06` |
| Avg pickup ETA (min) | `1.8910` | `1.0417` | `-0.8493` (`-44.91%`) | `-0.8830` | `0.1551` | `30/30` | `[-0.9031, -0.7929]` | `4.00e-15` / `1.83e-06` |
| P95 delivery (min) | `13.0114` | `12.0337` | `-0.9778` (`-7.51%`) | `-0.8381` | `0.5404` | `29/30` | `[-1.1724, -0.7920]` | `8.08e-11` / `2.70e-06` |
| SLA attainment (pp) | `93.01%` | `93.58%` | `+0.5708` pp | `0.0000` | `0.8939` | `11/30` | `[+0.2787, +0.9019]` | `1.53e-03` / `3.84e-03` |
| Rider busy-time CV | `0.6974` | `0.5857` | `-0.1117` (`-16.02%`) | `-0.0885` | `0.1076` | `26/30` | `[-0.1513, -0.0746]` | `3.80e-06` / `1.30e-05` |
| Total distance (km) | `140.2080` | `148.4548` | `+8.2468` (`+5.88%`) | `+7.7568` | `4.3948` | `0/30` | `[+6.8194, +9.8905]` | `3.53e-11` / `1.83e-06` |

*(Additional means: Completed `88.00 → 88.53`; Delivery distance `140.21 → 118.42` km; Repositioning distance `0.00 → 30.03` km across `22.37` moves; Rider utilization `0.0655 → 0.0552`.)*

### 6.2 Scenario 2: `surge_30_riders` (`30` riders, `DS-01` `60–120` min surge)

| Metric | Baseline Mean | `selective_surge` Mean | Mean Diff (`ON − OFF`) | Median Diff | SD | Improved | 95% Bootstrap CI | `p_t` / `p_w` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Avg delivery (min)** *(Primary)* | `9.0925` | `8.2499` | `-0.8426` (`-9.27%`) | `-0.8336` | `0.1487` | `30/30` | `[-0.8950, -0.7909]` | `5.77e-15` / `1.83e-06` |
| Avg pickup ETA (min) | `1.8752` | `1.0256` | `-0.8496` (`-45.31%`) | `-0.8367` | `0.1422` | `30/30` | `[-0.9002, -0.8006]` | `5.33e-15` / `1.83e-06` |
| P95 delivery (min) | `13.0023` | `12.0816` | `-0.9206` (`-7.08%`) | `-0.8299` | `0.5116` | `30/30` | `[-1.1055, -0.7447]` | `9.13e-11` / `1.83e-06` |
| SLA attainment (pp) | `92.71%` | `92.98%` | `+0.2777` pp | `0.0000` | `0.4710` | `8/30` | `[+0.1120, +0.4531]` | `3.08e-03` / `1.42e-02` |
| Rider busy-time CV | `0.7210` | `0.6041` | `-0.1169` (`-16.22%`) | `-0.1275` | `0.1143` | `24/30` | `[-0.1572, -0.0773]` | `4.75e-06` / `4.65e-05` |
| Total distance (km) | `139.4704` | `148.6161` | `+9.1457` (`+6.56%`) | `+8.9870` | `4.6398` | `0/30` | `[+7.5628, +10.7788]` | `1.13e-11` / `1.83e-06` |

*(Additional means: Surge-window pickup ETA `1.7511 → 0.8822` min (`-49.62%`); Completed `88.43 → 88.70`; Delivery distance `139.47 → 117.18` km; Repositioning distance `0.00 → 31.43` km across `22.53` moves; Rider utilization `0.0651 → 0.0547`.)*

### 6.3 Scenario 3: `surge_15_riders` (`15` riders, `DS-01` `60–120` min surge)

| Metric | Baseline Mean | `selective_surge` Mean | Mean Diff (`ON − OFF`) | Median Diff | SD | Improved | 95% Bootstrap CI | `p_t` / `p_w` |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **Avg delivery (min)** *(Primary)* | `9.8681` | `8.9813` | `-0.8868` (`-8.99%`) | `-0.9286` | `0.1847` | `30/30` | `[-0.9517, -0.8205]` | `4.44e-15` / `1.83e-06` |
| Avg pickup ETA (min) | `2.6410` | `1.7555` | `-0.8855` (`-33.53%`) | `-0.9009` | `0.1783` | `30/30` | `[-0.9486, -0.8228]` | `7.11e-15` / `1.83e-06` |
| P95 delivery (min) | `13.6606` | `12.9850` | `-0.6756` (`-4.95%`) | `-0.4978` | `0.6485` | `28/30` | `[-0.9078, -0.4590]` | `3.58e-06` / `4.00e-06` |
| SLA attainment (pp) | `92.63%` | `92.88%` | `+0.2455` pp | `0.0000` | `0.6193` | `7/30` | `[+0.0359, +0.4762]` | `3.83e-02` / `8.01e-02` |
| Rider busy-time CV | `0.5091` | `0.3906` | `-0.1185` (`-23.28%`) | `-0.1183` | `0.0723` | `30/30` | `[-0.1442, -0.0935]` | `7.17e-10` / `1.83e-06` |
| Total distance (km) | `159.8989` | `170.5703` | `+10.6714` (`+6.67%`) | `+10.9086` | `4.7274` | `0/30` | `[+8.9843, +12.3143]` | `4.42e-13` / `1.83e-06` |

*(Additional means: Surge-window pickup ETA `3.0950 → 2.0947` min (`-32.32%`); Completed `88.37 → 88.60`; Delivery distance `159.90 → 136.60` km; Repositioning distance `0.00 → 33.97` km across `20.87` moves; Rider utilization `0.1492 → 0.1275`.)*

---

## 7. Statistical Interpretation, Trade-Offs & Limitations

- **Primary outcome:** `average_delivery_time_minutes` improved in all `30/30` seeds in every scenario (`-0.83` to `-0.89` min; max single-seed share `4.3%–4.7%`), confirming the effect is uniform across seeds rather than outlier-driven.
- **Multiple-comparison correction:** Across `15` secondary tests (`3` scenarios × `5` secondary metrics; Bonferroni `α = 0.05 / 15 = 0.0033`), pickup ETA, P95 delivery time, workload CV, and total rider distance remain well below `0.0033`. SLA attainment (`+0.25` to `+0.57` pp, median `0.00` pp) is **not** consistently significant (`surge_15_riders` Wilcoxon `p_w = 0.0801`, `p_t = 0.0383`; `surge_30_riders` `p_w = 0.0142`).
- **Model limitations:** Straight-line Haversine travel without traffic/routing, fixed `18 km/h` speed, no mid-run inventory replenishment, and non-interruptible repositioning legs.

---

## 8. Reproducibility & Artifacts

- **Primary artifact:** [final-demo-selective-surge-seeds-91-120.json](file:///Users/keshavkumar/Desktop/codered/backend/final-demo-selective-surge-seeds-91-120.json)
- **Prior calibration & reference artifacts:**
  - [repositioning-calibration-30-seeds.json](file:///Users/keshavkumar/Desktop/codered/backend/repositioning-calibration-30-seeds.json) (`training`: seeds `1–20`; `holdout`: seeds `21–30`)
  - [localized-demand-repositioning-30-seeds.json](file:///Users/keshavkumar/Desktop/codered/backend/localized-demand-repositioning-30-seeds.json) (`aggressive_ref`, seeds `1–30`)
- **Reproduce primary artifact:**
  ```bash
  cd backend && .venv/bin/python -B -c "
  import json
  from pathlib import Path
  from app.benchmarking.localized_demand_repositioning_experiment import run_localized_demand_repositioning_experiment
  from app.simulation.repositioning import build_calibrated_repositioning_config

  report = run_localized_demand_repositioning_experiment(
      seeds=tuple(range(91, 121)),
      repositioning_config=build_calibrated_repositioning_config('selective_surge'),
  )
  Path('final-demo-selective-surge-seeds-91-120.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
  "
  ```

---

## 9. Hackathon Presentation Conclusions

In our SimPy digital twin across 30 unseen holdout seeds (`91–120`), calibrated proactive repositioning (`selective_surge`) consistently reduced average delivery time by **`~9%` (`0.83–0.89` min)**, cut pickup ETA by **`34%–45%`**, and lowered rider workload inequality by **`16%–23%`**, at a transparent **`+5.9%–6.7%` total rider-distance cost**—while SLA gains (`+0.25–0.57` pp) remained modest when baseline SLA already exceeded `92%`.
