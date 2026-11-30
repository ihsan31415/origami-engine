from __future__ import annotations

"""Evaluation interfaces for single-individual and batch fitness runs."""

import math
import os
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from .backend import require_mujoco
from .constants import (
    TABLE_SERVO_KP,
    TABLE_SERVO_KV,
    VIB_AMP_X,
    VIB_AMP_Z,
    VIB_FREQ,
)
from .dynamics import paper_centroid
from .geometry import build_pattern
from .model import _hinge_targets, compile_model
from .serialization import normalize_creases


def _as_trajectory_vector(trajectory):
    if trajectory is None:
        return np.asarray([1.0, 0.0, 0.0], dtype=float)

    arr = np.asarray(trajectory, dtype=float)
    if arr.ndim == 0:
        raise ValueError("trajectory must be a direction vector or a sequence of points.")
    if arr.ndim == 1:
        if arr.size not in (2, 3):
            raise ValueError("direction vectors must have length 2 or 3.")
        direction = arr.astype(float)
    elif arr.ndim == 2:
        if arr.shape[0] < 2:
            raise ValueError("trajectory waypoint arrays require at least two points.")
        direction = arr[-1] - arr[0]
    else:
        raise ValueError("trajectory must be a vector or 2D waypoint array.")

    norm = np.linalg.norm(direction)
    if not math.isfinite(norm) or norm <= 0.0:
        raise ValueError("trajectory direction must be non-zero and finite.")
    return direction / norm


def compute_forward_displacement(sim_result, trajectory=(1.0, 0.0, 0.0)):
    direction = _as_trajectory_vector(trajectory)
    initial = np.asarray(sim_result.initial_centroid, dtype=float)
    final = np.asarray(sim_result.final_centroid, dtype=float)
    delta = final - initial

    if direction.size == 2:
        delta_2d = np.asarray([delta[0], delta[1]], dtype=float)
        return float(np.dot(delta_2d, direction))

    delta_3d = np.zeros(3, dtype=float)
    delta_3d[:2] = delta
    return float(np.dot(delta_3d, direction))


def _displacement_between(initial, final, direction):
    delta = np.asarray(final, dtype=float) - np.asarray(initial, dtype=float)
    if direction.size == 2:
        return float(np.dot(delta[:2], direction))
    delta_3d = np.zeros(3, dtype=float)
    delta_3d[:2] = delta
    return float(np.dot(delta_3d, direction))


def _n_steps(model, duration):
    dt = float(model.opt.timestep)
    if not math.isfinite(dt) or dt <= 0.0:
        raise ValueError("MuJoCo model has an invalid timestep.")
    return max(1, int(np.ceil(duration / dt - 1e-9)))


def _control_matrix(model, targets, duration, fold_duration, vibrate, amp_x, amp_z, freq_hz):
    """Pre-compute every actuator command for the whole rollout.

    The first ``n_hinges`` columns drive the fold position servos with a
    smooth-step ramp. The final two columns drive the table position servos.
    Their targets include the inverse of the servo's steady-state response so
    the table follows the requested sinusoid (and gravity is compensated).
    No Python callback runs while MuJoCo is stepping.
    """
    targets = np.asarray(targets, dtype=float).reshape(-1)
    n_hinges = targets.size
    if model.nu < n_hinges + 2:
        raise ValueError("compiled model is missing the batch table servos.")

    n_steps = _n_steps(model, duration)
    ctrl = np.zeros((n_steps, model.nu), dtype=float)
    t = np.arange(n_steps, dtype=float) * float(model.opt.timestep)

    phase = np.clip(t / max(float(fold_duration), 1e-12), 0.0, 1.0)
    ramp = phase * phase * (3.0 - 2.0 * phase)
    ctrl[:, :n_hinges] = ramp[:, None] * targets[None, :]

    table_mass = float(model.body_mass[model.body("table").id])
    gravity_ff = table_mass * 9.81 / TABLE_SERVO_KP
    if vibrate:
        w = 2.0 * np.pi * float(freq_hz)
        sin_t = np.sin(w * t)
        cos_t = np.cos(w * t)
        gain = 1.0 - table_mass * w * w / TABLE_SERVO_KP
        damp = TABLE_SERVO_KV * w / TABLE_SERVO_KP
        if amp_x:
            ctrl[:, n_hinges] = float(amp_x) * (gain * sin_t + damp * cos_t)
        ctrl[:, n_hinges + 1] = float(amp_z) * (gain * sin_t + damp * cos_t) + gravity_ff
    else:
        ctrl[:, n_hinges + 1] = gravity_ff
    return ctrl


