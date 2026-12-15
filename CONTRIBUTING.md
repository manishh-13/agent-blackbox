# Contributing

Thanks for helping. A few rules keep this project easy to trust:

1. **Never break the agent.** Hook code must catch its errors and exit 0.
2. **Never lose user work.** Anything that writes files needs a test that proves it refuses when the file changed in the meantime.
3. **No dependencies** in the core package.
4. **Tests for every change:** `pip install -e ".[dev]" && pytest`.

Found a way past the guard? Please open an issue. Bypasses are the most useful reports.
