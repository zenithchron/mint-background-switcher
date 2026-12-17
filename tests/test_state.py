import random
import threading
import time

from mint_background_switcher import state as state_module
from mint_background_switcher.state import (
    RuntimeState,
    draw_many,
    draw_one,
    load_state,
    load_state_unlocked,
    save_state,
    state_transaction,
)


def test_draw_one_no_repeat_until_exhausted():
    state = RuntimeState()
    pool = ["/tmp/a.jpg", "/tmp/b.jpg", "/tmp/c.jpg"]
    rng = random.Random(1)
    first_cycle = [draw_one(state, "bucket", pool, rng=rng) for _ in range(3)]
    assert sorted(first_cycle) == sorted(pool)
    assert state.remaining["bucket"] == []
    fourth = draw_one(state, "bucket", pool, rng=rng)
    assert fourth in pool


def test_draw_many_uses_unique_images_when_possible():
    state = RuntimeState()
    pool = ["/tmp/a.jpg", "/tmp/b.jpg", "/tmp/c.jpg", "/tmp/d.jpg"]
    chosen = draw_many(state, "bucket", pool, 3, rng=random.Random(2))
    assert len(chosen) == 3
    assert len(set(chosen)) == 3
    assert len(state.remaining["bucket"]) == 1


def test_draw_many_uses_set_membership_for_large_existing_remaining(monkeypatch):
    class NoLinearMembership(list):
        def __contains__(self, _item):
            raise AssertionError("normalized pool used linear list membership")

    pool = [f"/tmp/{index}.jpg" for index in range(100)]
    monkeypatch.setattr(state_module, "_normalized_pool", lambda _pool: NoLinearMembership(pool))
    state = RuntimeState(remaining={"bucket": list(pool)})

    chosen = draw_many(state, "bucket", pool, 4, rng=random.Random(2))

    assert len(chosen) == 4
    assert len(set(chosen)) == 4


def test_sequential_draw_folds_pool_in_folder_order_and_wraps_without_repeats():
    state = RuntimeState()
    pool = ["/tmp/c.jpg", "/tmp/a.jpg", "/tmp/b.jpg"]
    first_cycle = [draw_one(state, "bucket", pool, rng=random.Random(3), sequential=True) for _ in range(3)]
    assert first_cycle == ["/tmp/a.jpg", "/tmp/b.jpg", "/tmp/c.jpg"]
    assert state.remaining["bucket"] == []
    assert draw_one(state, "bucket", pool, rng=random.Random(3), sequential=True) == "/tmp/a.jpg"


def test_sequential_draw_restarts_leftover_random_pool_in_folder_order():
    pool = [f"/tmp/{name}.jpg" for name in ("c", "a", "b")]
    state = RuntimeState(remaining={"bucket": ["/tmp/c.jpg", "/tmp/b.jpg"]})

    chosen = draw_many(state, "bucket", pool, 2, rng=random.Random(4), sequential=True)

    assert chosen == ["/tmp/b.jpg", "/tmp/c.jpg"]


def test_sequential_draw_many_preserves_folder_order_within_batch():
    state = RuntimeState()
    pool = [f"/tmp/{name}.jpg" for name in ("d", "a", "c", "b")]

    chosen = draw_many(state, "bucket", pool, 4, rng=random.Random(5), sequential=True)

    assert chosen == ["/tmp/a.jpg", "/tmp/b.jpg", "/tmp/c.jpg", "/tmp/d.jpg"]


def test_black_reason_roundtrips_and_defaults_to_empty():
    state = RuntimeState(black_screen=True, black_reason="night")
    assert state.to_dict()["black_reason"] == "night"
    assert RuntimeState.from_dict(state.to_dict()).black_reason == "night"

    assert RuntimeState().black_reason == ""
    assert RuntimeState.from_dict({"black_screen": True}).black_reason == ""
    assert RuntimeState.from_dict({"black_reason": None}).black_reason == ""


def test_last_topology_roundtrips_and_defaults_to_none():
    state = RuntimeState(last_wallpaper="/tmp/active-0.png", last_topology="A:100x80+0+0|B:120x80+100+0")
    assert state.to_dict()["last_topology"] == "A:100x80+0+0|B:120x80+100+0"
    assert RuntimeState.from_dict(state.to_dict()).last_topology == state.last_topology

    assert RuntimeState().last_topology is None
    assert RuntimeState.from_dict({}).last_topology is None
    # Malformed values degrade to None instead of crashing the load.
    assert RuntimeState.from_dict({"last_topology": None}).last_topology is None
    assert RuntimeState.from_dict({"last_topology": {}}).last_topology is None
    assert RuntimeState.from_dict({"last_topology": ""}).last_topology is None


