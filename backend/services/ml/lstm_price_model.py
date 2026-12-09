"""PyTorch LSTM for next-bar return prediction.

Architecture: 2-layer LSTM over a 32-bar feature window -> MLP head -> scalar return.
Trained with Huber (SmoothL1) loss on standardized forward 1-bar returns. See train.py.
"""
from __future__ import annotations
import numpy as np
import torch
import torch.nn as nn


class LSTMPriceModel(nn.Module):
    def __init__(self, input_size: int = 9, hidden: int = 64, layers: int = 2, dropout: float = 0.1):
        super().__init__()
        self.lstm = nn.LSTM(
            input_size,
            hidden,
            num_layers=layers,
            batch_first=True,
            dropout=dropout if layers > 1 else 0.0,
        )
        self.head = nn.Sequential(
            nn.LayerNorm(hidden),
            nn.Linear(hidden, 32),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(32, 1),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, seq_len, features)
        out, _ = self.lstm(x)
        last = out[:, -1, :]
        return self.head(last)


def make_sequences(
    features: np.ndarray,
    targets: np.ndarray,
    seq_len: int = 32,
) -> tuple[np.ndarray, np.ndarray]:
    """Build sliding windows aligned with inference.

    Each window X[i] = features[i : i + seq_len] ends at bar t = i + seq_len - 1,
    and is paired with targets[t] (the forward return from bar t -> t + 1).
    """
    n = len(features)
    if n < seq_len:
        return (
            np.empty((0, seq_len, features.shape[1]), dtype=np.float32),
            np.empty((0,), dtype=np.float32),
        )
    X, y = [], []
    for i in range(n - seq_len + 1):
        X.append(features[i : i + seq_len])
        y.append(targets[i + seq_len - 1])
    return np.asarray(X, dtype=np.float32), np.asarray(y, dtype=np.float32)
