"""Windows desktop client. All painting, clipping and transitions are owned by Qt."""
import ctypes
import os
import sys
from pathlib import Path
from queue import Empty
from threading import Thread
from time import monotonic
from functools import partial
from PySide6 import QtCore as Q, QtGui as G, QtWidgets as W

SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))
from i18n import tr, language, set_language, settings_dir, startup_language
import costs as c
import updates
from update_ui import UpdateControl, localized
from window_status import tokens, landscape, status, recent, read_catalog, custom, codex_home
from switch_window import PRESETS, configure

Qt = Q.Qt
HOME, SIDE = 380, 982
HERO = "#124340"
MOTION = ("动效开启","跟随系统","动效关闭")


def motion_path():
    return settings_dir()/"motion.txt"


def application():
    if W.QApplication.instance():
        return W.QApplication.instance()
    G.QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app=W.QApplication(sys.argv[:1])
    app.setStyle("Fusion")
    app.setFont(G.QFont("Microsoft YaHei UI",9))
    icon=Path(getattr(sys,"_MEIPASS",SCRIPTS.parent))/"assets/context-window.ico"
    if icon.is_file():app.setWindowIcon(G.QIcon(str(icon)))
    return app


def colors():
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
            dark=not winreg.QueryValueEx(key,"AppsUseLightTheme")[0]
    except (ImportError,OSError):dark=False
    if dark:
        return dict(bg="#0F2021",card="#162F2F",field="#213C3B",ink="#E7F4F0",muted="#ACC6C0",line="#33514F",
                    accent="#89DEC3",tint="#224D45",warn="#FDC57F")
    return dict(bg="#F2F5F2",card="#FFFFFF",field="#F1F6F4",ink="#173234",muted="#57716F",line="#D8E5DF",
                accent="#096D5E",tint="#DBF2E9",warn="#AD541E")


def sheet(p):
    return """
    QWidget {color:%(ink)s; font-family:"Microsoft YaHei UI"; font-size:13px;}
    QWidget#base,QWidget#background {background:%(bg)s; border:none;}
    QWidget#card {background:%(card)s; border:1px solid %(line)s; border-radius:12px;}
    QWidget#tile {background:%(field)s; border-radius:8px;}
    QWidget#highlight {background:%(tint)s; border-radius:8px;}
    QWidget#hero {background:#124340;}
    QLabel {background:transparent; border:none;}
    QLabel#title {font-weight:bold; font-size:16px;}
    QLabel#metric {font-weight:bold; font-size:18px;}
    QLabel#green {color:%(accent)s; font-weight:bold;}
    QLabel#total {color:%(accent)s; font-weight:bold; font-size:18px;}
    QLabel#muted {color:%(muted)s; font-size:12px;}
    QLabel#warning {color:%(warn)s; font-size:12px;}
    QLabel#inverse {color:white; font-size:21px; font-weight:bold;}
    QLabel#caption {color:#D4EAE4; font-size:12px;}
    QPushButton,QToolButton,QComboBox,QLineEdit {background:%(card)s; border:1px solid %(line)s;
       border-radius:7px; min-height:24px; padding:3px 8px; selection-background-color:#126D60; selection-color:white;}
    QPushButton {font-weight:bold; color:%(accent)s;}
    QPushButton#quiet {background:%(field)s; border:1px solid transparent; font-size:12px; padding:2px 7px;}
    QPushButton#refresh {background:%(card)s; border:1px solid %(line)s; font-size:12px; padding:2px 10px;}
    QPushButton#refresh:hover {background:%(tint)s; border-color:#72B8A5;}
    QLabel#modelChip {color:%(accent)s; background:%(tint)s; font-weight:bold; font-size:12px; border-radius:5px;}
    QLabel#noteError {color:%(warn)s; font-size:12px; font-weight:bold;}
    QPushButton#chat {font-size:12px; border:none; padding:6px 9px;}
    QPushButton#entry {background:%(tint)s; text-align:left; min-height:60px; max-height:60px; padding:0px 12px; font-size:14px; border-color:%(line)s;}
    QPushButton#action {background:#236058; border:none; color:white; padding:4px 12px;}
    QPushButton#tier {font-size:15px; min-height:35px;}
    QPushButton#step {padding:1px 4px; font-size:15px; background:%(tint)s; border:none;}
    QPushButton:hover,QComboBox:hover,QPushButton#entry:hover,QPushButton#quiet:hover {background:%(tint)s; border:1px solid #72B8A5;}
    QPushButton:checked,QPushButton#tier:checked,QPushButton#quiet:checked,QPushButton#primary {background:#096F60;color:white;border:1px solid #096F60;}
    QPushButton:pressed,QPushButton#action:hover,QPushButton#primary:hover {background:#108571;color:white;}
    QPushButton:disabled,QPushButton#step:disabled,QPushButton#quiet:disabled,QPushButton#refresh:disabled {color:%(muted)s; background:%(field)s;}
    QPushButton#step:enabled:hover {color:white; background:#108571;}
    QPushButton:focus,QLineEdit:focus,QComboBox:focus {border:1px solid #4EA791;}
    QLineEdit,QComboBox {background:%(field)s; font-size:13px;}
    QLineEdit:focus,QComboBox:focus {background:%(card)s; border-color:%(accent)s;}
    QLineEdit:hover {border-color:#72B8A5;}
    QComboBox::drop-down {border:none; width:22px;}
    QComboBox QAbstractItemView,QListWidget {color:%(ink)s; background:%(card)s; outline:0; border:1px solid %(line)s;
       selection-background-color:%(tint)s; selection-color:%(accent)s;}
    QComboBox QAbstractItemView::item,QListWidget::item {padding:6px;}
    QListWidget::item:hover {background:%(field)s;}
    QTableWidget {background:%(card)s; outline:none; border:0; gridline-color:transparent; font-size:12px;
       selection-background-color:%(tint)s;selection-color:%(ink)s;}
    QTableWidget::item {border:none; padding:0 1px;}
    QTableWidget::item:selected {background:%(tint)s; color:%(ink)s;}
    QHeaderView::section {background:%(field)s; color:%(muted)s; border:none; font-size:12px; padding:0px;}
    QScrollBar:vertical {background:transparent;width:9px;margin:1px;}
    QScrollBar:horizontal {background:transparent;height:9px;margin:1px;}
    QScrollBar::handle {background:#98B7AE;border-radius:3px;min-height:28px;min-width:28px;}
    QScrollBar::add-line,QScrollBar::sub-line {height:0;width:0;}
    QToolTip {background:#124340; color:white; padding:5px; border:0;}
    """ % p


def box(style="",horizontal=False,gap=8,pad=0):
    widget=W.QWidget()
    if style:widget.setObjectName(style)
    layout=(W.QHBoxLayout if horizontal else W.QVBoxLayout)(widget)
    layout.setSpacing(gap)
    layout.setContentsMargins(*((pad,)*4 if type(pad)==int else pad))
    return widget


def add(parent,widget,stretch=0):
    parent.layout().addWidget(widget,stretch)
    return widget


def line(parent,*items,gap=7):
    row=add(parent,box(horizontal=True,gap=gap))
    for item in items:
        if item is None:row.layout().addStretch()
        elif isinstance(item,tuple):add(row,*item)
        else:add(row,item)
    return row


def label(text="",style="",wrap=False):
    obj=W.QLabel()
    obj.setTextFormat(Qt.PlainText)
    obj.setObjectName(style)
    obj.setWordWrap(wrap)
    obj.setText(text)
    # A wrapped label's hint is measured at a guessed width. Let the layout
    # use its real heightForWidth so a one-line timestamp doesn't count twice.
    policy=obj.sizePolicy()
    policy.setHorizontalPolicy(W.QSizePolicy.Ignored if wrap else W.QSizePolicy.Preferred)
    policy.setVerticalPolicy(W.QSizePolicy.Preferred if wrap else W.QSizePolicy.Minimum)
    policy.setHeightForWidth(wrap)
    obj.setSizePolicy(policy)
    return obj


def button(text,fn,style="quiet"):
    b=W.QPushButton(text)
    b.setObjectName(style)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(lambda _=False:fn())
    return b


def blend(first,last,t):
    a,b=G.QColor(first),G.QColor(last)
    return G.QColor(*(round(x+(y-x)*t) for x,y in zip(a.getRgb(),b.getRgb())))


