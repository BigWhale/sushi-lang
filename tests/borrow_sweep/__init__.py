"""The parts of `tests/borrow_sweep.py`, the sweep of generated borrow programs (#1707).

- `axes.py`: the axes, the values of each axis, and the pieces of Sushi of each value
- `cells.py`: a cell, the skip rules, and the enumeration of the product
- `programs.py`: the program of a cell and its twin
- `verdict.py`: the verdict on the outcomes of a cell, and the list of the known cells
- `run.py`: the compiler, the guard mode, and the summary

`docs/agents/testing.md` states when to start the sweep and what to do with a finding.
"""
