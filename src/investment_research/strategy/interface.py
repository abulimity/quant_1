from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd


class WeightError(ValueError):
    """Raised when strategy output violates the target-weight contract."""


@dataclass
class TargetWeights:
    weights: pd.DataFrame
    diagnostics: dict[str, Any] = field(default_factory=dict)


def validate_target_weights(output: TargetWeights | pd.DataFrame, data: pd.DataFrame, assets: list[str]) -> TargetWeights:
    result = output if isinstance(output, TargetWeights) else TargetWeights(output)
    weights = result.weights
    if not isinstance(weights, pd.DataFrame):
        raise WeightError("weights must be a DataFrame")
    if not weights.index.equals(data.index):
        raise WeightError("weights index must match strategy input index")
    if list(weights.columns) != list(assets):
        raise WeightError("weights columns must match assets")
    values = weights.to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise WeightError("weights must be finite")
    if (values < 0).any():
        raise WeightError("weights must be nonnegative")
    if (values.sum(axis=1) > 1 + 1e-12).any():
        raise WeightError("weights row sum must not exceed 1")
    return result
