# Contributing

Use a focused branch, add a regression test for behavior changes, and keep
MySQL credentials out of commits.

```powershell
python -m pip install -e ".[dev]"
$env:PYTHONPATH = "src"
python -m pytest -q
```

Do not enable writes outside `inbox/` as part of the A stage. Bidirectional
sync belongs to a later, explicitly reviewed change.
