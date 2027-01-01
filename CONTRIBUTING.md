# Contributing

Bug reports and small, focused pull requests are welcome. For a larger change, open an issue first.

## License of contributions
Section 5 of the Apache License 2.0 applies: unless you explicitly state otherwise, any contribution you intentionally submit for
inclusion in this project is under the terms of that license, without additional terms or conditions. Only submit work you have the right to submit, and name the source and license of anything
copied from elsewhere.

## Run the tests
You need git, Python 3.11 or newer and Node 22.18 or newer (the scripts themselves run on Python 3.9). `bun` is optional on macOS and Linux. On Windows it is required, and enough without Node. From the repository root:
```sh
sh tests/fast/run.sh          # macOS, Linux
bun tests/fast/run.ts         # Windows (PowerShell)
```
Add part names to run only those, for example `sh tests/fast/run.sh slices systems`. On Windows some tests create symbolic links: turn on Developer
Mode or use a terminal with administrator rights. The parts `app-gate` and `app-check` are skipped there, because these two tools refuse to run on Windows.
The tests call no model and need no key. A few browser tests are skipped when Playwright and Chromium are not installed.

One file only: `python3 -m unittest tests/fast/test_slices.py`.

## Guidelines
- One topic per pull request, within 800 lines of code. A fix comes with a test that fails without it.
- Python scripts use only the standard library and run on Python 3.9, on macOS, Linux and Windows. Take file locks, replacing a file and printing from
  `scripts/b2m_common.py`, and give every text file its encoding. Something that cannot run on Windows says so and exits with 2; it never passes.
- Each rule and default number is defined in one place; update every file that points to it.
- Never include secrets, customer data, or names, paths and measurements from a private project.
- Update `skills/brief-to-merge/CHANGELOG.md` when behaviour changes.
