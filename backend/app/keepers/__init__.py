"""Off-chain keepers (spec: Off-Chain Automation Worker Tasks, BullMQ engine).

scheduler.py listens to contract events and adds delayed BullMQ jobs that fire at each deadline; processor.py runs
those jobs, re-checks the on-chain state, and signs the state-advancing transaction when it is still needed.
Run both with `python -m app.keepers` (or `--role scheduler|worker`).
"""