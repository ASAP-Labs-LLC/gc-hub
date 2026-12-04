"""Lane H calls lanes S and P only through the master plan's contracts (§2-§4).
If a lane shipped another name, this fails first and says which; fix the
call sites in lane H to the shipped name only after checking the master."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CONTRACT = {
    "cs_store": [
        "SEQ_STATES", "ACTIVE", "RUN_STATES", "REQUEST_OPS", "REQUEST_STATES", "OUTBOX_STATES",
        "cs_instrument.get", "cs_instrument.set_settings", "cs_instrument.set_control",
        "cs_instrument.set_trial", "cs_instrument.start_qc_only", "cs_instrument.end_qc_only",
        "agent_cs.record", "agent_cs.get",
        "sequences.create", "sequences.get", "sequences.draft_for", "sequences.active_for",
        "sequences.list_for", "sequences.update", "sequences.delete_draft",
        "runs.list_for", "runs.get", "runs.replace_all", "runs.insert", "runs.move", "runs.update",
        "runs.used_vials", "runs.by_data_file", "runs.link_candidates",
        "verdicts.add", "verdicts.update", "verdicts.first_for_sample", "verdicts.first_for_run",
        "verdicts.for_sample", "verdicts.latest_first", "verdicts.last_pass",
        "verdicts.no_verdict_in_active",
        "requests.add", "requests.get", "requests.take_next", "requests.update", "requests.expire",
        "requests.cancel_undelivered", "requests.list_for", "requests.last_by_op",
        "timeline.add_many", "timeline.list_for", "timeline.stats", "timeline.prune",
        "inventory.replace", "inventory.names", "checklist.set", "checklist.get",
        "outbox.add", "outbox.due", "outbox.sent", "outbox.retry", "outbox.failed"],
    "cs_rules": ["valid_method", "valid_sample_name", "valid_data_file", "valid_vial",
                 "valid_dde_service", "valid_instrument_number"],
    "cs_settings": ["DEFAULTS", "RESULT_COLUMNS", "CsSettingsError", "clean", "from_row",
                    "default_qc_column", "qc_columns_for"],
    "sequence_rules": ["RUN_KINDS", "REUSABLE", "MAX_RUNS", "assign_vials", "vial_for_insert",
                       "data_file_name", "split_paste", "parse_csv", "check_runs"],
    "gate": ["RunFact", "GateFacts", "Decision", "settled", "all_settled", "next_waiting", "decide",
             "MAX_LEASE", "lease"],
    "qc_gate": ["Spec", "QcSpecs", "Verdict", "parse_qc_specs", "judge", "pairing_check",
                "samples_before_bounds"],
    "eta": ["DEFAULT_CYCLE_MIN", "FALLBACK_CAP_MIN", "cycle_minutes", "estimate"],
    "alerts_text": ["EVENTS", "ALLOWED_FACTS", "compose"],
    "run_setup_rules": ["ITEMS", "CONTROL_ITEMS", "items", "control_gate", "trial_allowed"],
}
V5_EVENT_KINDS = ("cs_settings_saved", "cs_control_changed", "cs_request", "cs_setup_ticked",
                  "cs_trial", "sequence_started", "sequence_paused", "sequence_resumed",
                  "sequence_cancelled", "sequence_finished", "sequence_edited", "run_resolved",
                  "qc_verdict", "qc_failed", "qc_only_started", "qc_only_ended")


@pytest.mark.parametrize("module", sorted(CONTRACT))
def test_contract_names_exist(module):
    mod = importlib.import_module(module)
    missing = []
    for dotted in CONTRACT[module]:
        obj = mod
        for part in dotted.split("."):
            obj = getattr(obj, part, None)
            if obj is None:
                missing.append(dotted)
                break
    assert not missing, f"{module} lacks {missing} (master plan §3/§4)"


def test_event_kinds_and_schema_version():
    import store
    assert store.SCHEMA_VERSION >= 5           # 6 since v9.3 (Web Push devices)
    assert set(V5_EVENT_KINDS) <= set(store.EVENT_KINDS)


def test_alert_events_lane_h_sends_are_known():
    import alerts_text
    for event in ("qc-failed", "sequence-paused", "qc-late", "qc-no-limits", "agent-offline",
                  "pc-used", "agent-restarted", "sequence-started", "sequence-finished",
                  "qc-only-ended", "test"):
        assert event in alerts_text.EVENTS, event


def test_the_ran_offline_event_exists():
    """Contract note 24: lane P adds it; if this fails, ask for it (lane H's
    calls are logged and dropped until then, nothing else breaks)."""
    import alerts_text
    assert alerts_text.EVENTS.get("offline-runs") == "default"


def test_the_cs_inst_name_setting_exists():
    """Contract note 10: lane P's cs_settings carries ChemStation's own name."""
    import cs_settings
    assert "cs_inst_name" in cs_settings.DEFAULTS


def test_lease_columns_exist():
    import store
    assert {"lease_expires_at"} <= set(store.REQUIRED_COLUMNS["sequences"])
    assert {"leased_at", "offline"} <= set(store.REQUIRED_COLUMNS["sequence_runs"])
