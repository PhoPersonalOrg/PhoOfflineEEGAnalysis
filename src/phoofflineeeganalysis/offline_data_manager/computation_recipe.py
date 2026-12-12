"""Required EEG computation recipe: default goals + YAML/UI overlay extras and params."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from phopymnehelper.analysis.computations.cache import DiskComputationCache
from phopymnehelper.analysis.computations.eeg_registry import EEG_COMPUTATION_IDS_ORDERED, EEGComputationRegistryHelper
from phopymnehelper.analysis.computations.engine import GraphExecutor
from phopymnehelper.analysis.computations.protocol import PROTOCOL_VERSION, SessionFingerprint

DEFAULT_COMPUTATION_RECIPE: Dict[str, Any] = {
    "extra_goals": [],
    "global_params": {
        "mask_bad_annotated_times": False,
    },
    "params_by_node": {},
}


def default_required_goals() -> Tuple[str, ...]:
    """Return the always-required computation ids (code-defined)."""
    return tuple(EEG_COMPUTATION_IDS_ORDERED)


def normalize_recipe(raw: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Return a deep-copied recipe dict with required keys filled from defaults."""
    base = deepcopy(DEFAULT_COMPUTATION_RECIPE)
    if not isinstance(raw, Mapping):
        return base
    extras = raw.get("extra_goals")
    if extras is not None:
        if isinstance(extras, str):
            extras = [extras]
        base["extra_goals"] = [str(x) for x in list(extras) if str(x).strip()]
    if isinstance(raw.get("global_params"), Mapping):
        merged_global = dict(base["global_params"])
        merged_global.update(dict(raw["global_params"]))
        base["global_params"] = merged_global
    if isinstance(raw.get("params_by_node"), Mapping):
        merged_by_node: Dict[str, Dict[str, Any]] = dict(base["params_by_node"])
        for node_id, params in raw["params_by_node"].items():
            if isinstance(params, Mapping):
                merged_by_node[str(node_id)] = dict(params)
        ## END for node_id, params in raw["params_by_node"].items()...

        base["params_by_node"] = merged_by_node
    return base