def test_first_run_seen_roundtrips_and_defaults_to_false():
    state = RuntimeState(first_run_seen=True)
    assert state.to_dict()["first_run_seen"] is True
    assert RuntimeState.from_dict(state.to_dict()).first_run_seen is True

    assert RuntimeState().first_run_seen is False
    # Legacy state files without the key stay "not seen" (first run).
    assert RuntimeState.from_dict({}).first_run_seen is False
    assert RuntimeState.from_dict({"first_run_seen": None}).first_run_seen is False
    assert RuntimeState.from_dict({"first_run_seen": 1}).first_run_seen is True


def test_is_first_run_requires_missing_config_and_unseen_flag(monkeypatch, tmp_path):
    from mint_background_switcher.config import load_config, save_config
    from mint_background_switcher.state import is_first_run, mark_first_run_seen, load_state

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))

    # No config file and no state file: this is a first run.
    assert is_first_run() is True

    # Recording that the user has seen the app hides the hint from now on,
    # even though the config still does not exist.
    mark_first_run_seen()
    assert load_state().first_run_seen is True
    assert is_first_run() is False

    # A saved config also ends the first run, even without the flag: clear
    # the state so only the config decides.
    state_path = tmp_path / "config" / "state.json"
    if state_path.exists():
        state_path.unlink()
    save_config(load_config())
    assert is_first_run() is False

    # Both the config and the flag gone: first run again.
    (tmp_path / "config" / "config.json").unlink()
    assert is_first_run() is True


def test_mark_first_run_seen_never_raises_on_missing_or_corrupt_state(monkeypatch, tmp_path):
    from mint_background_switcher.state import mark_first_run_seen, load_state

    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    # No state file yet: the helper creates it through the transaction.
    mark_first_run_seen()
    assert load_state().first_run_seen is True

    # A corrupt state file degrades to defaults and the flag is still written.
    state_path = tmp_path / "config" / "state.json"
    state_path.write_text("{not json", encoding="utf-8")
    mark_first_run_seen()
    assert load_state().first_run_seen is True


def test_pre_mbs_background_round_trip():
    snapshot = {
        "desktop": "cinnamon",
        "kind": "image",
        "picture_uri": "file:///home/user/bg.jpg",
        "picture_options": "spanned",
    }
    state = RuntimeState(pre_mbs_background=snapshot)
    data = state.to_dict()
    assert data["pre_mbs_background"] == snapshot
    assert RuntimeState.from_dict(data).pre_mbs_background == snapshot


def test_pre_mbs_background_defaults_to_none_and_survives_legacy_files():
    assert RuntimeState().pre_mbs_background is None
    assert RuntimeState.from_dict({}).pre_mbs_background is None


def test_pre_mbs_background_malformed_values_are_dropped():
    for raw in (
        None,
        "cinnamon",
        [],
        42,
        {"desktop": "cinnamon"},
        {"kind": "image"},
        {"desktop": "", "kind": "image"},
        {"desktop": 7, "kind": "image"},
        {"desktop": "cinnamon", "kind": "blob"},
    ):
        assert RuntimeState.from_dict({"pre_mbs_background": raw}).pre_mbs_background is None


def test_pre_mbs_background_persists_across_save_and_load(monkeypatch, tmp_path):
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    snapshot = {
        "desktop": "gnome",
        "kind": "color",
        "primary_color": "#ff0000ff",
        "secondary_color": "#00ff00ff",
        "color_shading_type": "diagonal",
    }
    save_state(RuntimeState(pre_mbs_background=snapshot))

    assert load_state().pre_mbs_background == snapshot
    assert load_state_unlocked().pre_mbs_background == snapshot


def test_load_state_unlocked_reads_while_transaction_holds_lock(monkeypatch, tmp_path):
    """Regression guard: pre-checks must never block behind a slow transaction."""
    monkeypatch.setenv("MBS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("MBS_CACHE_DIR", str(tmp_path / "cache"))
    snapshot = {"desktop": "cinnamon", "kind": "color", "primary_color": "#01020304"}
    save_state(RuntimeState(pre_mbs_background=snapshot))

    started = threading.Event()
    release = threading.Event()

    def holder():
        with state_transaction():
            started.set()
            release.wait(timeout=10)

    thread = threading.Thread(target=holder)
    thread.start()
    assert started.wait(timeout=5)
    try:
        t0 = time.monotonic()
        read_state = load_state_unlocked()
        elapsed = time.monotonic() - t0
    finally:
        release.set()
        thread.join(timeout=5)

    assert not thread.is_alive()
    assert read_state.pre_mbs_background == snapshot
    assert elapsed < 2.0, "unlocked read blocked behind the state transaction lock"
