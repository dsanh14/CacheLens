"""Real request logs from SWE-smith agent trajectories.

Source: https://huggingface.co/datasets/SWE-bench/SWE-smith-trajectories (MIT
license, verified on the dataset card), the trajectories released with SWE-smith
(Yang et al., 2025, https://arxiv.org/abs/2504.21798).

- ``fetch.py`` downloads a fixed, committed sample of trajectories (``sample.json``)
  through the Hugging Face rows API, using only the standard library.
- ``convert.py`` turns each trajectory into Contract-1 records, one per model call.

Neither the fetched rows nor the converted log are committed; they go under ``data/``.
"""
