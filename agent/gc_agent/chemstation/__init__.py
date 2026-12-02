"""The ChemStation bridge (spec §4, §5): reads ChemStation's status over DDE
and starts one vial at a time when the hub says go. Stdlib only; every
Windows-only import is lazy, so this package imports on macOS and Linux."""
