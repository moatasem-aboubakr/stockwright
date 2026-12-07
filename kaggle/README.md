# kaggle/

Packaging that runs the full experiment protocol as private Kaggle kernels. The steps (authenticate, build,
push, pull, publish) and the compute estimate are in
[docs/experiments/RUNNING.md](../docs/experiments/RUNNING.md#on-kaggle-the-full-protocol).

| File | Purpose |
|---|---|
| `build.py` | Offline build of `build/<run_id>/`: the bundle dataset (wheel, hash-pinned requirements from `uv.lock`, experiment code, `bundle.json` with SHA-256s) and one directory per kernel; scans the output for secrets and local paths |
| `kernel_runner.py` | Template for every `kernel.py`. It uses only the standard library and does the bootstrap (uv, Python 3.12, installs), data and weight downloads, the pipeline stages, the merge of kernel sources, and a status file |
| `push.py` | Renders the metadata templates for the authenticated user, creates or versions the private dataset, and pushes the forecast kernels, then the analysis kernel |
| `pull.py` | Kernel status; downloads outputs into `experiments/runs/<run_id>/`, merges them and rebuilds the manifest |
| `common.py` | Kernel layout, slugs, metadata templates, user-name resolution |

The Kaggle user name is never written to the repository. Metadata is built as templates containing
`${KAGGLE_USERNAME}`, and `push.py` fills them in from `KAGGLE_USERNAME` or `kaggle config view`. Datasets
are created without `--public`, and every kernel has `is_private: true`. Build outputs go to `build/`, which is
gitignored.
