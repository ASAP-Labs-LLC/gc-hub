"""Shared builders for the ChemStation tests (not a test module)."""
from __future__ import annotations


def status(acq="STANDBY", mon=0, seq=0, cp="READY", method="DIESEL.M", data_file="",
           inst="GC2", meth_path=None, data_path=None, sample=None):
    """A status dict as poller.read_status returns it."""
    return {"cp_status": cp, "acq_status": acq, "method_on": mon, "sequence_on": seq,
            "meth_path": meth_path, "method": method, "data_path": data_path,
            "data_file": data_file, "sample": sample, "inst_name": inst}