def recipe_from_process_defaults(process_defaults: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """Extract and normalize ``computation_recipe`` from process_defaults."""
    if not isinstance(process_defaults, Mapping):
        return normalize_recipe(None)
    return normalize_recipe(process_defaults.get("computation_recipe"))


def registered_computation_ids() -> Tuple[str, ...]:
    """Return all registered EEG node ids (ensuring the default registry is populated)."""
    reg = EEGComputationRegistryHelper.ensure_default_eeg_registry()
    return reg.all_ids()


def optional_registered_goals() -> Tuple[str, ...]:
    """Registered nodes that are not in the always-required default ordered set."""
    required = set(default_required_goals())
    return tuple(nid for nid in registered_computation_ids() if nid not in required)


def validate_extra_goals(extra_goals: Sequence[str]) -> List[str]:
    """Return validated extra goal ids; raise ``ValueError`` for unknown ids."""
    reg = EEGComputationRegistryHelper.ensure_default_eeg_registry()
    required = set(default_required_goals())
    out: List[str] = []
    seen = set()
    for raw in extra_goals:
        nid = str(raw).strip()
        if not nid or nid in seen:
            continue
        if nid not in reg:
            raise ValueError(f"Unknown computation goal {nid!r}; registered={list(reg.all_ids())}")
        if nid in required:
            # Silently ignore extras that duplicate always-required defaults.
            continue
        seen.add(nid)
        out.append(nid)
    ## END for raw in extra_goals...

    return out


def effective_goals(recipe: Optional[Mapping[str, Any]] = None) -> Tuple[str, ...]:
    """Return unique required goals: defaults + validated extras (defaults first)."""
    norm = normalize_recipe(recipe)
    extras = validate_extra_goals(norm.get("extra_goals") or [])
    ordered = list(default_required_goals())
    seen = set(ordered)
    for nid in extras:
        if nid not in seen:
            ordered.append(nid)
            seen.add(nid)
    ## END for nid in extras...

    return tuple(ordered)


def effective_global_params(recipe: Optional[Mapping[str, Any]] = None) -> Dict[str, Any]:
    return dict(normalize_recipe(recipe)["global_params"])


def effective_params_by_node(recipe: Optional[Mapping[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    raw = normalize_recipe(recipe).get("params_by_node") or {}
    return {str(k): dict(v) for k, v in raw.items() if isinstance(v, Mapping)}


def merge_node_params(recipe: Optional[Mapping[str, Any]], node_id: str) -> Dict[str, Any]:
    """Merge global + per-node params for *node_id* (same rule as GraphExecutor.merge_params)."""
    return GraphExecutor.merge_params(effective_global_params(recipe), effective_params_by_node(recipe).get(node_id, {}))


def expected_cache_keys_for_session(session: SessionFingerprint, recipe: Optional[Mapping[str, Any]] = None, goals: Optional[Sequence[str]] = None) -> Dict[str, Dict[str, Any]]:
    """Compute expected cache keys / provenance meta for each expanded node under *recipe*."""
    reg = EEGComputationRegistryHelper.ensure_default_eeg_registry()
    goal_list = list(goals) if goals is not None else list(effective_goals(recipe))
    expanded = GraphExecutor.expand_required_nodes(reg, set(goal_list))
    order = GraphExecutor.topological_sort(reg, expanded)
    global_params = effective_global_params(recipe)
    params_by_node = effective_params_by_node(recipe)
    dep_keys: Dict[str, str] = {}
    out: Dict[str, Dict[str, Any]] = {}
    for nid in order:
        node = reg.get(nid)
        merged = GraphExecutor.merge_params(global_params, params_by_node.get(nid, {}))
        params_digest = node.effective_params_fingerprint(merged)
        dep_key_tuple = tuple(dep_keys[d] for d in sorted(node.deps))
        cache_key = DiskComputationCache.compute_chained_cache_key(session, node, params_digest, dep_key_tuple)
        dep_keys[nid] = cache_key
        out[nid] = {
            "node_id": nid,
            "cache_key_hex": cache_key,
            "params_json": json.dumps(merged, sort_keys=True, default=str),
            "params_digest": params_digest,
            "node_version": node.version,
            "protocol_version": PROTOCOL_VERSION,
            "dep_keys_json": json.dumps(list(dep_key_tuple)),
        }
    ## END for nid in order...

    return out


def merge_process_defaults_recipe(process_defaults: Mapping[str, Any], recipe_updates: Mapping[str, Any]) -> Dict[str, Any]:
    """Deep-merge recipe updates into a copy of process_defaults."""
    out = dict(process_defaults)
    current = normalize_recipe(out.get("computation_recipe"))
    patch = deepcopy(current)
    if "extra_goals" in recipe_updates:
        patch["extra_goals"] = validate_extra_goals(recipe_updates.get("extra_goals") or [])
    if "global_params" in recipe_updates and isinstance(recipe_updates["global_params"], Mapping):
        gp = dict(current["global_params"])
        gp.update(dict(recipe_updates["global_params"]))
        patch["global_params"] = gp
    if "params_by_node" in recipe_updates and isinstance(recipe_updates["params_by_node"], Mapping):
        pbn = dict(current["params_by_node"])
        for nid, params in recipe_updates["params_by_node"].items():
            if isinstance(params, Mapping):
                pbn[str(nid)] = dict(params)
        ## END for nid, params in recipe_updates["params_by_node"].items()...

        patch["params_by_node"] = pbn
    out["computation_recipe"] = patch
    return out


__all__ = [
    "DEFAULT_COMPUTATION_RECIPE",
    "default_required_goals",
    "normalize_recipe",
    "recipe_from_process_defaults",
    "registered_computation_ids",
    "optional_registered_goals",
    "validate_extra_goals",
    "effective_goals",
    "effective_global_params",
    "effective_params_by_node",
    "merge_node_params",
    "expected_cache_keys_for_session",
    "merge_process_defaults_recipe",
]