def _initial_state_and_centroid(model):
    mujoco = require_mujoco("MuJoCo is required to run the simulation.")
    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    nstate = mujoco.mj_stateSize(model, mujoco.mjtState.mjSTATE_FULLPHYSICS.value)
    state = np.empty(nstate, dtype=float)
    mujoco.mj_getState(model, data, state, mujoco.mjtState.mjSTATE_FULLPHYSICS.value)
    return state, paper_centroid(model, data)


def _centroid_from_state(model, state):
    mujoco = require_mujoco("MuJoCo is required to run the simulation.")
    data = mujoco.MjData(model)
    mujoco.mj_setState(model, data, np.ascontiguousarray(state), mujoco.mjtState.mjSTATE_FULLPHYSICS.value)
    mujoco.mj_kinematics(model, data)
    return paper_centroid(model, data)


def _prepare_candidate(item, duration, fold_duration, vibrate, amp_x, amp_z, freq_hz):
    normalized = normalize_creases(item)
    pattern = build_pattern(normalized)
    if not pattern.valid:
        raise ValueError(f"invalid crease pattern: {pattern.reason}")

    model = compile_model(pattern)
    targets = _hinge_targets(pattern, normalized)
    ctrl = _control_matrix(
        model,
        targets,
        duration,
        fold_duration,
        vibrate=vibrate,
        amp_x=amp_x,
        amp_z=amp_z,
        freq_hz=freq_hz,
    )
    initial_state, initial_centroid = _initial_state_and_centroid(model)
    return {
        "model": model,
        "ctrl": ctrl,
        "initial_state": initial_state,
        "initial_centroid": initial_centroid,
        "n_faces": pattern.n_faces,
        "n_loops": len(pattern.loop_edges or []),
    }


def _model_signature(mujoco, model):
    return (
        int(mujoco.mj_stateSize(model, mujoco.mjtState.mjSTATE_FULLPHYSICS.value)),
        int(model.nu),
        int(model.nv),
        int(model.nsensordata),
    )


# A full rollout state history is only an implementation detail of
# ``mujoco.rollout``; fitness needs just the final state. Cap the temporary
# history buffer so a large population cannot blow up peak memory.
_STATE_BUFFER_BUDGET = 128 * 1024 * 1024


