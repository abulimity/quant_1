from pathlib import Path

import pandas as pd
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure


def write_equity_charts(equity: pd.DataFrame, directory: Path) -> tuple[Path, Path]:
    directory = Path(directory)
    nav = equity["equity"]
    drawdown = nav / nav.cummax() - 1
    outputs = (directory / "equity.png", directory / "drawdown.png")
    for values, title, path in ((nav, "Equity", outputs[0]), (drawdown, "Drawdown", outputs[1])):
        figure = Figure(figsize=(8, 4), layout="tight")
        FigureCanvasAgg(figure)
        axis = figure.subplots()
        axis.plot(values.index, values.to_numpy())
        axis.set_title(title)
        axis.grid(True, alpha=0.25)
        figure.savefig(path, dpi=120)
    return outputs
