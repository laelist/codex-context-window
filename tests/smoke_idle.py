"""Closed quota panels retain hard expiry deadlines, never a refresh loop."""
from pathlib import Path

fixture = Path(__file__).with_name("smoke_windows.py")
exec(compile(fixture.read_text(encoding="utf8").split("a=w.Window()", 1)[0], str(fixture), "exec"))
gate.set()
a = w.Window()
a.setAttribute(Q.Qt.WA_DontShowOnScreen, True)
a.show()
wait(lambda: a.has_config and not a.busy and len(a.rows) == 2)
a.motion.setCurrentIndex(2)
p = a.panel

for trigger in (a.compare, a.help_button):
    count = len(calls)
    trigger.click()
    wait(lambda: len(calls) > count and not p.loading and not p.running)
    assert p.wants_quota() and p.expire.isActive()
    assert 0 < p.expire.interval() <= 300_000
    trigger.click()
    assert not p.wants_quota()
    count = len(calls)
    # A pending response may still arrive after closing. A past refresh or
    # retry time must not be scheduled every second while both panels are shut.
    state = dict(p.state)
    clock[0] += 301
    for extra in ({}, {"failed": True, "retry_at": clock[0] - 1}):
        p.accept(dict(state, **extra))
        wait(lambda: not p.running)
        idle_version = p.version
        assert p.expire.isActive() and p.expire.interval() > 300_000, p.expire.interval()
        QTest.qWait(1150)
        assert p.version == idle_version and len(calls) == count
    # A genuine reset still clears stale results before showing them again.
    label, left, _ = state["windows"][0]
    p.accept(dict(state, windows=[(label, left, clock[0] + 1)]))
    assert p.expire.isActive() and p.expire.interval() == 1000
    clock[0] += 2
    wait(lambda: not p.state["windows"] and not p.running)
    assert len(calls) == count and p.results[c.ASTRA][1] == "—"
    assert not p.expire.isActive() or p.expire.interval() > 1000
    trigger.click()
    wait(lambda: len(calls) > count and not p.loading and not p.running)
    assert p.state["windows"] and p.expire.interval() <= 300_000
    trigger.click()

assert not errors and not written
a.close()
print("Idle refresh, late replies, reset and reopen OK on both sides")