def _rollout_group(indices, candidates, workers, direction, errors):
    import mujoco.rollout  # loads the C++ thread-pool wrapper

    mujoco = require_mujoco("MuJoCo is required to run the simulation.")

    nbatch = len(indices)
    nstep = candidates[indices[0]]["ctrl"].shape[0]
    nstate = candidates[indices[0]]["initial_state"].shape[0]

    bytes_per_candidate = max(1, nstep * nstate * np.dtype(float).itemsize)
    chunk = max(1, _STATE_BUFFER_BUDGET // bytes_per_candidate)
    scores = np.full(nbatch, -np.inf, dtype=float)

    for start in range(0, nbatch, chunk):
        stop = min(start + chunk, nbatch)
        sub_indices = indices[start:stop]
        chunk_models = [candidates[i]["model"] for i in sub_indices]
        chunk_initial = np.stack([candidates[i]["initial_state"] for i in sub_indices], axis=0)
        chunk_controls = np.stack([candidates[i]["ctrl"] for i in sub_indices], axis=0)
        nthread = max(1, min(int(workers), len(chunk_models)))
        data = [mujoco.MjData(chunk_models[0]) for _ in range(nthread)]

        states = np.empty((len(chunk_models), nstep, nstate), dtype=float)
        mujoco.rollout.rollout(
            chunk_models,
            data,
            chunk_initial,
            chunk_controls,
            control_spec=int(mujoco.mjtState.mjSTATE_CTRL.value),
            nstep=nstep,
            state=states,
            skip_checks=True,
            persistent_pool=True,
        )

        # Only the final state of each trajectory is needed for fitness.
        finals = states[:, -1, :]
        for offset, idx in enumerate(sub_indices):
            candidate = candidates[idx]
            final_state = finals[offset]
            if not np.isfinite(final_state).all():
                errors[idx] = "simulation produced a non-finite final state"
                continue
            final_centroid = _centroid_from_state(candidate["model"], final_state)
            if not np.isfinite(final_centroid).all():
                errors[idx] = "simulation produced a non-finite centroid"
                continue
            scores[start + offset] = _displacement_between(candidate["initial_centroid"], final_centroid, direction)
        del finals
        del states
        del chunk_controls
        del chunk_initial
    return scores


def _evaluate_batch_with_errors(
    creases_list,
    duration,
    fold_duration,
    trajectory,
    n_workers,
    vibrate,
    amp_x,
    amp_z,
    freq_hz,
):
    if duration <= 0:
        raise ValueError("duration must be positive.")
    direction = _as_trajectory_vector(trajectory)

    items = list(creases_list)
    scores = np.full(len(items), -np.inf, dtype=float)
    errors = [None] * len(items)
    if not items:
        return scores, errors

    workers = int(n_workers) if n_workers is not None else (os.cpu_count() or 1)
    workers = max(1, workers)
    candidates = [None] * len(items)

    with ThreadPoolExecutor(max_workers=min(workers, len(items))) as pool:
        futures = {
            pool.submit(
                _prepare_candidate,
                item,
                duration,
                fold_duration,
                vibrate,
                amp_x,
                amp_z,
                freq_hz,
            ): i
            for i, item in enumerate(items)
        }
        for future, i in futures.items():
            try:
                candidates[i] = future.result()
            except Exception as exc:  # noqa: BLE001 - a bad candidate must not kill the batch
                errors[i] = str(exc) or exc.__class__.__name__

    mujoco = require_mujoco("MuJoCo is required to run the simulation.")
    groups: dict[tuple, list[int]] = {}
    for i, candidate in enumerate(candidates):
        if candidate is None:
            continue
        signature = _model_signature(mujoco, candidate["model"])
        groups.setdefault(signature, []).append(i)

    for indices in groups.values():
        group_scores = _rollout_group(indices, candidates, workers, direction, errors)
        for j, idx in enumerate(indices):
            scores[idx] = group_scores[j]
    return scores, errors


def evaluate_batch(
    creases_list,
    duration=8.0,
    fold_duration=3.0,
    trajectory=(1.0, 0.0, 0.0),
    n_workers=None,
    *,
    vibrate=True,
    amp_x=VIB_AMP_X,
    amp_z=VIB_AMP_Z,
    freq_hz=VIB_FREQ,
):
    """Evaluate a heterogeneous list of crease patterns in parallel.

    Models are compiled concurrently, grouped by MuJoCo size signature, and
    rolled out by ``mujoco.rollout`` in C++ thread-pool batches. Only initial
    and final states are retained for scoring. Invalid or unstable candidates
    receive ``-np.inf`` instead of aborting the batch.
    """
    scores, _ = _evaluate_batch_with_errors(
        creases_list,
        duration,
        fold_duration,
        trajectory,
        n_workers,
        vibrate,
        amp_x,
        amp_z,
        freq_hz,
    )
    return scores


def evaluate_individual(
    creases,
    duration=8.0,
    trajectory=(1.0, 0.0, 0.0),
    fold_duration=3.0,
    vibrate=True,
    amp_x=VIB_AMP_X,
    amp_z=VIB_AMP_Z,
    freq_hz=VIB_FREQ,
    return_details=False,
):
    """Evaluate one crease configuration and return net forward displacement."""
    if duration <= 0:
        raise ValueError("duration must be positive.")

    normalized = normalize_creases(creases)
    pattern = build_pattern(normalized)
    if not pattern.valid:
        raise ValueError(f"invalid crease pattern: {pattern.reason}")

    mujoco = require_mujoco("MuJoCo is required to run the simulation.")
    model = compile_model(pattern)
    targets = _hinge_targets(pattern, normalized)
    ctrl = _control_matrix(
        model,
        targets,
        duration,
        fold_duration,
        vibrate=vibrate,
        amp_x=amp_x,
        amp_z=amp_z,
        freq_hz=freq_hz,
    )

    data = mujoco.MjData(model)
    mujoco.mj_forward(model, data)
    initial_centroid = paper_centroid(model, data)
    for row in ctrl:
        data.ctrl[:] = row
        mujoco.mj_step(model, data)

    if not np.isfinite(data.qpos).all():
        raise FloatingPointError("unstable simulation: non-finite joint coordinates produced.")

    # MuJoCo's kinematics lag the integrated qpos by one step; refresh them so
    # the single-individual path scores exactly the same final state that
    # ``evaluate_batch`` reconstructs from the rollout output.
    mujoco.mj_kinematics(model, data)
    final_centroid = paper_centroid(model, data)
    displacement = _displacement_between(initial_centroid, final_centroid, _as_trajectory_vector(trajectory))

    if return_details:
        return {
            "displacement": float(displacement),
            "initial_centroid": np.asarray(initial_centroid, dtype=float),
            "final_centroid": np.asarray(final_centroid, dtype=float),
            "duration": float(duration),
            "trajectory": np.asarray(_as_trajectory_vector(trajectory), dtype=float),
            "n_faces": pattern.n_faces,
            "n_loops": len(pattern.loop_edges or []),
        }
    return float(displacement)


def _evaluate_worker(item, duration, trajectory, fold_duration, vibrate, amp_x, amp_z, freq_hz):
    return evaluate_individual(
        item,
        duration=duration,
        trajectory=trajectory,
        fold_duration=fold_duration,
        vibrate=vibrate,
        amp_x=amp_x,
        amp_z=amp_z,
        freq_hz=freq_hz,
    )


def evaluate_population(
    individuals,
    duration=8.0,
    trajectory=(1.0, 0.0, 0.0),
    fold_duration=3.0,
    vibrate=True,
    amp_x=VIB_AMP_X,
    amp_z=VIB_AMP_Z,
    freq_hz=VIB_FREQ,
    workers=1,
    error_policy="raise",
):
    """Evaluate a list of GA individuals and return one score per individual.

    The legacy signature is preserved, but evaluation is now delegated to the
    C++ thread-pool batch path. ``workers`` is interpreted as the number of
    worker threads (``None``/``<=1`` means one).
    """
    items = list(individuals)
    n_workers = max(1, int(workers)) if workers is not None else 1
    scores, errors = _evaluate_batch_with_errors(
        items,
        duration,
        fold_duration,
        trajectory,
        n_workers,
        vibrate,
        amp_x,
        amp_z,
        freq_hz,
    )

    results = []
    for i, score in enumerate(scores):
        if np.isfinite(score):
            results.append(float(score))
            continue
        if error_policy == "raise":
            reason = errors[i] or "evaluation failed"
            raise RuntimeError(f"individual {i} failed during evaluation: {reason}")
        results.append(float("nan"))
    return results


__all__ = [
    "_as_trajectory_vector",
    "compute_forward_displacement",
    "evaluate_batch",
    "evaluate_individual",
    "evaluate_population",
]
