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
assert not written and not errors
a.close()
QTest.qWait(100)
print("Chinese / English, update UI, layout and no configuration writes OK")