class HoverButton(W.QPushButton):
    """Keep the focus and keyboard behavior of QPushButton. Paint within fixed bounds."""
    def __init__(self,owner):
        super().__init__()
        self.owner=owner
        self.setCursor(Qt.PointingHandCursor)
        self.hover=0.
        self.fade=anim(self,self.draw_hover,lambda:None)
        self.fade.setEasingCurve(Q.QEasingCurve.OutCubic)
    def draw_hover(self,t):
        self.hover=t
        self.update()
    def glide(self,t):
        play(self.fade,self.hover,t,110 if self.owner.motion_on() else 0,self.draw_hover,lambda:None)
    def enterEvent(self,e):
        super().enterEvent(e)
        self.glide(1.)
    def leaveEvent(self,e):
        super().leaveEvent(e)
        self.glide(0.)
    def surface(self,p,bg,level=0.):
        colors=self.owner.p
        p.setRenderHint(G.QPainter.Antialiasing)
        t=1. if self.isDown() else max(self.hover,level)
        p.setBrush(blend(bg,colors["tint"],t))
        strength=1. if self.hasFocus() else t*.48
        p.setPen(G.QPen(blend(p.brush().color(),colors["accent"],strength),1))
        p.drawRoundedRect(Q.QRectF(self.rect()).adjusted(.5,.5,-.5,-.5),7,7)
    def chevron(self,p,angle):
        p.save()
        p.translate(self.width()-15,self.height()*.5+(1 if self.isDown() else 0))
        p.rotate(angle)
        p.setBrush(Qt.NoBrush)
        p.setPen(G.QPen(G.QColor(self.owner.p["accent"]),1.7,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        p.drawPolyline(G.QPolygonF([Q.QPointF(-4,-2),Q.QPointF(0,2),Q.QPointF(4,-2)]))
        p.restore()


class Disclosure(HoverButton):
    def __init__(self,owner):
        super().__init__(owner)
        self.phase=0.
        self.setObjectName("quiet")
        self.setFixedHeight(30)
    def set_label(self,title):
        self.setText(title)
        self.ensurePolished()
        self.setFixedWidth(self.fontMetrics().horizontalAdvance(title)+37)
        self.setAccessibleName(title)
    def paintEvent(self,event):
        p=G.QPainter(self)
        self.surface(p,self.owner.p["tint"],self.phase)
        p.setPen(G.QColor(self.owner.p["accent"]))
        p.drawText(self.rect().adjusted(8,0,-26,0),Qt.AlignCenter,self.text())
        self.chevron(p,180*self.phase)


class PlanButton(HoverButton):
    """Keep the left-pointing control fixed while the plan slides in."""
    def __init__(self,owner):
        super().__init__(owner)
        self.phase=0.
        self.setObjectName("quiet")
        self.setFixedSize(96,32)
    def set_label(self,title):
        self.setText(title)
        self.setAccessibleName(title)
    def paintEvent(self,event):
        p=G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        colors=self.owner.p
        rect=Q.QRectF(self.rect()).adjusted(.5,.5,-.5,-.5)
        frame=G.QPainterPath()
        frame.addRoundedRect(rect,8,8)
        base=blend(colors["tint"],colors["accent"],.14 if self.isDown() else .07*self.hover)
        active=blend("#096D5E","#064E44" if self.isDown() else "#10816F",self.hover)
        def glyphs(ink):
            p.save()
            if self.isDown():p.translate(0,1)
            p.setPen(ink)
            p.drawText(self.rect().adjusted(27,0,-8,0),Qt.AlignCenter,self.text())
            p.translate(17+(2*self.phase-1)*2.5*self.hover,self.height()*.5)
            p.rotate(180*self.phase)
            p.setPen(G.QPen(ink,1.65,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            p.drawLine(-5,0,5,0)
            p.drawLine(-5,0,0,-5)
            p.drawLine(-5,0,0,5)
            p.restore()
        p.fillPath(frame,base)
        glyphs(G.QColor(colors["accent"]))
        if self.phase>0:
            p.save()
            p.setClipRect(Q.QRectF(0,0,self.width()*self.phase,self.height()))
            p.fillPath(frame,active)
            glyphs(G.QColor("white"))
            p.restore()
        edge=blend(base,colors["accent"],.28+.46*self.hover)
        if self.hasFocus():edge=G.QColor(colors["accent"])
        p.strokePath(frame,G.QPen(blend(edge,active,self.phase),1))
        if self.hasFocus() and self.phase>.95:
            p.setPen(G.QPen(G.QColor("#91D9C5"),1))
            p.drawRoundedRect(rect.adjusted(2,2,-2,-2),6,6)


class ChatButton(HoverButton):
    def __init__(self,owner):
        super().__init__(owner)
        self.setText(tr("正在读取本机对话…"))
        self.setObjectName("chat")
        self.setFixedHeight(36)
        self.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
        self.clicked.connect(owner.pick_chat)
    def paintEvent(self,event):
        p=G.QPainter(self)
        self.surface(p,self.owner.p["field"])
        p.setBrush(Qt.NoBrush)
        p.setPen(G.QPen(G.QColor(self.owner.p["accent"]),1.4,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        p.save()
        p.translate(0.,self.height()*.5-18.)
        path=G.QPainterPath()
        path.moveTo(12,12)
        path.lineTo(22,12)
        path.quadTo(24,12,24,14)
        path.lineTo(24,20)
        path.quadTo(24,22,22,22)
        path.lineTo(16,22)
        path.lineTo(12,25)
        path.lineTo(12,22)
        path.quadTo(10,22,10,20)
        path.lineTo(10,14)
        path.quadTo(10,12,12,12)
        p.drawPath(path)
        p.drawLine(14,17,20,17)
        p.restore()
        f=p.font()
        f.setBold(False)
        p.setFont(f)
        p.setPen(G.QColor(self.owner.p["ink"]))
        rect=self.rect().adjusted(32,0,-28,0)
        p.drawText(rect,Qt.AlignVCenter|Qt.AlignLeft,p.fontMetrics().elidedText(self.text(),Qt.ElideRight,rect.width()))
        self.chevron(p,0)


class ModelTitle(W.QLabel):
    """A future model's long display name must not widen the home page."""
    def __init__(self):
        super().__init__(tr("正在读取模型…"))
        self.setObjectName("title")
        self.setTextFormat(Qt.PlainText)
        self.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Minimum)
    def paintEvent(self,event):
        p=G.QPainter(self)
        p.setPen(self.palette().color(G.QPalette.WindowText))
        name=p.fontMetrics().elidedText(self.text(),Qt.ElideRight,self.width())
        p.drawText(self.rect(),Qt.AlignLeft|Qt.AlignVCenter,name)


class UsageBar(W.QProgressBar):
    """Only indicates context occupancy. No billing or model assumptions."""
    def __init__(self,owner):
        super().__init__()
        self.owner=owner
        self.setAccessibleName(tr("对话上下文占用率"))
        self.tone="normal"
    def describe(self,ratio,percent):
        self.tone="critical" if ratio>=.95 else "high" if ratio>=.85 else "normal"
        colors=self.owner.p
        dark=G.QColor(colors["card"]).lightness()<128
        title,color={"normal":("",colors["accent"]),"high":(tr("偏高  "),colors["warn"]),
                     "critical":(tr("接近上限  "),"#FFAD9F" if dark else "#B84336")}[self.tone]
        self.owner.percentage.setStyleSheet("QLabel#green {color:"+color+";}")
        self.owner.percentage.setText(title+percent)
        self.update()
    def paintEvent(self,event):
        p=G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        r=self.height()*.5
        track=Q.QRectF(self.rect())
        p.setBrush(G.QColor(self.owner.p["line"]))
        p.drawRoundedRect(track,r,r)
        if self.value()<=0:return
        width=self.width()*self.value()/self.maximum()
        start,end={"normal":("#096F60","#26A383"),"high":("#BA641E","#E79C38"),
                   "critical":("#B34235","#ED7154")}[self.tone]
        gradient=G.QLinearGradient(0,0,width,0)
        gradient.setColorAt(0,G.QColor(start))
        gradient.setColorAt(1,G.QColor(end))
        p.setBrush(gradient)
        track.setWidth(width)
        p.drawRoundedRect(track,min(r,width*.5),r)


class PanelButton(HoverButton):
    """One focusable hit area, including its icon and directional action."""
    def __init__(self,owner):
        super().__init__(owner)
        self.setFixedHeight(62)
        self.setObjectName("entry")
        self.setAccessibleName(tr("展开模型与额度"))
        self.clicked.connect(owner.toggle)
    def paintEvent(self,event):
        super().paintEvent(event)
        p=G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        colors=self.owner.p
        accent=G.QColor(colors["accent"])
        p.setPen(Qt.NoPen)
        p.setBrush(G.QColor(colors["card"]))
        p.drawRoundedRect(12,13,36,36,7,7)
        p.setBrush(accent)
        for i,n in enumerate((9,15,20)):
            height=n+(2+i)*self.hover
            p.drawRoundedRect(Q.QRectF(21+7*i,43-height,4,height),2,2)
        f=p.font()
        f.setPixelSize(15)
        f.setBold(True)
        p.setFont(f)
        p.setPen(G.QColor(colors["ink"]))
        p.drawText(60,26,tr("模型与额度"))
        f.setBold(False)
        f.setPixelSize(12)
        p.setFont(f)
        p.setPen(G.QColor(colors["muted"]))
        p.drawText(60,44,tr("剩余请求 · 任务轮数 · 开销试算") if self.width()>324 else tr("任务与开销试算"))
        p.setPen(Qt.NoPen)
        p.setBrush(blend("#096F60","#135749" if self.isDown() else "#108571",self.hover))
        x=self.width()-88
        p.drawRoundedRect(x,14,76,34,7,7)
        p.setPen(Qt.white)
        f.setBold(True)
        f.setPixelSize(13)
        p.setFont(f)
        p.drawText(x+12,36,tr("收起") if self.owner.progress>=.5 else tr("展开"))
        p.setPen(G.QPen(Qt.white,1.7,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        t=self.owner.progress
        p.translate(x+55+(1-2*t)*self.hover*3,31.)
        p.rotate(180*t)
        p.drawLine(-6,0,6,0)
        p.drawLine(1,-5,6,0)
        p.drawLine(1,5,6,0)


class Choice(W.QComboBox):
    def __init__(self,items=()):
        super().__init__()
        self.setCursor(Qt.PointingHandCursor)
        self.addItems(items)
        self.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(3)
        self.setView(W.QListView())
        self.view().setSpacing(1)
        self.opened=False
    def showPopup(self):
        view=self.view()
        width=max((self.fontMetrics().horizontalAdvance(self.itemText(i)) for i in range(self.count())),default=0)
        view.setMinimumWidth(min(max(self.width()-2,width+40),self.screen().availableGeometry().width()-12))
        super().showPopup()
        self.opened=view.isVisible()
        self.update()
    def hidePopup(self):
        self.opened=False
        super().hidePopup()
        self.update()
    def paintEvent(self,event):
        super().paintEvent(event)
        p=G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(G.QPen(G.QColor("#469C88"),1.7,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        x,y=self.width()-14,self.height()//2
        d=-2 if self.opened else 2
        p.drawLine(x-4,y-d,x,y+d)
        p.drawLine(x,y+d,x+4,y-d)
    def wheelEvent(self,e):
        if self.view().isVisible():super().wheelEvent(e)
        else:e.ignore()
    def choices(self,names,index):
        with Q.QSignalBlocker(self):
            if names!=[self.itemText(i) for i in range(self.count())]:
                self.clear()
                self.addItems(names)
            self.setCurrentIndex(index)


def anim(parent,fn,done):
    a=Q.QVariantAnimation(parent)
    a.setEasingCurve(Q.QEasingCurve.InOutCubic)
    a.valueChanged.connect(fn)
    a.finished.connect(done)
    return a


def play(a,start,end,duration,draw,done):
    a.stop()
    if not duration or start==end:
        draw(end)
        done()
        return
    with Q.QSignalBlocker(a):
        a.setStartValue(float(start))
        a.setEndValue(float(end))
        a.setDuration(max(40,round(abs(end-start)*duration)))
    a.start()


def required(widget,width):
    """Measure wrapped text at the actual column width, including open sections."""
    layout=widget.layout()
    return max(layout.minimumSize().height(),layout.heightForWidth(width))


class Column(W.QWidget):
    """A real column, with no scrolling viewport or scroll position."""
    def __init__(self,owner,style,gap,pad):
        super().__init__()
        self.owner=owner
        self.setObjectName(style)
        self.setAttribute(Qt.WA_StyledBackground)
        layout=W.QVBoxLayout(self)
        layout.setSpacing(gap)
        layout.setContentsMargins(*((pad,)*4 if isinstance(pad,int) else pad))
    def event(self,event):
        result=super().event(event)
        if event.type()==Q.QEvent.LayoutRequest and self.isVisible():
            self.owner.queue_fit()
        return result


class Fold(W.QWidget):
    """Reveal a full-size form or table without scaling the controls."""
    def __init__(self,owner,content,trigger,names,surface="card"):
        super().__init__()
        self.owner,self.content,self.trigger,self.names=owner,content,trigger,names
        content.setParent(self)
        content.show()
        self.progress=0.
        self.opened=False
        self.animation=anim(self,self.draw,self.done)
        self.animation.setEasingCurve(Q.QEasingCurve.InOutSine)
        self.wash=Wash(self,owner.p[surface]) if surface else None
        self.setFixedHeight(0)
        self.hide()
        self.trigger.set_label(names[0])
        self.trigger.clicked.connect(self.toggle)
        content.installEventFilter(self)
    def eventFilter(self,obj,event):
        if event.type()==Q.QEvent.LayoutRequest and self.opened and self.animation.state()==Q.QAbstractAnimation.Stopped:
            Q.QTimer.singleShot(0,self.remeasure)
        return False
    def remeasure(self):
        if self.opened and self.animation.state()==Q.QAbstractAnimation.Stopped:
            self.measure()
            self.draw(1.)
    def measure(self):
        width=self.width()
        if width<32 and self.parentWidget():width=self.parentWidget().contentsRect().width()
        layout=self.content.layout()
        measured=layout.heightForWidth(width)
        height=max(layout.minimumSize().height(),measured if measured>=0 else layout.sizeHint().height())
        self.full=max(1,height)
        self.content.setGeometry(0,0,max(1,width),self.full)
    def resizeEvent(self,event):
        if event.oldSize().width()!=self.width() and self.opened:
            self.measure()
            self.draw(self.progress)
    def toggle(self):
        self.opened=not self.opened
        if self.opened:self.owner.prepare_section(self)
        self.trigger.set_label(self.names[int(self.opened)])
        self.trigger.setAccessibleName((tr("收起") if self.opened else tr("展开"))+self.names[0])
        if self.opened:
            self.show()
            if self.parentWidget():self.parentWidget().layout().activate()
            self.measure()
        elif self.isAncestorOf(W.QApplication.focusWidget()):self.trigger.setFocus()
        duration=(180 if self.opened else 155) if self is self.owner.guide else 150
        play(self.animation,self.progress,float(self.opened),duration if self.owner.motion_on() else 0,self.draw,self.done)
        self.owner.sequence_sides()
    def draw(self,t):
        self.progress=t
        self.trigger.phase=t
        self.trigger.update()
        if self is self.owner.guide:
            self.setFixedHeight(self.full if t>0 else 0)
            self.owner.reveal_plan(t)
            return
        self.setFixedHeight(round(t*self.full))
        moving=0.<t<1.
        self.content.move(0,self.height()-self.full if moving else 0)
        if moving:
            self.wash.setGeometry(self.rect())
            self.wash.level((1-t)**1.4)
            self.wash.raise_()
        self.wash.setVisible(moving)
        # Invalidate both the trigger group and its column before painting.
        # A layout timer alone leaves a frame at the previous window size.
        group=self.parentWidget()
        column=group.parentWidget()
        group.layout().invalidate()
        group.updateGeometry()
        column.layout().invalidate()
        column.updateGeometry()
        self.owner.fit_content()
    def done(self):
        if not self.opened:
            self.hide()
            if self is self.owner.guide:self.owner.panel.schedule_expiry()
        else:
            self.remeasure()
            if self is self.owner.guide and not self.owner.expanded:self.owner.panel.refresh()
            if self is self.owner.custom_fold and W.QApplication.focusWidget() is self.trigger:
                self.owner.custom_edit.setFocus(Qt.OtherFocusReason)
        if self is self.owner.guide and self.owner.open_after_plan:
            self.owner.open_after_plan=False
            if not self.opened and not self.owner.closing:self.owner.toggle()
        self.owner.fit_content()
        self.owner.queue_fit()


class RowInk(W.QStyledItemDelegate):
    """One visual row across all columns, including the noninteractive cost table."""
    def paint(self,p,item,index):
        table=self.parent()
        colors=table.window().p
        row=index.row()
        active=row==(table.currentRow() if table.selectable else table.emphasis)
        over=table.selectable and row==table.hover_row
        bg=colors["tint"] if active else colors["field"] if over else colors["card"]
        p.save()
        p.fillRect(item.rect,G.QColor(bg))
        if active and index.column()==0:
            p.fillRect(item.rect.adjusted(0,3,3-item.rect.width(),-3),G.QColor(colors["accent"]))
        opt=W.QStyleOptionViewItem(item)
        self.initStyleOption(opt,index)
        p.setFont(opt.font)
        p.setPen(G.QColor(colors["accent"] if active and index.column()==0 else colors["ink"]))
        box=item.rect.adjusted(6 if index.column()==0 else 2,0,-2,0)
        p.drawText(box,int(opt.displayAlignment),p.fontMetrics().elidedText(opt.text,Qt.ElideRight,box.width()))
        if table.selectable and active and table.hasFocus():
            p.setPen(G.QColor(colors["accent"]))
            p.drawLine(item.rect.bottomLeft(),item.rect.bottomRight())
        p.restore()


class Table(W.QTableWidget):
    def __init__(self,headers,widths,select=False,height=26):
        super().__init__(0,len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
        self.setSelectionBehavior(W.QAbstractItemView.SelectRows)
        self.setSelectionMode(W.QAbstractItemView.SingleSelection if select else W.QAbstractItemView.NoSelection)
        self.verticalHeader().hide()
        self.verticalHeader().setMinimumSectionSize(16)
        self.verticalHeader().setDefaultSectionSize(height)
        self.horizontalHeader().setMinimumSectionSize(22)
        self.horizontalHeader().setFixedHeight(27)
        self.horizontalHeader().setSectionsClickable(False)
        self.horizontalHeader().setSectionResizeMode(W.QHeaderView.Fixed)
        self.horizontalHeader().setStretchLastSection(True)
        for i,width in enumerate(widths):self.setColumnWidth(i,width)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.setFocusPolicy(Qt.StrongFocus if select else Qt.NoFocus)
        self.row_height=height
        self.selectable=select
        self.emphasis=self.hover_row=-1
        self.setItemDelegate(RowInk(self))
        if select:
            self.viewport().setCursor(Qt.PointingHandCursor)
            self.setMouseTracking(True)
            self.entered.connect(lambda index:self.mark_hover(index.row()))
            self.viewportEntered.connect(lambda:self.mark_hover(-1))
        self.setSizePolicy(W.QSizePolicy.Ignored,W.QSizePolicy.Fixed)
    def mark_hover(self,row):
        if row==self.hover_row:return
        self.hover_row=row
        self.viewport().update()
    def leaveEvent(self,event):
        self.mark_hover(-1)
        super().leaveEvent(event)
    def fill(self,rows,active=-1,tips=None):
        if self.emphasis!=active:
            self.emphasis=active
            self.viewport().update()
        with Q.QSignalBlocker(self):
            old=self.rowCount()
            self.setRowCount(len(rows))
            if not self.selectable or len(rows)!=old:
                self.setFixedHeight(self.horizontalHeader().height()+self.row_height*len(rows))
            for i,row in enumerate(rows):
                for j,value in enumerate(row):
                    cell=self.item(i,j)
                    if not cell:
                        cell=W.QTableWidgetItem()
                        cell.setTextAlignment((Qt.AlignLeft|Qt.AlignVCenter) if j==0 else Qt.AlignCenter)
                        self.setItem(i,j,cell)
                    if cell.text()!=value:cell.setText(value)
                    cell.setToolTip(value+"\n"+tips[i] if tips else value)
                    if not self.selectable:
                        if cell.font().bold()!=(i==active):
                            font=cell.font()
                            font.setBold(i==active)
                            cell.setFont(font)
            if active>=0:self.selectRow(active)
    def wheelEvent(self,event):
        if self.verticalScrollBar().maximum():super().wheelEvent(event)
        else:event.ignore()


class Wash(W.QWidget):
    """Translucent color on top of opaque Qt content. Never uses screen transparency."""
    def __init__(self,parent,color):
        super().__init__(parent)
        self.color=G.QColor(color)
        self.rounded=False
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.hide()
        self.animation=anim(self,self.level,self.hide)
    def level(self,value):
        self.color.setAlphaF(max(0.,min(1.,value)))
        self.update()
    def paintEvent(self,e):
        painter=G.QPainter(self)
        if not self.rounded:
            painter.fillRect(e.rect(),self.color)
        else:
            painter.setRenderHint(G.QPainter.Antialiasing)
            painter.setPen(Qt.NoPen)
            painter.setBrush(self.color)
            painter.drawRoundedRect(self.rect(),12,12)
    def pulse(self):
        self.rounded=True
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        # play scales by the value range. Fade from 21% opacity in ~240 ms.
        play(self.animation,.21,0.,1150,self.level,self.hide)


class Banner(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(94)
        self.picture=None
        self.title=tr("读取中…")
    def paintEvent(self,event):
        p=G.QPainter(self)
        p.fillRect(self.rect(),G.QColor(HERO))
        p.setRenderHint(G.QPainter.SmoothPixmapTransform)
        if self.picture:p.drawImage(Q.QRect(self.width()-228,0,228,94),self.picture)
        p.setRenderHint(G.QPainter.Antialiasing)
        if self.height()<94:p.translate(0,-6)
        p.setPen(G.QPen(G.QColor("#94DEBE"),1.35,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
        p.drawPolygon(G.QPolygon([Q.QPoint(20,19),Q.QPoint(27,16),Q.QPoint(34,19),Q.QPoint(27,22)]))
        for y in (22,25):p.drawPolyline(G.QPolygon([Q.QPoint(20,y),Q.QPoint(27,y+3),Q.QPoint(34,y)]))
        p.setPen(G.QColor("#D4EAE4"))
        p.drawText(41,27,tr("全局窗口"))
        p.setPen(Qt.white)
        f=p.font()
        f.setPixelSize(22 if language()=="en" else 24)
        f.setBold(True)
        p.setFont(f)
        p.drawText(19,56 if self.height()<94 else 65,self.title)


class Jobs(Q.QObject):
    """Only plain Python data crosses the worker boundary."""
    completed=Q.Signal(object,object,object)
    def __init__(self,parent):
        super().__init__(parent)
        self.completed.connect(self.deliver,Qt.QueuedConnection)
    def deliver(self,fn,result,error):
        fn(result,error)
    def run(self,job,receive):
        def work():
            try:result,error=job(),None
            except Exception as e:result,error=None,e
            try:self.completed.emit(receive,result,error)
            except RuntimeError:pass
        Thread(target=work,daemon=True).start()

class Panel(W.QWidget):
    def __init__(self,owner):
        super().__init__(owner)
        self.owner=owner
        self.setObjectName("base")
        self.setAttribute(Qt.WA_StyledBackground)
        self.hide()
        self.prices=c.load_prices()
        self.models={}
        self.state=None
        self.key=None
        self.loading=False
        self.refresh_due=False
        self.trials={}
        self.anchors={}
        self.efforts={}
        self.readings={}
        self.custom={}
        self.period=None
        self.estimate_basis=None
        self.mode=0
        self.mode_chosen=False
        self.window=None
        self.version=0
        self.ready_version=-1
        self.running=False
        self.waiting=None
        self.results={}
        self.reports={}
        self.calc_timer=Q.QTimer(self,singleShot=True,interval=45)
        self.calc_timer.timeout.connect(self.calculate)
        self.expire=Q.QTimer(self,singleShot=True)
        self.expire.timeout.connect(self.age)
        root=W.QVBoxLayout(self)
        root.setContentsMargins(0,0,0,0)
        root.setSpacing(0)
        header=add(self,box("hero",True,10,(18,0,16,0)))
        header.setFixedHeight(owner.banner.height())
        inset=5 if owner.compact else 18
        titles=add(header,box(gap=4,pad=(0,inset,0,inset)),1)
        add(titles,label(tr("模型与额度"),"inverse"))
        self.source=add(titles,label(tr("近 7 天  ·  读取中"),"caption",True))
        self.prompt=add(header,label(tr("点选试算，不更改当前模型"),"caption"))
        self.jump=add(header,button(tr("开销试算 →"),self.jump_to,"action"))
        add(header,button(tr("←  收起侧栏"),owner.toggle,"action"))
        self.header=header
        self.body=add(self,box("background",horizontal=True,gap=12,pad=(0,12,12,12)),1)
        self.left=add(self.body,Column(owner,"card",7,12),59)
        self.right=add(self.body,Column(owner,"card",10,14),36)
        self.trial_only=False
        # Short work areas need room for inputs and cost rows side by side.
        # Use the existing estimate/trial switch only if both cards cannot fit.
        self.short=owner.available().height()<660
        self.left.setMinimumWidth(579)
        self.right.setMinimumWidth(579 if self.short else 351)
        self.double_width=self.left.minimumWidth()+self.right.minimumWidth()+24
        self.make_summary()
        self.make_trial()
        if owner.compact:
            available=owner.available().height()
            pad=4 if available<560 else 6
            self.body.layout().setContentsMargins(0,pad,12,pad)
            for card in (self.left,self.right):
                card.layout().setSpacing(2 if available<560 else 3 if available<700 else 4)
                card.layout().setContentsMargins(10,pad,10,pad)
            for table,row_height in [(self.models_table,21),(self.range_table,19),(self.costs,25)]:
                table.row_height=row_height
                table.verticalHeader().setDefaultSectionSize(row_height)
                table.horizontalHeader().setFixedHeight(22)
            self.more.content.layout().setSpacing(3)
            self.baseline.content.layout().setSpacing(3)
        # Keep the trigger in place at frame zero. Each gap is clipped
        # together with the content rather than added by the outer layout.
        self.sections=(self.ranges,self.baseline,self.more)
        for section in self.sections:
            column=section.parentWidget().parentWidget()
            section.content.layout().setContentsMargins(0,column.layout().spacing(),0,0)
        self.arrange(SIDE)
        self.setEnabled(False)

    def arrange(self,width):
        # Narrow displays use the header action instead of stacking a second
        # card below the bottom of the window.
        narrow=width<self.double_width
        self.jump.setVisible(narrow)
        self.prompt.setVisible(not narrow)
        self.left.setVisible(not narrow or not self.trial_only)
        self.right.setVisible(not narrow or self.trial_only)
        caption=tr("返回估算") if self.trial_only else tr("开销试算 →")
        if self.jump.text()!=caption:self.jump.setText(caption)
        self.body.layout().activate()

    def jump_to(self):
        self.trial_only=not self.trial_only
        self.arrange(self.width())
        self.owner.fit_content()
        (self.fields[0] if self.trial_only else self.models_table).setFocus()

    def required_height(self,width):
        self.arrange(width)
        if not self.left.isHidden():self.fit_models(width)
        return self.header.height()+required(self.body,width)

    def fit_models(self,width):
        # The viewport can yield space to a disclosure, but each row keeps
        # its original height. Only whole rows are included in a page.
        table=self.models_table
        count=table.rowCount()
        if not count:return
        layout=self.body.layout()
        if self.body.width()!=width:
            layout.setGeometry(Q.QRect(0,0,width,self.body.height()))
        margins=layout.contentsMargins()
        used=(self.header.height()+margins.top()+margins.bottom()
              +required(self.left,self.left.width())-table.height()+table.horizontalHeader().height())
        free=self.owner.available().height()-used
        height=table.row_height
        viewport=max(height,min(count*height,free))
        capacity=viewport//height
        if capacity!=self.capacity:
            self.first=max(0,table.currentRow())//capacity*capacity
        self.capacity=capacity
        self.first=min(self.first,(count-1)//capacity*capacity)
        # Keep the last few spare pixels as padding. Rounding the outer
        # height to whole rows would make the bottom edge jump each frame.
        target=table.horizontalHeader().height()+viewport
        if table.height()!=target or table.minimumHeight()!=target:
            table.setFixedHeight(target)
            self.left.updateGeometry()
        signature=(count,height,capacity,self.first)
        if signature==self.page_signature:return
        self.page_signature=signature
        with Q.QSignalBlocker(table):
            for i in range(count):
                visible=self.first<=i<self.first+capacity
                table.setRowHidden(i,not visible)
                if visible:table.setRowHeight(i,height)
        self.pager.setVisible(capacity<count)
        self.page_no.setText(f"{1+self.first//capacity} / {1+(count-1)//capacity}")
        self.back.setEnabled(self.first>0)
        self.forward.setEnabled(self.first+capacity<count)

    def show_group(self,direction):
        self.first=max(0,self.first+direction*self.capacity)
        self.owner.fit_content()

    def make_summary(self):
        left=self.left
        self.compare_size=Choice()
        self.compare_size.setFixedWidth(120)
        self.compare_size.setAccessibleName(tr("模型对比窗口"))
        self.compare_size.setToolTip(tr("只改变估算的窗口档位，不会修改全局窗口"))
        self.compare_size.currentIndexChanged.connect(self.sync)
        self.ratio_label=label(c.BASE_LABEL,"green")
        self.ratio_label.setToolTip(tr("同样的输入、缓存和输出，倍率越大，同额可用次数越多。各模型的请求数按各自使用习惯计算。"))
        self.range_button=Disclosure(self.owner)
        heading=line(left,label(tr("剩余用量估算"),"title"),self.ratio_label,None,label(tr("对比档"),"muted"),self.compare_size)
        if self.short:add(heading,self.range_button)
        self.legend=add(left,label(tr("等待额度校准"),"muted",True))
        self.detail_model=label("","modelChip")
        self.detail_model.setAlignment(Qt.AlignCenter)
        self.detail_model.setFixedHeight(22)
        self.details=label("","muted",True)
        line(left,self.detail_model,(self.details,1))
        self.band=box(horizontal=True,gap=5)
        if not self.short:add(left,self.band)
        self.uses=[]
        self.hints=[]
        for i,t in enumerate((tr("模型请求"),tr("按近期习惯"),tr("全做短任务"),tr("全做长任务"))):
            group=add(self.band,box("highlight" if i==1 else "tile",gap=1,pad=(8,7,6,7)),1)
            add(group,label(t,"green" if i==1 else "muted"))
            self.uses.append(add(group,label("—","total" if i==1 else "metric")))
            self.hints.append(add(group,label("","muted")))
        self.flare=Wash(self.band,"#74D5B7")
        self.agent=label(tr("按近期记录估算"),"green",True)
        if not self.short:
            range_group=add(left,box(gap=0))
            line(range_group,(self.agent,1),self.range_button)
        body=box(gap=5)
        self.range_table=add(body,Table([tr("使用方式"),tr("样本"),tr("保守"),tr("常规"),tr("乐观"),tr("误差 / 组"),tr("可信度")],[87,54,80,80,80,88,67],height=24))
        self.range_note=add(body,label("","muted",True))
        self.ranges=Fold(self.owner,body,self.range_button,(tr("预测范围"),tr("收起范围")))
        if self.short:
            # The forecast's six rows include both the four summary values
            # and the two agent estimates. Let them occupy the same space.
            summary=box(gap=3)
            add(summary,self.band)
            add(summary,self.agent)
            slot=add(left,W.QWidget())
            layers=W.QGridLayout(slot)
            layers.setContentsMargins(0,0,0,0)
            layers.addWidget(summary,0,0,Qt.AlignTop)
            layers.addWidget(self.ranges,0,0,Qt.AlignTop)
            self.ranges.setAttribute(Qt.WA_StyledBackground)
            self.ranges.setObjectName("forecast")
            self.ranges.setStyleSheet("QWidget#forecast {background:"+self.owner.p["card"]+"}")
        else:add(range_group,self.ranges)
        self.first=self.capacity=0
        self.page_signature=None
        self.pager=box(horizontal=True,gap=4)
        self.back=add(self.pager,button(tr("上一组"),partial(self.show_group,-1)))
        self.page_no=add(self.pager,label("","muted"))
        self.forward=add(self.pager,button(tr("下一组"),partial(self.show_group,1)))
        for b in (self.back,self.forward):
            b.setStyleSheet("min-height:18px; max-height:18px; padding:0 5px; border:none;")
        self.pager.setFixedWidth(154)
        self.pager.setFixedHeight(18)
        policy=self.pager.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.pager.setSizePolicy(policy)
        self.pager.hide()
        line(left,(label(tr("发起至完成算一轮，含关联子代理。各项共享余额，不能相加。"),"muted",True),1),self.pager)
        self.models_table=add(left,Table([tr("模型 · 点选试算"),tr("思考 / 样本"),tr("倍率"),tr("请求"),tr("任务"),tr("剩余 tokens"),tr("默认 / 上限"),tr("需用档")],
                                         [109,75,49,54,49,74,84,50],True))
        self.models_table.horizontalHeaderItem(1).setToolTip(
            tr("同模型近 7 天不足 20 次时查近 30 天，再查更早历史。最多取最近 1,500 次。\n跨档表示按同模型其他窗口推算。参考表示借用其他模型的请求习惯。任务轮数仅用近 7 天。"))
        self.models_table.horizontalHeaderItem(2).setToolTip(self.ratio_label.toolTip())
        self.models_table.currentCellChanged.connect(self.choose)
        self.meter=label(tr("读取额度中…"),"green",True)
        self.restore=button(tr("用均值"),self.reset)
        self.restore.setToolTip(tr("恢复所选模型的平均用量，保留请求次数、对比档和手动校准"))
        self.restore.setAccessibleName(tr("恢复当前试算模型的用量均值"))
        self.reload=button(tr("刷新额度"),self.refresh,"refresh")
        self.reload.setToolTip(tr("重新读取套餐余额和本地样本"))
        self.cal_button=Disclosure(self.owner)
        line(left,(self.meter,1),self.reload,self.cal_button)
        calibration_group=add(left,box(gap=0))
        self.plan=add(calibration_group,label("","muted",True))
        form=box()
        editors=add(form,box(horizontal=True,gap=12)) if self.owner.compact else form
        self.bases=[]
        self.base_rows=[]
        for i in range(2):
            edit=W.QLineEdit()
            edit.setFixedWidth(78 if self.owner.compact else 112)
            edit.textChanged.connect(self.calibrate)
            self.bases.append(edit)
            caption=label("","muted" if self.owner.compact else "")
            self.base_rows.append((line(editors,caption,None,edit,label("%","muted")),caption))
        self.clear_base=button(tr("清除校准"),self.reset_base)
        line(form,label(tr("按当前模型默认档锁定单次基准"),"muted"),None,self.clear_base)
        self.baseline=add(calibration_group,Fold(self.owner,form,self.cal_button,(tr("手动校准"),tr("收起校准"))))
        left.layout().addStretch()

    def make_trial(self):
        right=self.right
        self.name=ModelTitle()
        self.unit=label("","muted")
        line(right,(self.name,1),self.unit)
        inputs=results=right
        if self.short:
            columns=add(right,box(horizontal=True,gap=10))
            inputs=add(columns,box(gap=5),4)
            inputs.setMinimumWidth(234)
            results=add(columns,box(gap=5),5)
            results.setMinimumWidth(310)
        self.methods=[button(t,partial(self.choose_mode,i)) for i,t in enumerate((tr("套餐额度"),tr("积分"),tr("API 美元")))]
        for b in self.methods:
            b.setCheckable(True)
            b.setFixedHeight(35)
        line(inputs,*[(b,1) for b in self.methods],gap=3)
        effort=add(inputs,box("tile",gap=5,pad=9))
        self.effort=Choice()
        self.effort.setAccessibleName(tr("试算思考强度"))
        self.effort.currentIndexChanged.connect(self.set_effort)
        line(effort,label(tr("思考强度")),(self.effort,1))
        self.effort_mean=label("","green",True)
        self.effort_hint=label("","muted",True)
        if self.short:
            add(effort,self.effort_mean)
            add(effort,self.effort_hint)
        else:line(effort,(self.effort_mean,6),(self.effort_hint,5))
        self.fields=[W.QLineEdit(v) for v in ("50","0","2","1","","0","0")]
        self.steps={}
        self.fixed=[]
        for i,txt in enumerate((tr("按占用率"),tr("按输入量"))):
            b=button(txt,partial(self.set_fixed,bool(i)))
            b.setCheckable(True)
            self.fixed.append(b)
        line(inputs,*self.fixed,None,label(tr("请求次数"),"muted"))
        group=add(inputs,box(horizontal=True,gap=9))
        self.amount_unit=label("%","muted")
        for i in (0,3):
            holder=add(group,box(horizontal=True,gap=3),1)
            for d in (-1,1):
                btn=button("−" if d<0 else "+",partial(self.step,i,d),"step")
                btn.setFixedSize(25,32)
                self.steps[i,d]=btn
                if d>0:
                    edit=add(holder,self.fields[i],1)
                    edit.setMinimumWidth(42)
                    add(holder,self.amount_unit if i==0 else label(tr("次"),"muted"))
                    key=G.QShortcut(G.QKeySequence(Qt.Key_Up),edit)
                    key.setContext(Qt.WidgetShortcut)
                    key.activated.connect(partial(self.step,i,1))
                    key=G.QShortcut(G.QKeySequence(Qt.Key_Down),edit)
                    key.setContext(Qt.WidgetShortcut)
                    key.activated.connect(partial(self.step,i,-1))
                add(holder,btn)
        self.last_cost_key=None
        if self.short:inputs.layout().addStretch()
        self.costs=add(results,Table([tr("档位"),tr("消耗 / 默认"),tr("本批占比"),tr("预计请求")],[84,77,74,75],height=32))
        self.note=add(results,label("","muted",True))
        if self.short:results.layout().addStretch()
        self.note.ensurePolished()
        self.note.setMinimumHeight(self.note.fontMetrics().boundingRect(Q.QRect(0,0,320,90),Qt.TextWordWrap,tr("提示\n说明")).height())
        self.more_button=Disclosure(self.owner)
        self.summary=label("","muted",True)
        settings_group=add(right,box(gap=0))
        line(settings_group,self.more_button,(self.summary,1),self.restore)
        form=box()
        reset=button(tr("重置细项"),self.reset_detail)
        pairs=((1,tr("缓存命中率  %")),(2,tr("总输出含推理  K")),(4,tr("自定义对比档  K")),(5,tr("输入节省率  %")),(6,tr("输出节省率  %")))
        if self.owner.compact:
            columns=3 if self.short else 2
            for n,(i,caption) in enumerate(pairs):
                if n%columns==0:row=add(form,box(horizontal=True))
                field=add(row,box(gap=1),1)
                add(field,label(caption,"muted"))
                add(field,self.fields[i])
            extra=add(row,box(),1)
            extra.layout().addStretch()
            add(extra,reset)
        else:
            for i,caption in pairs:
                self.fields[i].setFixedWidth(110)
                line(form,label(caption),None,self.fields[i])
            add(form,reset)
        self.more=add(settings_group,Fold(self.owner,form,self.more_button,(tr("详细设置"),tr("收起设置"))))
        names=(tr("占用率"),tr("缓存命中率"),tr("每次输出"),tr("请求次数"),tr("自定义对比档"),tr("输入节省率"),tr("输出节省率"))
        for i,f in enumerate(self.fields):
            f.setAccessibleName(names[i])
            f.setAlignment(Qt.AlignCenter if i in (0,3) else Qt.AlignRight|Qt.AlignVCenter)
            if i==4:f.setPlaceholderText(tr("可选"))
            f.setMaxLength(16)
            f.textChanged.connect(partial(self.edit,i))
        right.layout().addStretch()

    def set_models(self,models,slug):
        if not models:return
        self.setEnabled(True)
        old=getattr(self,"home_key",None)
        self.home_key=slug
        if self.key not in models or (old!=slug and self.key==old and slug in models):
            self.key=slug if slug in models else next(iter(models))
        if not self.mode_chosen:self.mode=2 if self.owner.mode=="apiKey" else 0
        if self.models!=models:
            self.page_signature=None
            self.models=models
            self.models_table.fill([[c.model_line(m)[0]]+["—"]*7 for m in models.values()],list(models).index(self.key))
        self.sync()
        self.recompute()

    def choose(self,i,*_):
        if i<0 or i>=len(self.models):return
        self.key=list(self.models)[i]
        self.sync()

    def values(self):
        return [v.text() for v in self.fields]

    def choose_mode(self,idx):
        self.mode_chosen=True
        self.mode=idx
        self.calculate()

    def set_fixed(self,fixed):
        self.trial.fixed=fixed
        self.sync()

    def step(self,index,direction):
        field=self.fields[index]
        field.setText(c.step_value(field.text(),index==3,self.trial.fixed,self.models[self.key],direction))

    def edit(self,i,text):
        if not self.key:return
        if i==4:
            if text.strip():self.custom[self.key]=text
            else:self.custom.pop(self.key,None)
        elif i!=3:self.trial.edit(i,text)
        self.calc_timer.start()

    def set_effort(self,index):
        if index<0:return
        effort=list(self.levels)[index]
        if effort:self.efforts[self.key]=effort
        else:self.efforts.pop(self.key,None)
        self.sync()
        self.recompute()

    def reset(self):
        self.trials.pop(self.key,None)
        self.sync()

    def reset_detail(self):
        self.trial.reset_details()
        self.custom.pop(self.key,None)
        self.sync()

    def calibrate(self):
        if not self.key:return
        vals=tuple(f.text() for f in self.bases)
        if not any(v.strip() for v in vals):return self.reset_base()
        self.readings[self.key]=vals
        if not self.anchors.get(self.key):
            self.anchors[self.key]=c.calibration_price(self.models[self.key],self.prices,self.trial.fixed,self.values())
        self.calculate()
        self.recompute()

    def reset_base(self):
        self.readings.pop(self.key,None)
        self.anchors.pop(self.key,None)
        for f in self.bases:
            with Q.QSignalBlocker(f):f.clear()
        self.calculate()
        self.recompute()

    def sync(self,*_):
        if not self.key:return
        auto=tr("自动 ")+tokens(self.owner.value) if self.owner.value else tr("各自默认")
        index=max(0,self.compare_size.currentIndex())
        self.compare_size.choices([auto,"272K","500K","800K"],index)
        self.window=(self.owner.value,272000,500000,800000)[index]
        meta=self.models[self.key]
        target=c.auto_window(meta,self.window)
        self.levels=c.effort_options(meta,self.state)
        if self.efforts.get(self.key) not in self.levels:self.efforts.pop(self.key,None)
        effort=self.efforts.get(self.key)
        self.effort.choices(list(self.levels.values()),list(self.levels).index(effort))
        self.effort.setEnabled(len(self.levels)>1)
        c.select_profile(self.state,meta,target,effort)
        self.trial=self.trials.setdefault(self.key,c.TrialInputs())
        vals=self.trial.values(self.state,meta,target)
        vals[4]=self.custom.get(self.key,c.initial_size(self.owner.value,meta))
        for i,v in vals.items():
            f=self.fields[i]
            if f.text()!=v:
                with Q.QSignalBlocker(f):f.setText(v)
        for f,v in zip(self.bases,self.readings.get(self.key,("",""))):
            with Q.QSignalBlocker(f):f.setText(v)
        self.calculate()
        self.show_prediction()
        if _:self.recompute()

    def calculate(self):
        self.calc_timer.stop()
        if not self.key:return
        meta=self.models[self.key]
        fields=self.values()
        fixed=self.trial.fixed
        self.name.setText(c.model_line(meta)[0])
        self.name.setToolTip(self.name.text())
        self.unit.setText(tr("套餐等价  ·  估算") if self.mode==0 else c.heading(self.prices,self.key,self.mode==2))
        self.amount_unit.setText("K" if fixed else "%")
        for i,b in enumerate(self.methods):b.setChecked(i==self.mode)
        for i,b in enumerate(self.fixed):b.setChecked(i==int(fixed))
        for (i,d),b in self.steps.items():
            b.setEnabled(c.step_value(fields[i],i==3,fixed,meta,d)!=fields[i].strip())
        text,note=c.effort_summary(self.state,self.prices,2 in self.trial.edits)
        self.effort_mean.setText(text)
        self.effort_hint.setText(note)
        self.source.setText(c.source_text(self.state,fixed,fields))
        self.summary.setText(c.detail_summary(meta,fields)[0])
        self.fields[0].setAccessibleName(tr("每次输入量，单位 K") if fixed else tr("窗口占用率，百分比"))
        for (i,d),step in self.steps.items():
            action=(tr("增加") if d>0 else tr("减少"))+(tr("请求次数") if i==3 else tr("输入量") if fixed else tr("占用率"))
            step.setAccessibleName(action)
            step.setToolTip(action+(tr(" 1 次") if i==3 else " 10K" if fixed else tr(" 5 个百分点")))
        self.restore.setEnabled(bool(c.reference(self.state)))
        try:
            if self.mode==0:
                rows,note=c.budget(meta,self.prices,fixed,fields,self.state,self.readings.get(self.key,("","")),
                                   self.anchors.get(self.key),window=self.window)
            else:rows,note=c.estimate(meta,self.prices,self.mode==2,fixed,fields,window=self.window)
        except (ValueError,ArithmeticError) as exc:
            rows,note=[],str(exc)
        if self.window and meta.get("max_context_window") and self.window>meta["max_context_window"]:
            note=tr("对比档超出模型上限。")+note
        self.costs.setHorizontalHeaderLabels([tr("档位"),tr("消耗 / 默认"),tr("本批占比"),tr("预计请求")] if not self.mode else
                                              [tr("档位"),tr("每次输入"),tr("合计"),tr("比默认多")])
        invalid=not rows
        if invalid:
            # Typing an intermediate value must not collapse the table, move
            # the editor under the pointer, or leave the old numbers visible.
            names=[self.costs.item(i,0).text() for i in range(self.costs.rowCount())]
            if not names or self.last_cost_key!=self.key:
                names=[tokens(n) for n in c.trial_sizes(meta,window=self.window)]
            rows=[[name,"—","—","—"] for name in names]
        self.last_cost_key=self.key
        self.costs.fill(rows,-1 if invalid else c.trial_index(meta,fields,self.window)-1)
        style="noteError" if invalid else "muted"
        if self.note.objectName()!=style:
            self.note.setObjectName(style)
            self.note.style().unpolish(self.note)
            self.note.style().polish(self.note)
        self.note.setText(note)

    def show_prediction(self):
        report=self.reports.get(self.key,{})
        req=self.results.get(self.key,("—","—"))[1]
        title=c.model_line(self.models[self.key])[0] if self.key in self.models else self.key
        self.detail_model.ensurePolished()
        metrics=self.detail_model.fontMetrics()
        short=metrics.elidedText(title,Qt.ElideRight,120)
        self.detail_model.setText(short)
        self.detail_model.setFixedWidth(metrics.horizontalAdvance(short)+16)
        self.detail_model.setToolTip(tr("正在试算 ")+title+tr("，不会更改当前对话模型"))
        self.details.setText(report.get("note",tr("估算中…")))
        cells=c.task_cells(report,req)
        changed=self.uses[0].text() not in ("","—") and self.uses[0].text()!=cells[0]
        for value,text in zip(self.uses,cells):value.setText(text)
        for hint,text in zip(self.hints,c.task_captions(report)):hint.setText(text)
        title,rows,range_note=c.forecast_panel(report,req)
        self.agent.setText(title)
        for i,value in enumerate(self.uses):
            _,samples,low,_,high,_,confidence=rows[i+1]
            tip=report.get("note","")
            if low!="—" and high!="—":
                template=tr("预计 {0}–{1} 轮 · 可信度{2}") if i else tr("预计 {0}–{1} 次 · 可信度{2}")
                tip=template.format(low,high,confidence)
                if samples!="—":tip+="\n"+tr("样本")+" "+samples
            elif i and report.get("detail") and cells[i]=="—":
                tip=tr("完整任务不足 3 轮")
            value.setToolTip(tip)
            value.setAccessibleDescription(tip)
            value.parentWidget().setToolTip(tip)
        self.range_table.fill(rows[1:],1)
        self.range_note.setText(range_note)
        if changed and self.isVisible() and self.owner.transition.state()==Q.QAbstractAnimation.Stopped and self.owner.motion_on():
            self.flare.pulse()

    def recompute(self):
        """Keep at most one running and one queued job, dropping obsolete results."""
        if not self.models:return
        self.version+=1
        models,prices,window=self.models,self.prices,self.window
        # Catalog or inferred effort options can change for unselected rows.
        for slug,level in list(self.efforts.items()):
            if slug not in models or level not in c.effort_options(models[slug],self.state):
                self.efforts.pop(slug)
        readings,anchors,efforts=dict(self.readings),dict(self.anchors),dict(self.efforts)
        state=dict(self.state) if self.state else None
        def run():
            sources,reports={},{}
            data,legend=c.overview(models,prices,state,window,readings,anchors,sources,efforts,reports)
            return data,legend,sources,reports
        self.waiting=(self.version,run)
        if not self.running:self.launch()

    def launch(self):
        version,job=self.waiting
        self.waiting=None
        self.running=True
        self.owner.jobs.run(job,partial(self.result,version))

    def result(self,version,result,error):
        self.running=False
        if self.waiting:self.launch()
        if version!=self.version:return
        if self.state and not c.current_identity(self.state):return self.check_login()
        if error:
            self.legend.setText(tr("估算失败，请刷新"))
            self.clear_estimates()
            self.owner.plan_snapshot=None
            if self.owner.guide.opened:
                self.owner.plan_period.hide()
                self.owner.billing.setText(tr("估算失败，请在模型与额度中刷新"))
            return
        self.results,legend,sources,self.reports=result
        self.ready_version=version
        self.owner.display_plan()
        table,tips=[],[]
        for name,m in self.models.items():
            model,default,maximum=c.model_line(m)
            ratio,n,balance,need=self.results[name]
            tag,hint=sources.get(name,(tr("未知"),""))
            report=self.reports[name]
            table.append([model,c.effort_tag(self.efforts.get(name),tag),ratio,n,c.task_column(report),balance,default+" / "+maximum,need])
            tips.append(hint+"\n"+report.get("note",""))
        self.models_table.fill(table,list(self.models).index(self.key),tips)
        self.legend.setText(legend)
        self.show_prediction()
        # A new confidence note can wrap after the model table was paged.
        # Measure the open forecast now instead of waiting for another user action.
        if self.owner.expanded:
            if self.ranges.opened and self.ranges.animation.state()==Q.QAbstractAnimation.Stopped:self.ranges.remeasure()
            self.left.layout().invalidate()
            self.body.layout().invalidate()
            self.owner.fit_content()

    def clear_estimates(self):
        self.version+=1
        self.waiting=None
        self.results={}
        self.reports={}
        if self.models:
            self.models_table.fill([[c.model_line(m)[0]]+["—"]*7 for m in self.models.values()],list(self.models).index(self.key))
            self.show_prediction()

    def wants_quota(self):
        return self.owner.expanded or (self.owner.guide.opened and self.owner.mode in ("chatgpt","chatgptAuthTokens"))

    def check_login(self):
        if self.state and not c.current_identity(self.state):
            self.accept(c.changed_login())
            if self.wants_quota() and not self.loading:self.refresh()

    def schedule_expiry(self):
        self.expire.stop()
        if not self.state:return
        # Keep reset and hard cache deadlines even when both panes are shut.
        # Refresh and retry deadlines only matter while quota is on screen.
        delay=c.next_expiry(self.state,self.loading or not self.wants_quota())
        if delay:self.expire.start(min(86400000,delay*1000))

    def age(self):
        if self.state:self.accept(self.state)
        if self.wants_quota() and not self.loading:self.refresh()

    def refresh(self):
        if self.loading or not self.wants_quota():return
        self.loading=True
        self.reload.setEnabled(False)
        self.reload.setText(tr("刷新中…"))
        old=dict(self.state) if self.state else None
        self.owner.jobs.run(lambda:c.previous_limits(old),self.cached)

    def cached(self,previous,error):
        if previous and c.current_identity(previous):self.accept(dict(previous,pending=True))
        elif self.state:self.accept(c.changed_login())
        if self.wants_quota() and self.owner.transition.state()==Q.QAbstractAnimation.Stopped:
            self.scan()
        else:
            self.refresh_due=True
            if not self.wants_quota():self.finished()

    def scan(self):
        self.refresh_due=False
        prev=dict(self.state) if self.state else None
        signal=self.owner.jobs.completed
        def publish(data):
            signal.emit(self.progress,data,None)
        self.owner.jobs.run(lambda:c.refresh_snapshot(c.fetch_limits,prev,publish),self.received)

    def progress(self,data,error):
        if self.loading:self.accept(data)

    def finished(self):
        self.refresh_due=False
        self.loading=False
        self.reload.setText(tr("刷新额度"))
        self.reload.setEnabled(True)

    def received(self,data,error):
        self.finished()
        self.accept(data if not error else c.changed_login())

    def accept(self,data):
        if not c.current_identity(data):data=c.changed_login()
        c.expire_samples(data)
        c.expire_quota(data)
        period=(data.get("identity"),data.get("scope"),data["plan"],tuple((x,t) for x,_,t in data["windows"]))
        different=bool(self.period and self.period[:3]!=period[:3])
        keep=(self.period and not different and len(self.period[3])==len(period[3])
              and all(a==b and c.same_reset(a,old,new) and (not old or old>c.time())
                      for (a,old),(b,new) in zip(self.period[3],period[3])))
        if not keep or c.uncertain(data):
            self.anchors.clear()
            self.readings.clear()
            self.period=period
        if different or c.uncertain(data):
            self.trials.clear()
            self.efforts.clear()
            self.custom.clear()
        # A new balance or loss of calibration invalidates the old cards.
        # A refined fit of the same kind may replace them without a blank frame.
        amounts=tuple(v for _,v,_ in data["windows"])
        reference=data.get("quota_reference")
        basis=(amounts,bool(data.get("history")),reference and reference["source_plan"],
               c.samples_valid(data),bool(data.get("calibration_gap")))
        if (not keep or self.estimate_basis!=basis or c.uncertain(data) or data["blocked"]
                or not amounts or min(amounts)<=0):
            self.clear_estimates()
            self.legend.setText(tr("估算中…"))
            self.owner.plan_snapshot=None
        self.estimate_basis=basis
        self.state=data
        self.schedule_expiry()
        self.meter.setText(c.meter(data))
        self.plan.setText(c.details(data))
        names=[c.period_label(t)+tr("单次基线占比") for t,_,_ in data["windows"]] or [tr("单次基线占比"),tr("手填周期剩余")]
        for i,(row,caption) in enumerate(self.base_rows):
            row.setVisible(i<len(names))
            if i<len(names):caption.setText(names[i])
        self.sync()
        self.recompute()
        self.owner.sync_plan(data)


class Picker(W.QFrame):
    def __init__(self,owner):
        super().__init__(owner,Qt.Popup)
        self.setObjectName("card")
        self.owner=owner
        v=W.QVBoxLayout(self)
        v.setContentsMargins(8,8,8,8)
        self.search=W.QLineEdit()
        self.search.setPlaceholderText(tr("搜索对话标题、模型或日期"))
        self.search.setAccessibleName(tr("搜索本机对话"))
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.populate)
        self.search.installEventFilter(self)
        self.list=W.QListWidget()
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.list.setVerticalScrollMode(W.QAbstractItemView.ScrollPerPixel)
        self.list.itemClicked.connect(self.pick)
        self.list.itemActivated.connect(self.pick)
        self.list.installEventFilter(self)
        v.addWidget(self.search)
        v.addWidget(self.list)
        self.empty=label(tr("没有匹配的对话，换个关键词试试"),"muted",True)
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.hide()
        v.addWidget(self.empty,1)
    def open(self):
        self.search.clear()
        self.populate()
        anchor=self.owner.chat
        r=self.owner.screen().availableGeometry()
        pos=anchor.mapToGlobal(Q.QPoint(0,anchor.height()+4))
        width=min(r.width(),max(420,anchor.width()))
        h=min(345,r.height()-12)
        x=max(r.left(),min(r.right()-width,pos.x()))
        y=pos.y() if pos.y()+h<=r.bottom() else max(r.top(),pos.y()-h-anchor.height()-8)
        self.setGeometry(x,y,width,h)
        self.show()
        self.search.setFocus()
    def populate(self):
        current=self.list.currentItem()
        keep=current.data(Qt.UserRole) if self.isVisible() and current else self.owner.selected
        self.list.clear()
        query=self.search.text().casefold().strip()
        for key,title,slug,_ in self.owner.rows:
            if query not in (title+" "+(slug or "")).casefold():continue
            date,_,name=title.partition("   ")
            obj=W.QListWidgetItem((name or date)+"\n"+date+"   ·   "+(slug or ""))
            obj.setData(Qt.UserRole,key)
            obj.setToolTip(title)
            self.list.addItem(obj)
            if key==keep:self.list.setCurrentItem(obj)
        found=self.list.count()>0
        self.list.setVisible(found)
        self.empty.setVisible(not found)
        if found and self.list.currentRow()<0:self.list.setCurrentRow(0)
    def pick(self,obj):
        if obj:
            self.hide()
            self.owner.selected=obj.data(Qt.UserRole)
            self.owner.choose()
    def eventFilter(self,obj,event):
        if event.type()==Q.QEvent.KeyPress:
            key=event.key()
            if key in (Qt.Key_Down,Qt.Key_Up):
                self.list.setCurrentRow(max(0,min(self.list.count()-1,self.list.currentRow()+(1 if key==Qt.Key_Down else -1))))
            elif key in (Qt.Key_Return,Qt.Key_Enter):self.pick(self.list.currentItem())
            elif key==Qt.Key_Escape:self.hide()
            else:return False
            return True
        return False

class CaptionButton(W.QAbstractButton):
    def __init__(self,parent,close):
        super().__init__(parent)
        self.exit=close
        self.setFixedSize(44,30)
        self.setAccessibleName(tr("关闭窗口") if close else tr("最小化"))
        self.setToolTip(self.accessibleName())
        self.setFocusPolicy(Qt.NoFocus)
        self.setAttribute(Qt.WA_Hover)
        self.clicked.connect(parent.window().close if close else parent.window().showMinimized)
    def paintEvent(self,e):
        p=G.QPainter(self)
        if self.isDown() or self.underMouse():
            p.fillRect(self.rect(),G.QColor("#B6323D" if self.exit else "#245653"))
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(G.QPen(G.QColor("#EDF7F4"),1.1))
        if self.exit:
            p.drawLine(17,10,27,20)
            p.drawLine(17,20,27,10)
        else:p.drawLine(17,15,27,15)


class Caption(W.QWidget):
    """The title follows the visible client, including the revealed strip."""
    def __init__(self,owner):
        super().__init__(owner)
        self.setFixedHeight(30)
        self.language=W.QPushButton(localized("English","中文"),self)
        self.updates=W.QPushButton(self)
        self.language.clicked.connect(owner.change_language)
        for b,width in ((self.language,56),(self.updates,76)):
            b.setFixedSize(width,24)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet("""
                QPushButton { color:#E2F6EE; background:transparent; border:0;
                              font-size:12px; padding:0; border-radius:5px; min-height:0; }
                QPushButton:hover { background:#2C6159; }
                QPushButton:pressed { background:#39786D; }
                QPushButton:disabled { color:#B3D8CC; }
            """)
        self.minimize=CaptionButton(self,False)
        self.close_button=CaptionButton(self,True)
        self.drag_offset=None
        self.handoff=Q.QTimer(self,singleShot=True,interval=40)
        self.handoff.timeout.connect(self.system_move)
    def resizeEvent(self,e):
        self.language.move(self.width()-225,3)
        self.updates.move(self.width()-167,3)
        self.minimize.move(self.width()-88,0)
        self.close_button.move(self.width()-44,0)
    def paintEvent(self,e):
        p=G.QPainter(self)
        p.setRenderHint(G.QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(G.QColor(HERO))
        p.drawRoundedRect(Q.QRectF(0,0,self.width(),self.height()+10),8,8)
        self.window().windowIcon().paint(p,10,7,16,16)
        p.setPen(G.QColor("#E9F7F3"))
        p.drawText(self.rect().adjusted(33,0,-226,0),Qt.AlignVCenter|Qt.AlignLeft,self.window().windowTitle())
    def mousePressEvent(self,e):
        if e.button()!=Qt.LeftButton:return
        win=self.window()
        win.begin_drag()
        self.drag_offset=e.globalPosition().toPoint()-win.pos()
        # Keep Qt's mouse grab for the first few milliseconds. Otherwise a
        # rapid press/move/release can all be consumed by the queued Windows
        # move loop before it establishes its starting point.
        self.handoff.start()
    def system_move(self):
        if self.drag_offset is not None and W.QApplication.mouseButtons()&Qt.LeftButton:
            self.window().windowHandle().startSystemMove()
    def mouseMoveEvent(self,e):
        win=self.window()
        if win.drag_start is not None and self.drag_offset is not None and e.buttons()&Qt.LeftButton:
            win.move(e.globalPosition().toPoint()-self.drag_offset)
    def mouseReleaseEvent(self,e):
        if e.button()!=Qt.LeftButton:return
        if self.drag_offset is not None and self.handoff.isActive():
            self.window().move(e.globalPosition().toPoint()-self.drag_offset)
        self.window().end_drag()


class Window(W.QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(tr("Codex 上下文开关"))
        self.setWindowFlags(Qt.Window|Qt.FramelessWindowHint|Qt.WindowMinimizeButtonHint|Qt.WindowCloseButtonHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.p=colors()
        self.compact=self.available().height()<905
        self.setStyleSheet(sheet(self.p))
        self.caption_bar=Caption(self)
        self.updater=UpdateControl(self)
        self.client=W.QWidget(self)
        self.client.setObjectName("base")
        self.client.setAttribute(Qt.WA_StyledBackground)
        self.jobs=Jobs(self)
        self.value=self.mode=self.model=self.maximum=self.slug=self.selected=self.account_plan=None
        self.rows=[]
        self.pending=None
        self.busy=self.writing=self.closing=False
        self.read_id=0
        self.has_config=False
        self.read_hint=Q.QTimer(self,singleShot=True,interval=180)
        self.read_hint.timeout.connect(self.show_read_hint)
        self.expanded=False
        self.progress=0.
        self.drag_frame=None
        self.open_after_plan=False
        self.fit_timer=Q.QTimer(self,singleShot=True,interval=0)
        self.fit_timer.timeout.connect(self.fit_content)
        self.move_timer=Q.QTimer(self,singleShot=True,interval=70)
        self.move_timer.timeout.connect(self.after_drag)
        self.anchor=self.placed=None
        self.sections=()
        self.drag_start=None
        self.extent=0
        self.single=False
        self.transition=anim(self,self.draw_frame,self.settle)
        self.transition.setEasingCurve(Q.QEasingCurve.InOutSine)
        self.motion=Choice(tuple(map(tr,MOTION)))
        try:pref=motion_path().read_text(encoding="utf8").strip()
        except (OSError,UnicodeError):pref=""
        if pref in MOTION:self.motion.setCurrentIndex(MOTION.index(pref))
        self.motion.currentIndexChanged.connect(self.save_motion)
        self.home=box("background",gap=0)
        self.home.setParent(self.client)
        self.banner=add(self.home,Banner())
        if self.compact:self.banner.setFixedHeight(66)
        # Choose spacing once. Opening the editor never compresses the other cards.
        short_screen=self.available().height()<600
        gap=6 if short_screen else 10
        self.body=body=add(self.home,Column(self,"background",gap,(16,12,16,12)),1)
        self.message=label(tr("正在读取…"),"green",True)
        self.custom_button=Disclosure(self)
        line(body,label(tr("窗口大小"),"title"),self.custom_button,(self.message,1))
        self.message.setAlignment(Qt.AlignRight|Qt.AlignVCenter)
        self.tiers={}
        for name,title in zip(PRESETS,(tr("模型默认"),"500K","800K")):
            b=button(title,partial(self.request,name),"tier")
            b.setCheckable(True)
            self.tiers[name]=b
        # Include the extra gap inside the reveal. A new item added directly
        # to the main column would move everything by one gap at frame zero.
        self.presets=add(body,box(gap=0))
        line(self.presets,*[(v,1) for v in self.tiers.values()])
        form=box(pad=(0,gap,0,0))
        self.custom_edit=W.QLineEdit()
        self.custom_edit.setMaxLength(9)
        self.custom_edit.setPlaceholderText(tr("输入窗口大小"))
        self.custom_edit.setAccessibleName(tr("自定义窗口，单位 K"))
        self.custom_edit.returnPressed.connect(self.save_custom)
        self.apply=button(tr("应用窗口"),self.save_custom,"primary")
        line(form,(self.custom_edit,1),label("K","muted"),self.apply)
        self.custom_fold=add(self.presets,Fold(self,form,self.custom_button,(tr("自定义"),tr("自定义")),"bg"))
        self.custom_button.setToolTip(tr("输入自定义窗口大小，单位为 K"))
        self.compare=add(body,PanelButton(self))
        self.compare.setToolTip(tr("剩余请求、任务轮数、等效倍率与开销试算"))
        self.read_button=button(tr("刷新实测"),self.request,"refresh")
        self.read_button.setToolTip(tr("读取当前配置和最近对话的实际窗口"))
        line(body,label(tr("对话实测"),"title"),None,self.read_button)
        card=add(body,box("card",gap=7 if short_screen else 9,pad=10 if short_screen else 13))
        self.chat=add(card,ChatButton(self))
        self.picker=Picker(self)
        self.active=ModelTitle()
        self.verify=label(tr("未核对"),"muted")
        line(card,(self.active,1),self.verify)
        metrics=add(card,box(horizontal=True,gap=6))
        self.numbers=[]
        for i,t in enumerate((tr("模型默认"),tr("最大窗口"),tr("预计可用"))):
            cell=add(metrics,box(gap=1,pad=(0,3,0,3)),1)
            add(cell,label(t,"muted"))
            self.numbers.append(add(cell,label("—","total" if i==2 else "metric")))
        self.warning=add(card,label("","warning",True))
        self.warning.hide()
        self.amount=label(tr("等待配置回读"))
        self.percentage=label("","green")
        line(card,self.amount,None,self.percentage)
        self.bar=add(card,UsageBar(self))
        self.bar.setFixedHeight(7)
        self.bar.setTextVisible(False)
        self.bar.setRange(0,10000)
        self.bar.setValue(0)
        self.bar_anim=anim(self,lambda v:self.bar.setValue(round(v*10000)),lambda:None)
        self.caption=add(card,label(tr("读取本机最近一次请求"),"muted",True))
        self.flash=Wash(card,"#6ED3B2")
        self.plan=label(tr("套餐待确认"),"green",True)
        self.motion.setFixedWidth(105)
        self.motion.setAccessibleName(tr("界面动画偏好"))
        self.help_button=PlanButton(self)
        self.help_button.setToolTip(tr("在左侧查看套餐、周额度和 Ultrafast 费率"))
        self.plan.setAlignment(Qt.AlignCenter)
        line(body,self.help_button,(self.plan,1),self.motion)
        info=box("card",gap=6,pad=10)
        self.guide_title=add(info,ModelTitle())
        personal=add(info,box("tile",gap=2,pad=(9,6,9,6)))
        self.plan_period=add(personal,label("","muted",True))
        self.billing=add(personal,label("","green",True))
        self.plan_snapshot=None
        self.plan_tabs=W.QButtonGroup(self)
        self.usage_tab=button(tr("套餐与周倍率"),self.display_plan)
        self.speed_tab=button(tr("Ultrafast 费率"),self.display_plan)
        for tab in (self.usage_tab,self.speed_tab):
            tab.setCheckable(True)
            self.plan_tabs.addButton(tab)
        self.usage_tab.setChecked(True)
        line(info,(self.usage_tab,1),(self.speed_tab,1),gap=4)
        self.plan_table=add(info,Table([tr("套餐"),tr("周期"),tr("用量"),"Ultrafast"],[104,76,83,72],height=25))
        self.plan_table.horizontalHeaderItem(2).setToolTip(tr("Pro 各档按 Plus 周额度比较。右侧模型倍率另以 6.3 Astra 为 1×。"))
        self.speed_hint=add(info,label("","green",True))
        self.speed_table=add(info,Table([tr("模型"),tr("Pro 档位"),tr("套餐扣量"),tr("积分扣量")],[90,93,74,73],height=29))
        self.plan_note=add(info,label("","muted",True))
        line(info,button(tr("倍率出处 ↗"),lambda:G.QDesktopServices.openUrl(Q.QUrl(c.PRO_SOURCE))),None,
             button(tr("Pro 档位 ↗"),lambda:G.QDesktopServices.openUrl(Q.QUrl(c.PRO_GUIDE))),
             button(tr("官方费率 ↗"),lambda:G.QDesktopServices.openUrl(Q.QUrl(c.PLAN_PRICING))))
        # The plan is always a sibling of the home column, never below it.
        self.extra=box("background",gap=0)
        self.extra.setParent(self.client)
        self.extra.hide()
        title=add(self.extra,box("hero",True,8,(16,0,16,0)))
        title.setFixedHeight(self.banner.height())
        add(title,label(tr("套餐额度"),"inverse"))
        title.layout().addStretch()
        add(title,button(tr("收起套餐  →"),self.help_button.click,"action"))
        self.extra_body=add(self.extra,Column(self,"background",0,(16,12,0,12)),1)
        self.guide=add(self.extra_body,Fold(self,info,self.help_button,(tr("套餐额度"),tr("收起套餐")),None))
        self.plan_wash=Wash(self.guide,self.p["bg"])
        self.extra_body.layout().addStretch()
        body.layout().addStretch()
        self.h0=min(590,self.available().height())
        self.extra.resize(HOME,self.h0)
        self.extra.layout().activate()
        self.home.raise_()
        # The native frame starts at the exact visible size.
        area=self.available()
        pos=area.center()-Q.QPoint(HOME//2,self.h0//2)
        # On wide monitors reserve room for both sides so the first click
        # doesn't displace the control the user has just pointed at.
        if area.width()>=2*HOME+SIDE:pos.setX(min(pos.x(),area.right()+1-HOME-SIDE))
        self.position_client(Q.QRect(pos,Q.QSize(HOME,self.h0)))
        self.home.setGeometry(0,0,HOME,self.h0)
        # Allow two lines each for period/model and requests/tasks even before
        # the first account read. Longer messages can still grow naturally.
        layout=personal.layout()
        margins=layout.contentsMargins()
        reserved=margins.top()+margins.bottom()+layout.spacing()
        for field in (self.plan_period,self.billing):
            field.ensurePolished()
            reserved+=field.fontMetrics().boundingRect(Q.QRect(0,0,HOME,HOME),Qt.TextWordWrap,
                                                       tr("每周 100%\n剩余 100%")).height()
        personal.setMinimumHeight(reserved)
        self.panel=Panel(self)
        self.panel.setParent(self.client)
        self.sections=(self.guide,self.custom_fold,*self.panel.sections)
        self.fitting=False
        self.veil=Wash(self.client,self.p["bg"])
        self.update_tiers()
        self.display_plan()
        self.last_read=0
        self.activate=Q.QTimer(self,singleShot=True,interval=170)
        self.activate.timeout.connect(self.on_focus)
        W.QApplication.instance().applicationStateChanged.connect(self.focus_change)
        Q.QTimer.singleShot(0,self.initialize)

    def change_language(self):
        if self.closing or self.updater.busy:return
        if self.writing or self.pending is not None:
            self.updater.ask(localized("请等待配置保存后切换语言。","Finish saving before changing language."))
            return
        try:
            set_language("zh" if language()=="en" else "en",save=True)
        except OSError:
            self.updater.ask(localized("未能保存语言偏好。","Could not save the language preference."))
            return
        # Recreate translated Qt models and cached labels together. Do not
        # issue a configuration write or reuse account-bound quota data.
        new=Window()
        new.setAttribute(Qt.WA_DontShowOnScreen,self.testAttribute(Qt.WA_DontShowOnScreen))
        new.selected=self.selected
        new.custom_edit.setText(self.custom_edit.text())
        new.move(self.pos()+Q.QPoint(self.home.x(),0))
        W.QApplication.instance().widget_window=new
        new.show()
        if self.expanded:Q.QTimer.singleShot(0,new.toggle)
        elif self.guide.opened:Q.QTimer.singleShot(0,new.guide.toggle)
        self.close()
        self.deleteLater()

    def initialize(self):
        self.queue_fit()
        self.request()
        self.jobs.run(lambda:landscape(228,94,(18,67,64)),self.picture)

    def picture(self,data,error):
        if not error:
            self.banner.picture=G.QImage(data,228,94,228*3,G.QImage.Format_RGB888).copy()
            self.banner.update()

    def focus_change(self,state):
        if state==Qt.ApplicationActive and not self.closing:
            self.panel.check_login()
            self.activate.start()

    def on_focus(self):
        if not self.busy and not self.closing and monotonic()-self.last_read>1:self.request()

    def motion_on(self):
        if self.motion.currentIndex()!=1:return self.motion.currentIndex()==0
        flag=ctypes.c_int(1)
        try:ctypes.windll.user32.SystemParametersInfoW(0x1042,0,ctypes.byref(flag),0)
        except (AttributeError,OSError):pass
        return bool(flag.value)

    def save_motion(self):
        try:
            motion_path().parent.mkdir(parents=True,exist_ok=True)
            motion_path().write_text(MOTION[self.motion.currentIndex()],encoding="utf8")
        except OSError:self.message.setText(tr("动效仅本次有效"))
        if not self.motion_on():
            for a in self.findChildren(Q.QVariantAnimation):
                if (a.state()!=Q.QAbstractAnimation.Stopped):a.setCurrentTime(a.duration())

    def available(self):
        # Leave space for the Windows title bar, resize border and taskbar.
        return self.screen().availableGeometry().adjusted(10,36,-10,-12)

    def queue_fit(self):
        if not self.closing and not self.fit_timer.isActive():
            self.fit_timer.start()

    def client_rect(self):
        # Use the visible client, not the native surface's invisible margin.
        return self.client.geometry().translated(self.geometry().topLeft())

    def sync_surface(self,surface):
        # SetWindowPos alone can expose the old pixels at the new origin.
        # Submit the new origin, size and premultiplied pixels together.
        from ctypes import wintypes as t
        user,gdi=ctypes.windll.user32,ctypes.windll.gdi32
        gdi.CreateCompatibleDC.restype=t.HDC
        gdi.SelectObject.restype=t.HGDIOBJ
        scale=self.devicePixelRatioF()
        base=self.screen().geometry().topLeft()
        top=base+(surface.topLeft()-base)*scale
        size=surface.size()*scale
        pix=G.QPixmap(size)
        pix.setDevicePixelRatio(scale)
        pix.fill(Qt.transparent)
        self.caption_bar.render(pix,self.caption_bar.pos())
        self.client.render(pix,self.client.pos())
        bmp=pix.toImage().convertToFormat(G.QImage.Format_ARGB32_Premultiplied).toHBITMAP()
        if not bmp:return
        bmp=t.HBITMAP(int(bmp))
        dc=t.HDC(gdi.CreateCompatibleDC(None))
        try:
            if not dc:return
            old=t.HGDIOBJ(gdi.SelectObject(dc,bmp))
            if not old:return
            try:
                # Source-over, full opacity, per-pixel alpha (ULW_ALPHA).
                blend=(ctypes.c_ubyte*4)(0,0,255,1)
                hwnd=t.HWND(int(self.winId()))
                ok=user.UpdateLayeredWindow(hwnd,None,
                    ctypes.byref(t.POINT(top.x(),top.y())),ctypes.byref(t.SIZE(size.width(),size.height())),
                    dc,ctypes.byref(t.POINT()),0,ctypes.byref(blend),2)
                if ok:
                    # UpdateLayeredWindow bypasses SetWindowPos. Notify Qt
                    # of WM_MOVE / WM_SIZE before its next backing-store flush.
                    user.SendMessageW(hwnd,0x0003,0,(top.x()&65535)|(top.y()<<16))
                    user.SendMessageW(hwnd,0x0005,0,size.width()|(size.height()<<16))
            finally:gdi.SelectObject(dc,old)
        finally:
            if dc:gdi.DeleteDC(dc)
            gdi.DeleteObject(bmp)

    def position_client(self,rect):
        # Windows uses the entire HWND for the move outline, even alpha-zero
        # pixels. Borrow space only for the lifetime of a reveal, so the
        # native origin can stay still while the visible edges animate.
        spare=above=0
        if self.drag_start is None:
            if (self.transition.state()!=Q.QAbstractAnimation.Stopped):
                bounds=self.origin.united(self.target)
                if self.drag_frame:bounds=bounds.united(self.drag_frame[1])
                spare=max(0,rect.left()-bounds.left())
                above=max(0,rect.top()-bounds.top())
            elif any((f.animation.state()!=Q.QAbstractAnimation.Stopped) for f in self.sections):
                area=self.available()
                if (self.guide.animation.state()!=Q.QAbstractAnimation.Stopped):
                    spare=max(0,min(HOME-self.extent,rect.left()-area.left()))
                # A fractional pixel shift also changes glyph rasterization.
                # Align the first reserve to the desktop scaling grid and
                # retain that origin if the bottom edge pushes the title up.
                top=self.geometry().top()+self.caption_bar.height()
                step=self.pixel_step()
                top-=max(0,(top-area.top()+step-1)//step)*step
                above=max(0,rect.top()-top)
        title=self.caption_bar.height()
        surface=rect.adjusted(-spare,-title-above,0,0)
        self.caption_bar.setGeometry(spare,above,rect.width(),title)
        self.client.setGeometry(spare,above+title,rect.width(),rect.height())
        if self.geometry()!=surface:
            moved=self.pos()!=surface.topLeft()
            if moved and self.isVisible() and W.QApplication.platformName()=="windows" and not self.testAttribute(Qt.WA_DontShowOnScreen):
                self.sync_surface(surface)
            if self.geometry()!=surface:self.setGeometry(surface)

    def begin_drag(self):
        # Capture exactly the frame under the pointer, even halfway through
        # opening a panel. The OS determines its outline at startSystemMove.
        if self.drag_start is not None:return
        rect=self.client_rect()
        self.drag_start=rect.topLeft()
        for track in (self.transition,*(f.animation for f in self.sections)):
            if track.state()==Q.QAbstractAnimation.Running:track.pause()
        self.position_client(rect)
        self.move_timer.start()

    def moveEvent(self,event):
        super().moveEvent(event)
        if self.isVisible() and not self.isMinimized() and self.placed is not None:
            self.move_timer.start()

    def after_drag(self):
        # The native move loop may consume the button release. A timer also
        # handles cancelled moves or a click without any displacement.
        pressed=W.QApplication.mouseButtons()&Qt.LeftButton
        if self.drag_start is not None and sys.platform=="win32":
            pressed=ctypes.windll.user32.GetKeyState(1)&0x8000
        if pressed:
            self.move_timer.start()
            return
        self.end_drag()

    def end_drag(self):
        if self.drag_start is not None:
            delta=self.client_rect().topLeft()-self.drag_start
            self.caption_bar.handoff.stop()
            self.caption_bar.drag_offset=None
            self.drag_start=None
            if self.transition.state()==Q.QAbstractAnimation.Paused:
                if not delta.isNull():
                    # Expansion may now hit a different edge of the work area.
                    # Refit BOTH ends, retaining the released frame as a keyframe
                    # so resuming and reversing cannot jump or overshoot.
                    self.anchor+=delta
                    self.origin=self.fitted_rect(False)
                    self.target=self.fitted_rect(True)
                    self.panel.resize(self.panel_width(self.target),self.target.height())
                    self.drag_frame=(self.progress,self.client_rect())
                self.position_client(self.client_rect())
                self.transition.resume()
                return
            if not delta.isNull():
                self.anchor=self.client_rect().topLeft()+Q.QPoint(self.home.x(),0)
            for fold in self.sections:
                if fold.animation.state()==Q.QAbstractAnimation.Paused:fold.animation.resume()
        self.fit_content()

    def remember_position(self):
        here=self.client_rect().topLeft()
        if self.placed is None or (here-self.placed).manhattanLength()>3:
            self.anchor=here+Q.QPoint(self.home.x(),0)

    def pixel_step(self):
        dpr=self.devicePixelRatioF()
        return next((n for n in (1,2,4,5) if (n*dpr).is_integer()),1)

    def plan_extent(self,t):
        step=self.pixel_step()
        return step*round(HOME*t/step)

    def reveal_plan(self,t):
        # One reversible clock drives the width, fill, arrow and content.
        moving=0.<t<1.
        self.guide.content.move(round(10*(1-t)) if moving else 0,0)
        if moving:
            self.plan_wash.setGeometry(self.guide.rect())
            self.plan_wash.level(.86*(1-t))
            self.plan_wash.raise_()
        self.plan_wash.setVisible(moving)
        # An exposed Windows surface can be painted before a zero timer runs.
        # Position the columns in the same animation tick as the wash and arrow.
        if self.extent!=self.plan_extent(t):self.fit_content()

    def prepare_section(self,fold):
        if fold in (self.panel.ranges,self.panel.baseline) and self.available().height()<745:
            # Two tall disclosures can crowd the model list down to one row.
            # Share the space on short work areas, keeping both controls reachable.
            peer=self.panel.baseline if fold is self.panel.ranges else self.panel.ranges
            if peer.opened:peer.toggle()
        if fold is self.guide:
            self.open_after_plan=False
            if self.expanded and self.available().width()<2*HOME+591:self.toggle()
            self.panel.check_login()
            self.display_plan()

    def fitted_rect(self,expanded):
        area=self.available()
        height=max(self.h0+self.custom_fold.height(),self.banner.height()+required(self.body,HOME))
        self.extent=self.plan_extent(self.guide.progress)
        width=HOME+self.extent
        if self.extent:
            height=max(height,self.banner.height()+required(self.extra_body,HOME))
        if expanded:
            self.single=area.width()-width<591
            if self.single:width=0
            panel_width=min(max(SIDE,self.panel.double_width),area.width()-width)
            height=max(height,612 if self.compact else 712,self.panel.required_height(panel_width))
            width+=panel_width
        height=min(height,area.height())
        left=max(area.left(),min(self.anchor.x()-self.extent,area.right()-width+1))
        top=max(area.top(),min(self.anchor.y(),area.bottom()-height+1))
        return Q.QRect(left,top,width,height)

    def panel_width(self,rect):
        space=rect.width()-HOME-self.extent
        return space if space>=591 else rect.width()

    def place(self,rect):
        # The plan opens to the left of home. Model estimates keep their
        # original position on the right. Only shift home for a screen edge.
        home_x=self.extent
        old_home_x=self.home.x()
        self.home.setGeometry(home_x,0,HOME,rect.height())
        if home_x:self.extra.setGeometry(home_x-HOME,0,HOME,rect.height())
        self.extra.setVisible(bool(self.extent))
        if home_x!=old_home_x:self.update()
        if not self.panel.isHidden():
            # On a single-column screen reveal from the right edge instead
            # of painting the whole incoming panel on top of home at t=0.
            origin=round(HOME*(1-self.progress)) if self.single else home_x+HOME
            self.panel.move(origin,0)
            if self.veil.isVisible():self.veil.move(self.panel.x(),self.panel.header.height())
        self.position_client(rect)
        self.placed=rect.topLeft()

    def fit_content(self):
        if self.closing or not self.isVisible() or self.isMinimized() or (self.transition.state()!=Q.QAbstractAnimation.Stopped) or self.drag_start is not None:return
        if self.fitting:return
        self.fitting=True
        try:
            self.remember_position()
            rect=self.fitted_rect(self.expanded)
            if self.expanded:
                self.panel.resize(self.panel_width(rect),rect.height())
            self.place(rect)
        finally:self.fitting=False

    def toggle(self):
        self.picker.hide()
        if self.open_after_plan:
            self.open_after_plan=False
            return
        if not self.expanded and self.guide.opened and self.available().width()<2*HOME+591:
            self.open_after_plan=True
            self.guide.toggle()
            return
        self.expanded=not self.expanded
        if self.transition.state()==Q.QAbstractAnimation.Stopped:
            self.remember_position()
            if self.expanded:
                self.origin=self.client_rect()
                self.panel.trial_only=False
                self.panel.show()
                self.target=self.fitted_rect(True)
                self.panel.resize(self.panel_width(self.target),self.target.height())
            else:
                self.target=self.client_rect()
                self.origin=self.fitted_rect(False)
        if self.expanded:
            self.compare.setAccessibleName(tr("收起模型与额度"))
            self.panel.check_login()
            self.panel.refresh()
        else:self.compare.setAccessibleName(tr("展开模型与额度"))
        self.compare.update()
        self.veil.setGeometry(self.panel.geometry().adjusted(0,self.panel.header.height(),0,0))
        self.veil.raise_()
        self.veil.show()
        # Position the entering pane before the first queued paint. Qt may
        # skip valueChanged when an animation begins at its previous value.
        self.draw_frame(self.progress)
        play(self.transition,self.progress,float(self.expanded),
             (190 if self.expanded else 165) if self.motion_on() else 0,self.draw_frame,self.settle)
        self.sequence_sides()

    def sequence_sides(self):
        self.position_client(self.client_rect())
        # Only one animation can own the outer rectangle. In particular, on
        # narrow screens wait for the right pane to close before sliding left.
        for fold in self.sections:
            if (self.transition.state()!=Q.QAbstractAnimation.Stopped) and fold.animation.state()==Q.QAbstractAnimation.Running:
                fold.animation.pause()

    def draw_frame(self,t):
        self.progress=t
        a,b=self.origin,self.target
        fraction=t
        if self.drag_frame:
            pivot,here=self.drag_frame
            if t==pivot:
                a=b=here
            elif t<pivot:
                b=here
                fraction=t/pivot
            else:
                a=here
                fraction=(t-pivot)/(1-pivot)
        mix=lambda x,y:round(x+(y-x)*fraction)
        rect=Q.QRect(mix(a.x(),b.x()),mix(a.y(),b.y()),mix(a.width(),b.width()),mix(a.height(),b.height()))
        self.compare.update()
        self.veil.level((1-t)**2*.82)
        self.place(rect)

    def settle(self):
        self.drag_frame=None
        self.veil.hide()
        if not self.expanded:
            self.panel.hide()
            self.panel.schedule_expiry()
            self.compare.setFocus()
        if self.panel.refresh_due:
            if self.panel.wants_quota():self.panel.scan()
            else:self.panel.finished()
        self.fit_content()
        for fold in self.sections:
            if fold.animation.state()==Q.QAbstractAnimation.Paused:fold.animation.resume()

    def keyPressEvent(self,e):
        if e.key()!=Qt.Key_Escape:return super().keyPressEvent(e)
        focus=W.QApplication.focusWidget()
        if self.open_after_plan:
            self.open_after_plan=False
            return
        for section in (self.custom_fold,self.panel.more,self.panel.baseline,self.panel.ranges,self.guide):
            if section.opened and section.isVisible() and (focus==section.trigger or
                    (focus and section.isAncestorOf(focus))):
                section.toggle()
                return
        if self.expanded:self.toggle()
        elif self.guide.opened:self.guide.toggle()
        elif self.custom_fold.opened:self.custom_fold.toggle()
        else:super().keyPressEvent(e)

    def save_custom(self):
        try:self.request(custom(self.custom_edit.text(),self.maximum))
        except ValueError as exc:
            self.message.setText(tr("范围 1–{}K").format(self.maximum // 1000) if self.maximum else tr("请刷新实测"))
            self.message.setToolTip(str(exc))
            self.message.setStyleSheet("color:"+self.p["warn"])
            self.custom_edit.setFocus()
            self.custom_edit.selectAll()

    def update_tiers(self):
        for name,b in self.tiers.items():
            active=self.has_config and PRESETS[name]==self.value
            b.setChecked(active)
            b.setText(("✓  " if active else "")+(tr("模型默认") if name=="default" else name))
        self.apply.setEnabled(bool(self.maximum) and not self.closing)
        if self.maximum:self.custom_edit.setPlaceholderText(f"1–{self.maximum//1000}")
        self.banner.title=(tr("跟随模型默认") if self.value is None else tokens(self.value)) if self.has_config else tr("正在核对窗口")
        self.banner.update()

    def request(self,preset=None):
        if self.closing:return
        if self.busy:
            if preset is not None:
                self.pending=preset
                self.message.setText(tr("待应用…"))
            self.update_tiers()
            return
        self.start(preset)

    def show_read_hint(self):
        if self.busy and self.pending is None and not self.writing:
            self.message.setText(tr("读取中…"))
            self.read_button.setEnabled(False)

    def start(self,preset):
        self.busy=True
        self.writing=preset is not None
        self.last_read=monotonic()
        self.message.setStyleSheet("")
        self.message.setToolTip("")
        if self.has_config and not self.writing:
            self.read_hint.start()
        else:
            self.message.setText(tr("保存中…") if self.writing else tr("读取中…"))
            self.read_button.setEnabled(False)
        self.update_tiers()
        if not self.rows:
            self.jobs.run(lambda:recent(codex_home()),self.rows_ready)
        def get():
            result=configure(preset,details=True,with_plan=True)
            return result,read_catalog()
        self.jobs.run(get,self.configured)

    def rows_ready(self,rows,error):
        if rows is not None and not self.rows:self.set_rows(rows)

    def set_rows(self,rows):
        self.rows=rows
        if not any(r[0]==self.selected for r in rows):self.selected=rows[0][0] if rows else None
        if self.picker.isVisible():self.picker.populate()
        self.choose()

    def configured(self,payload,error):
        self.read_hint.stop()
        self.busy=self.writing=False
        self.read_button.setEnabled(True)
        if error:
            self.has_config=False
            self.maximum=self.mode=self.account_plan=None
            self.read_id+=1
            self.message.setText(tr("读取超时") if isinstance(error,Empty) else tr("核对失败"))
            self.warning.setText(str(error) or tr("Codex 暂未响应，请刷新重试。"))
            self.warning.show()
            self.clear_readback(tr("未核对"))
            self.panel.check_login()
        else:
            (self.value,self.model,self.mode,self.account_plan),rows=payload
            self.has_config=True
            self.set_rows(rows)
            self.message.setText(tr("●  已保存"))
        self.update_tiers()
        self.display_plan()
        if self.pending is not None:
            preset,self.pending=self.pending,None
            self.start(preset)
        elif self.closing:self.close()

    def pick_chat(self):
        if self.rows:self.picker.open()
        else:self.request()

    def choose(self):
        item=next((r for r in self.rows if r[0]==self.selected),None)
        caption=item[1] if item else tr("暂无对话记录，点击刷新")
        self.chat.setToolTip(caption)
        self.chat.setText(caption)
        if not self.has_config:return
        self.read_id+=1
        if getattr(self,"shown_chat",self.selected)!=self.selected:
            self.clear_readback(tr("正在读取"))
            self.caption.setText(tr("正在读取所选对话…"))
        self.shown_chat=self.selected
        args=(self.value,self.model,self.mode,self.selected,self.rows)
        def read():
            info=status(*args,display=True)
            return info,c.options(info["slug"])
        self.jobs.run(read,partial(self.readback,self.read_id))

    def clear_readback(self,status):
        # A failed read must never pair the new chat title with the old usage.
        self.slug=self.maximum=None
        self.active.setText(tr("暂无实测"))
        self.active.setToolTip("")
        self.verify.setStyleSheet("")
        self.verify.setText(status)
        self.apply.setEnabled(False)
        self.bar_anim.stop()
        self.bar.setValue(0)
        self.bar.describe(0,"")
        self.amount.setText(tr("本次未读取到窗口用量"))
        self.caption.setText(tr("点击「刷新实测」重试"))
        self.billing.setToolTip("")
        for cell in self.numbers:cell.setText("—")
        self.display_plan()

    def readback(self,seq,data,error):
        if seq!=self.read_id:return
        if error:
            self.warning.hide()
            self.clear_readback(tr("读取失败"))
            return
        info,models=data
        self.slug,self.maximum=info["slug"],info["maximum"]
        self.active.setText(info["model"])
        self.active.setToolTip(info["model"])
        self.verify.setText(info["verification"])
        self.verify.setStyleSheet(("QLabel#muted {background:%(tint)s; color:%(accent)s; border-radius:6px; padding:1px 7px;}"%self.p)
                                  if info["verification"]==tr("已生效") else "")
        self.warning.setText(info["warning"])
        self.warning.setVisible(bool(info["warning"]))
        old=self.amount.text()
        self.amount.setText(info["amount"])
        self.bar.describe(info["ratio"],info["percent"])
        self.caption.setText(info["caption"])
        self.billing.setToolTip(info["billing"][1])
        for cell,v in zip(self.numbers,info["values"]):cell.setText(v)
        play(self.bar_anim,self.bar.value()/10000,info["ratio"],220 if self.motion_on() else 0,
             lambda t:self.bar.setValue(round(t*10000)),lambda:None)
        if old!=self.amount.text() and self.motion_on():self.flash.pulse()
        self.update_tiers()
        self.display_plan()
        self.panel.set_models(models,self.slug)

    def display_plan(self):
        plan=self.account_plan if self.mode in ("chatgpt","chatgptAuthTokens") else None
        name=c.plan_name(plan)
        self.plan.setText(tr("API 密钥") if self.mode=="apiKey" else (tr("当前套餐  ")+name if plan else tr("套餐待确认")))
        p=self.panel
        state=p.state
        if state and c.plan_key(state.get("plan"))!=c.plan_key(plan):state=None
        model=(self.slug or "").removeprefix("gpt-").replace("-"," ").title()
        self.guide_title.setText(tr("套餐对比")+(" · "+model if model else ""))
        self.guide_title.setToolTip(self.guide_title.text()+tr(" · 核对日期 ")+c.PLAN_GUIDE_DATE)
        self.display_usage(p,state)
        self.display_rates(plan)

    def display_usage(self,p,state):
        context=""
        snapshot=None
        if self.mode=="apiKey":amount=self.billing.toolTip() or tr("API 按实际用量付费")
        elif self.mode not in ("chatgpt","chatgptAuthTokens"):amount=tr("登录方式待确认")
        elif not self.account_plan and p.state:amount=tr("账号待核验，暂不显示个人用量")
        else:
            ready=p.ready_version==p.version and state is not None
            row=p.results.get(self.slug) if ready else None
            report=p.reports.get(self.slug) if ready else None
            size=c.auto_window(p.models[self.slug],p.window) if self.slug in p.models else None
            effort=p.efforts.get(self.slug)
            # A refresh can deliver memory, provisional samples and the final
            # observation. Keep the last rendered numbers only while the same
            # valid balance and model settings are being recomputed.
            if (state and state.get("scope") and not c.uncertain(state)
                    and not any(state.get(k) for k in ("blocked","changed_login","local_only","scope_inherited",
                                                       "failed","calibration_gap"))
                    and state["windows"] and all(left>0 for _,left,_ in state["windows"])
                    and not c.quota_expired(state)
                    and (state.get("pending") or not c.cached_quota(state))):
                snapshot=(p.period,tuple(state["windows"]),self.slug,size,effort,
                          p.readings.get(self.slug),p.anchors.get(self.slug),
                          c.calibration_valid(state),c.samples_valid(state))
                if snapshot==self.plan_snapshot and (not ready or state.get("pending")):return
            context,amount=c.plan_summary(state,row,report,size,effort,split=True)
            if not row or row[1]=="—":snapshot=None
            if ready and not row:amount=tr("当前模型暂无用量估算")
        self.plan_snapshot=snapshot
        self.plan_period.setText(context)
        self.plan_period.setVisible(bool(context))
        self.billing.setText(amount)

    def display_rates(self,plan):
        speed=self.speed_tab.isChecked()
        self.plan_table.setVisible(not speed)
        self.speed_table.setVisible(speed)
        self.speed_hint.setVisible(speed)
        if speed:
            rows,note=c.ultrafast_guide()
            self.speed_hint.setText(c.speed_message(plan,self.slug))
            self.speed_table.fill(rows,next((i for i,m in enumerate(c.ULTRAFAST) if m==self.slug),-1))
            self.plan_note.setText(note+tr("\nUltra 是思考强度。这里仅说明速度费率，不会切换速度。"))
        else:
            rows=c.plan_guide(plan,self.slug)
            self.plan_table.fill([[("✓ " if match else "")+label,period,note,access]
                                  for match,label,period,note,access in rows],
                                 next((i for i,r in enumerate(rows) if r[0]),-1))
            self.plan_note.setText(tr("Pro 周额度以 Plus 为 1×，ChatGPT 与 Codex 共享。“条”为每 5 小时本地消息估算，双周期须同时有余额。"))

        if self.guide.opened and self.guide.progress==1. and self.guide.animation.state()==Q.QAbstractAnimation.Stopped:
            # The account snapshot and per-model estimates finish independently.
            # Reflow the summary with its final width on each data delivery.
            self.guide.content.layout().invalidate()
            self.guide.remeasure()
            self.fit_content()

    def sync_plan(self,data):
        if c.uncertain(data) or data.get("changed_login"):self.account_plan=None
        elif data.get("scope") and not any(data.get(k) for k in ("local_only","cached","pending","failed","scope_inherited")):
            self.account_plan=data["plan"]
        self.display_plan()

    def closeEvent(self,event):
        if self.updater.installing:
            event.ignore()
            return
        if self.busy and (self.writing or self.pending is not None):
            self.closing=True
            self.setEnabled(False)
            self.message.setText(tr("正在保存…"))
            event.ignore()
            return
        self.closing=True
        self.picker.hide()
        event.accept()


if __name__=="__main__":
    set_language(startup_language(Q.QLocale.system().name()))
    app=application()
    if getattr(sys,"frozen",False) and sys.platform=="win32":
        ctypes.windll.kernel32.SetDllDirectoryW(None)
    app.widget_window=Window()
    if sys.argv[1:2]==["--check-build"]:
        sys.exit(updates.preflight(sys.argv[2:]))
    app.widget_window.show()
    sys.exit(app.exec())
