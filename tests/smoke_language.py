"""Run the same synthetic account in both languages. No network or live sessions."""
from pathlib import Path
from unittest.mock import patch
# Reuse the isolated GUI fixture, including its error hook and geometry checks.
fixture = Path(__file__).with_name("smoke_windows.py")
exec(compile(fixture.read_text(encoding="utf8").split("a=w.Window()", 1)[0], str(fixture), "exec"))
gate.set()
w.set_language("zh")
a = w.Window()
a.setAttribute(Q.Qt.WA_DontShowOnScreen, "--native" not in sys.argv)
a.show()
wait(lambda: a.has_config and not a.busy and len(a.rows) == 2)
a.custom_edit.setText("420")
a.selected = "n"
a.caption_bar.language.click()
a = app.widget_window
wait(lambda: a.has_config and not a.busy and len(a.rows) == 2)
assert a.custom_edit.text() == "420" and a.selected == "n"
assert w.language() == "en" and w.startup_language("zh_CN") == "en"
assert a.caption_bar.language.text() == "中文" and "Default" in a.tiers["default"].text()
notices = []
a.updater.ask = lambda message, *args: notices.append(message)
with patch.object(w.updates, "check", return_value=None):
    a.caption_bar.updates.click()
    wait(lambda: len(notices) == 1)
assert "latest" in notices[-1] and not a.updater.busy
with patch.object(w.updates, "check", side_effect=ValueError):
    a.caption_bar.updates.click()
    wait(lambda: len(notices) == 2)
assert "verify" in notices[-1] and a.caption_bar.language.isEnabled()

def capture(name):
    QTest.qWait(340)
    fits()
    if "--screenshots" in sys.argv and name in ("english", "chinese"):
        assert a.grab().save(str(scripts.parent / "docs" / (name + ".png")))

a.selected = "m"
a.choose()
wait(lambda: a.slug == c.ASTRA)
a.help_button.click()
wait(lambda: a.guide.opened and not a.panel.loading and not a.panel.running and
     "Loading" not in a.billing.text())
capture("plans")
a.help_button.click()
QTest.qWait(250)
a.compare.click()
p = a.panel
wait(lambda: not p.loading and not p.running and p.range_table.rowCount() == 6)
capture("english")
for widget in a.findChildren(W.QLabel) + a.findChildren(W.QAbstractButton):
    if widget.isVisible() and widget is not a.caption_bar.language:
        assert not any("\u4e00" <= char <= "\u9fff" for char in widget.text()), widget.text()
for table in a.findChildren(w.Table):
    if not table.isVisible():
        continue
    for row in range(table.rowCount()):
        for col in range(table.columnCount()):
            item = table.item(row, col)
            if item:
                assert not any("\u4e00" <= char <= "\u9fff" for char in item.text()), item.text()
p.range_button.click()
capture("range")
a.caption_bar.language.click()
a = app.widget_window
wait(lambda: a.expanded and a.has_config and not a.panel.loading and not a.panel.running and
     a.panel.range_table.rowCount() == 6)
assert w.startup_language("en_US") == "zh" and a.caption_bar.language.text() == "English"
capture("chinese")
# The current headline values must expose the same range as the expanded
# panel without requiring a second window or a change of the selection.
p = a.panel
assert "每组 100 次请求" in p.range_note.text(), p.range_note.text()
assert p.range_note.text() != p.uses[-1].toolTip()
for i, value in enumerate(p.uses):
    low, high = (p.range_table.item(i, col).text() for col in (2, 4))
    assert low != "—" and high != "—"
    assert low+"–"+high in value.toolTip(), (low, high, value.toolTip())
    assert value.accessibleDescription() == value.toolTip()
# A catalog refresh may retire the effort of a non-selected model.
p.choose(0)
p.set_effort(list(p.levels).index("medium"))
wait(lambda: not p.running)
assert p.reports[c.ASTRA]["request_samples"] == 55
p.choose(1)
p.set_models({**models, c.ASTRA: dict(models[c.ASTRA], supported_reasoning_levels=[{"effort":"xhigh"}])}, c.ASTRA)
wait(lambda: not p.running)
p.choose(0)
assert p.effort.currentIndex() == 0 and not p.efforts.get(c.ASTRA)
assert p.reports[c.ASTRA]["request_samples"] == 110
assert p.models_table.item(0, 3).text()+" 次" == p.uses[0].text()
p.set_models(models, c.ASTRA)
wait(lambda: not p.running)

# A one-second jitter is not a new week. Keep the original anchor so
# repeated small changes cannot walk the setting into another period.
original = dict(p.state)
label, left, reset = original["windows"][0]
# Inspect synchronously before the worker can deliver its next result.
for change in (dict(windows=[(label, 99, reset+20)], history=None),
               dict(windows=[(label, left-2, reset)]),
               dict(history=None, calibration_gap=True)):
    assert p.results and "历史校准" in p.legend.text()
    p.accept(dict(original, scanning=True, pending=True, **change))
    assert not p.results and not p.reports and "历史校准" not in p.legend.text()
    assert all(value.text() == "—" and "–" not in value.toolTip() for value in p.uses)
    assert p.models_table.item(0, 3).text() == "—"
    p.accept(dict(original))
    wait(lambda: not p.running)
# Identical provisional observations must not cause a blank frame.
p.accept(dict(original, scanning=True, pending=True))
assert p.results and "历史校准" in p.legend.text()
wait(lambda: not p.running)
p.bases[0].setText("0.7")
wait(lambda: not p.running)
for delta in (1, -1, 1, 2):
    p.accept(dict(original, windows=[(label, left, reset+delta)]))
    wait(lambda: not p.running)
    assert p.bases[0].text() == ("0.7" if abs(delta) == 1 else ""), (delta, p.readings)
p.accept(dict(original, windows=[(label, 0, reset)]))
wait(lambda: not p.running)
assert all("–" not in value.toolTip() for value in p.uses)
p.accept(dict(original, history=None, windows=[(label, 99, reset)]))
wait(lambda: not p.running)
assert "40 次请求" in p.range_note.text()
assert "3%" in p.details.text()
assert "自动" in p.agent.text()
assert not written and not errors
a.close()
QTest.qWait(100)
print("Chinese / English, update UI, layout and no configuration writes OK")
