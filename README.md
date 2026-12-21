# Traffic Phase

[Русский](README.ru.md)

Estimate traffic signals from vehicle trajectories. The player opens JSON or ZIP recordings of a single junction. The streaming API estimates the probability of green for each movement using Bayes or HSMM. Visible lamps are used only for evaluation.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8017
```

On Windows, run `INSTALL.cmd` and `START_WEB.cmd`. Open the [player](http://127.0.0.1:8017/visualization) or [API docs](http://127.0.0.1:8017/docs).

[Guide](GUIDE.md) · [Measurements and limitations](results/README.md)
