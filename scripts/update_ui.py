"""Explicit GitHub check, consent and status for the portable Windows app."""
from pathlib import Path
import sys

from PySide6 import QtCore as Q, QtGui as G, QtWidgets as W

import updates
from i18n import language


def localized(zh, en):
    return en if language() == "en" else zh


def get_and_install(release):
    path = updates.download(release, Path(sys.executable).parent)
    try:
        return updates.install(release, path)
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass


class UpdateControl:
    def __init__(self, window):
        self.window = window
        self.button = window.caption_bar.updates
        self.button.clicked.connect(self.check)
        self.idle = localized("检查更新", "Updates")
        self.button.setText(self.idle)
        self.button.setToolTip(localized("从 GitHub 检查更新", "Check GitHub for updates") +
                               f" · v{updates.VERSION}")
        self.busy = self.installing = False

    def ask(self, message, action=None):
        box = W.QMessageBox(self.window)
        box.setWindowTitle(f"Codex Context Window · v{updates.VERSION}")
        box.setTextFormat(Q.Qt.PlainText)
        box.setText(message)
        cancel = box.addButton(localized("取消", "Cancel") if action else localized("确定", "OK"),
                               W.QMessageBox.RejectRole)
        accept = box.addButton(action, W.QMessageBox.AcceptRole) if action else None
        box.setDefaultButton(cancel)
        box.exec()
        agreed = accept is not None and box.clickedButton() == accept
        box.deleteLater()
        return agreed

    def releases(self, message):
        if self.ask(message, localized("打开发布页", "Open releases")):
            G.QDesktopServices.openUrl(Q.QUrl(updates.RELEASES))

    def status(self, text=None):
        self.busy = text is not None
        self.button.setText(text or self.idle)
        self.button.setEnabled(not self.busy)
        self.window.caption_bar.language.setEnabled(not self.busy)

    def check(self):
        if self.busy or self.window.closing:
            return
        self.status(localized("检查中…", "Checking…"))
        self.window.jobs.run(updates.check, self.checked)

    def checked(self, release, error):
        self.status()
        if self.window.closing:
            return
        if error:
            self.releases(localized("无法获取或验证 GitHub 版本信息。可稍后重试。",
                                    "Could not fetch or verify GitHub release data. Try again later."))
        elif release is None:
            self.ask(localized("已是最新稳定版", "You have the latest stable version") +
                     f" · v{updates.VERSION}")
        elif not (getattr(sys, "frozen", False) and sys.platform == "win32"):
            self.releases(localized("请从发布页更新源码。", "Update the source from GitHub.") +
                          f"  v{updates.VERSION} → v{release.version}")
        else:
            msg = (f"GitHub · {updates.REPOSITORY}\nv{updates.VERSION} → v{release.version}"
                   f"  ({release.size/1048576:.1f} MiB)\n\n" +
                   localized("下载并核对 GitHub 提供的 SHA-256，备份当前程序后重启。未保存的试算将丢失。",
                             "Verify the download against GitHub’s SHA-256, back up the current app "
                             "and restart. Unsaved estimates will be lost."))
            if not self.ask(msg, localized("下载并重启", "Download and restart")):
                return
            if self.window.writing or self.window.pending is not None or self.window.closing:
                self.ask(localized("请等待配置保存完成后重试。", "Please retry after settings are saved."))
                return
            self.status(localized("更新中…", "Updating…"))
            self.installing = True
            self.window.client.setEnabled(False)
            self.window.caption_bar.close_button.setEnabled(False)
            self.window.jobs.run(lambda: get_and_install(release), self.done)

    def done(self, result, error):
        self.installing = False
        self.status()
        if error:
            self.window.client.setEnabled(True)
            self.window.caption_bar.close_button.setEnabled(True)
            backup = Path(sys.executable).with_suffix(f".v{updates.VERSION}.bak").name
            self.releases(localized("更新失败。请检查网络、文件夹写入权限和同名备份，或从发布页手动下载。",
                                    "Update failed. Check connectivity, write access and existing backups, "
                                    "or download manually from GitHub.") + "\n" + localized("备份名", "Backup name") + f" · {backup}")
        else:
            self.window.close()
