"""Unsupervised detectors trained on healthy windows only.

Both learn "what normal looks like" and score distance from it, so they can flag failure types
they never saw (unlike a classifier, which needs labelled examples of every failure).
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt
import torch
from sklearn.ensemble import IsolationForest
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from torch import nn

from ml.detection.config import IsolationForestCfg, LSTMCfg
from ml.detection.data import WindowData


class IsolationForestDetector:
    """Isolation Forest on per-window summary statistics (mean/std/min/max/last/slope per series).

    Anomalies are easy to isolate with random axis-aligned splits, so they get short average
    path lengths. Fast, no GPU, a strong tabular baseline.
    """

    name = "isolation_forest"

    def __init__(self, cfg: IsolationForestCfg, seed: int) -> None:
        self.pipeline = Pipeline(
            [
                ("impute", SimpleImputer(strategy="median", keep_empty_features=True)),
                (
                    "forest",
                    IsolationForest(
                        n_estimators=cfg.n_estimators,
                        max_samples=cfg.max_samples,
                        random_state=seed,
                        n_jobs=1,
                    ),
                ),
            ]
        )

    def fit(self, train: WindowData) -> None:
        self.pipeline.fit(train.features)

    def score(self, data: WindowData) -> npt.NDArray[np.float64]:
        return np.asarray(-self.pipeline.score_samples(data.features), dtype=np.float64)


class LSTMAutoencoder(nn.Module):
    """Sequence -> small latent vector -> sequence. Trained to rebuild healthy windows only,
    so it rebuilds unfamiliar (faulty) ones badly; the reconstruction error is the anomaly score.
    """

    mean: torch.Tensor
    std: torch.Tensor

    def __init__(self, n_series: int, hidden: int, latent: int, clip_z: float) -> None:
        super().__init__()
        self.clip_z = clip_z
        self.encoder = nn.LSTM(n_series, hidden, batch_first=True)
        self.to_latent = nn.Linear(hidden, latent)
        self.from_latent = nn.Linear(latent, hidden)
        self.decoder = nn.LSTM(hidden, hidden, batch_first=True)
        self.out = nn.Linear(hidden, n_series)
        # Scaling statistics travel with the model so a registered model is self-contained.
        self.register_buffer("mean", torch.zeros(n_series))
        self.register_buffer("std", torch.ones(n_series))

    def normalize(self, x: torch.Tensor) -> torch.Tensor:
        return torch.clamp((x - self.mean) / self.std, -self.clip_z, self.clip_z)

    def forward(self, z: torch.Tensor) -> torch.Tensor:
        """`z` is already normalized, shape (batch, steps, series)."""
        _, (h, _) = self.encoder(z)
        code = self.to_latent(h[-1])
        repeated = self.from_latent(code).unsqueeze(1).repeat(1, z.shape[1], 1)
        decoded, _ = self.decoder(repeated)
        return torch.as_tensor(self.out(decoded))


class LSTMAutoencoderDetector:
    name = "lstm_autoencoder"

    def __init__(self, cfg: LSTMCfg, seed: int) -> None:
        self.cfg = cfg
        self.seed = seed
        self.model: LSTMAutoencoder | None = None

    def fit(self, train: WindowData) -> None:
        cfg = self.cfg
        torch.set_num_threads(cfg.torch_threads)
        torch.manual_seed(self.seed)
        x = torch.from_numpy(train.sequences)
        n_series = x.shape[2]
        model = LSTMAutoencoder(n_series, cfg.hidden, cfg.latent, cfg.clip_z)
        flat = x.reshape(-1, n_series)
        model.mean = flat.mean(dim=0)
        # Floor the std so a series that is flat while healthy (e.g. error ratio = 0) does not
        # turn every tiny wobble into a huge z-score; clip_z bounds the rest.
        model.std = torch.clamp(flat.std(dim=0), min=1e-3) + 0.05 * flat.abs().mean(dim=0)
        z = model.normalize(x)
        optimiser = torch.optim.Adam(model.parameters(), lr=cfg.lr, weight_decay=cfg.weight_decay)
        generator = torch.Generator().manual_seed(self.seed)
        model.train()
        for _ in range(cfg.epochs):
            order = torch.randperm(len(z), generator=generator)
            for start in range(0, len(z), cfg.batch_size):
                batch = z[order[start : start + cfg.batch_size]]
                loss = torch.mean((model(batch) - batch) ** 2)
                optimiser.zero_grad()
                loss.backward()  # type: ignore[no-untyped-call]
                nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                optimiser.step()
        model.eval()
        self.model = model

    def score(self, data: WindowData) -> npt.NDArray[np.float64]:
        if self.model is None:
            raise RuntimeError("fit() before score()")
        return lstm_scores(self.model, data.sequences, self.cfg.top_k_series)


def lstm_scores(
    model: LSTMAutoencoder, sequences: npt.NDArray[np.float32], top_k: int
) -> npt.NDArray[np.float64]:
    """Anomaly score per window: mean of the k worst per-series reconstruction errors."""
    model.eval()
    with torch.no_grad():
        z = model.normalize(torch.from_numpy(sequences))
        per_series = ((model(z) - z) ** 2).mean(dim=1)  # (n, series)
        worst = per_series.topk(min(top_k, per_series.shape[1]), dim=1).values.mean(dim=1)
        return np.asarray(worst.numpy(), dtype=np.float64)
