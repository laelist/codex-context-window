"""Isolated Windows UI acceptance. Real calculations, simulated app server and activity."""
import sys,os,tempfile,time,threading,traceback,importlib.machinery,importlib.util
from pathlib import Path
testdir=tempfile.TemporaryDirectory()
os.environ['CODEX_HOME']=os.environ['LOCALAPPDATA']=testdir.name
scripts=Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0,str(scripts))
loader=importlib.machinery.SourceFileLoader('widget',str(scripts/'window_tool.pyw'))
w=importlib.util.module_from_spec(importlib.util.spec_from_loader('widget',loader))
loader.exec_module(w)
import costs as c
from PySide6 import QtCore as Q,QtWidgets as W
from PySide6.QtTest import QTest
clock=[1800000000]
c.time=lambda:clock[0]
c.cache_identity=lambda:'session-A'
scope="a"*64
calls=[]
def quota():
    calls.append(1)
    balance=35 if len(calls)<3 else 40
    state=c.snapshot("prolite",{"rateLimits":{"primary":{"windowDurationMins":10080,
          "resetsAt":1800300000,"usedPercent":balance}}})
    state.update(scope=scope)
    return state
def records():
    log=c.UsageLog()
    for i in range(12):
        key="demo"+str(i)
        start=clock[0]-1300+i
        main=log.begin(scope,"user",dict(turn_id=key,root_turn_id=key),start)
        log.record(main,"prolite",c.ASTRA,258400,"medium" if i%2 else "xhigh",129100,64500,100)
        if i>=6:
            sub=log.begin(scope,"subagent",dict(turn_id="sub"+key,root_turn_id=key),start+30)
            log.record(sub,"prolite","gpt-6.2-astra",475000,"low",195000,12500,3200)
            log.finish(sub,dict(type="task_complete",turn_id="sub"+key),start+710)
        log.finish(main,dict(type="task_complete",turn_id=key),start+(820 if i>=6 else 195))
    log.extend([(clock[0]-110+i,scope,'prolite','codex',i,c.ASTRA,258400,129200 if len(calls)<2 else 77520,
           129100 if len(calls)<2 else 77420,50000 if i%2 else 68000,100,
           {'primary':{'window_minutes':10080,'resets_at':1800300000,'used_percent':i//10+(25 if len(calls)<3 else 30)}},
           'medium' if i%2 else 'xhigh',20 if i%2 else 90) for i in range(110)])
    for n,(name,w,days) in enumerate((("gpt-6.2-astra",475000,16),("gpt-6.1-sol",258400,55))):
        log.extra_samples.extend((clock[0]-days*86400+i,scope,"prolite",(100+n,i),name,w,
                               122000,121500,118000,500,"low",50) for i in range(35))
    return log
c.usage_events=records
c.read_quota=quota
models={m:dict(slug=m,context_window=272000,max_context_window=872000,effective_context_window_percent=95,visibility="list") for m in (c.ASTRA,"gpt-6.2-astra")}
models["gpt-6.2-astra"]["context_window"]=500000
models[c.ASTRA].update(supported_reasoning_levels=[{"effort":x} for x in ("medium","xhigh","high")])
models={**models,**{m:dict(models[c.ASTRA],slug=m,display_name=m.upper()) for m in ('gpt-6.2-sol','gpt-6.1-terra','gpt-6.1-sol','gpt-6-astra','gpt-6-sol','gpt-6-luna','gpt-5.6-luna')}}
c.options=lambda *_:models
errors=[]
sys.excepthook=lambda *args:(traceback.print_exception(*args),errors.append("".join(traceback.format_exception(*args))))
app=w.application()
# Hosted Windows runners can expose only a small service desktop. Use a
# fixed work area there, then exercise the narrow layouts explicitly below.
if os.environ.get("CW_TEST_DESKTOP") == "1":
    w.Window.available = lambda self: Q.QRect(10, 36, 1840, 1020)
gate=threading.Event()
written=[]
def read(preset=None,**kwargs):
    if preset is None:gate.wait(2)
    else:written.append(preset)
    v=written[-1] if written else 'default'
    return (v if type(v)==int else w.PRESETS[v],c.ASTRA,'chatgpt','prolite')
w.configure=read
rows=[('m','12-15 10:34   Test one',c.ASTRA,''),('n','12-15 10:33   Test two',"gpt-6.2-astra",'')]
w.recent=lambda *a:rows
w.read_catalog=lambda:rows
import window_status
window_status.catalog=lambda *a,**k:models
# Match the 125% desktop readback: a compact date, high usage and no alert.
window_status.record=lambda *_:dict(model=None,window=258400,used=236240,start=1700000000,time=1797317100)
def contained(widget):
    assert widget.isVisible(),widget.objectName()
    parent=widget.parentWidget()
    while parent:
        bounds=Q.QRect(widget.mapTo(parent,Q.QPoint(0,0)),widget.size())
        assert parent.rect().contains(bounds),(widget.objectName(),widget.metaObject().className(),bounds,parent.rect())
        if parent==a:break
        parent=parent.parentWidget()

def tight_frame():
    # The union of the painted title and body must be the complete drag
    # footprint, with no hidden column or top strip in the native frame.
    assert a.caption_bar.pos()==Q.QPoint()
    assert a.caption_bar.geometry().united(a.client.geometry())==a.rect()
    assert a.geometry()==a.client_rect().adjusted(0,-a.caption_bar.height(),0,0)
    assert a.caption_bar.width()==a.client.width()
def fits():
    app.processEvents()
    tight_frame()
    assert not a.findChildren(W.QScrollArea),"the page must not have scrollable content"
    assert a.available().adjusted(-2,-2,2,2).contains(a.client_rect()),(a.available(),a.client_rect())
    for column in a.findChildren(w.Column):
        if not column.isVisible():continue
        contained(column)
        assert column.height()>=w.required(column,column.width()),(column.objectName(),column.size(),w.required(column,column.width()))
    for table in a.findChildren(w.Table):
        if not table.isVisible():continue
        contained(table)
        assert table.verticalScrollBar().maximum()==0,(table.height(),table.rowCount())
    for fold in a.findChildren(w.Fold):
        if not fold.opened or not fold.isVisible():continue
        contained(fold.content)
        assert fold.content.height()>=w.required(fold.content,fold.width())
    for item in (a.chat,a.compare,a.help_button,a.motion,a.plan):contained(item)
    assert not errors,errors

def compact():
    app.processEvents()
    for item in (a.chat,a.compare,a.help_button,a.motion,a.plan):contained(item)

def wait(fn,timeout=5):
    end=time.perf_counter()+timeout
    while not fn():
        QTest.qWait(4)
        assert not errors,errors
        assert time.perf_counter()<end,'timeout: '+repr(fn)
    app.processEvents()
    assert not errors,errors
a=w.Window()
a.setAttribute(Q.Qt.WA_DontShowOnScreen,True)
a.show()
a.move(a.available().left()+25+w.HOME,a.available().bottom()-a.h0-50-a.client.y())
a.motion.setCurrentIndex(0)
wait(lambda:len(a.rows)==2)
a.tiers["800K"].click()
gate.set()
wait(lambda:a.value==800000 and not a.busy and a.maximum==872000)
assert written==["800K"] and a.tiers["800K"].isChecked()
a.tiers["default"].click()
wait(lambda:not a.busy and a.value is None)
assert "Pro 100" in a.plan.text()
wait(lambda:"91.4%" in a.percentage.text() and a.bar_anim.state()==Q.QAbstractAnimation.Stopped)
if a.h0>=590:compact()
assert "已生效" in a.verify.text() and a.bar.value()>9100
assert a.bar.tone=="high" and "偏高" in a.percentage.text()
a.bar.describe(.95,"95.0%")
assert a.bar.tone=="critical" and "接近上限" in a.percentage.text()
a.active.setText("model-with-a-long-display-name-"*5)
a.chat.setText("很长的对话名称"*30)
if a.h0>=590:compact()
a.bar.describe(.12,"12.0%")
assert a.bar.tone=="normal" and a.percentage.text()=="12.0%"
a.read_button.click()
wait(lambda:not a.busy)
QTest.qWait(70)
if a.h0>=590:compact()
# The custom editor reveals one full-size row. Nothing else is scaled.
card=a.chat.parentWidget()
lower=(a.compare,a.read_button,card,a.chat,a.active,a.bar,a.caption,a.help_button)
def layout_sample(widget):
    return Q.QRect(widget.mapTo(a.home,Q.QPoint()),widget.size())
at_rest=[layout_sample(item) for item in lower]
tier_at_rest=layout_sample(a.tiers["default"])
normal_spacing=(a.body.layout().spacing(),card.layout().spacing(),card.layout().contentsMargins())
normal_rect=a.client_rect()
def verify_editor_frame():
    app.processEvents()
    assert layout_sample(a.tiers["default"])==tier_at_rest
    assert normal_spacing==(a.body.layout().spacing(),card.layout().spacing(),card.layout().contentsMargins())
    for item,old in zip(lower,at_rest):
        assert layout_sample(item)==old.translated(0,a.custom_fold.height()),(old,layout_sample(item),a.custom_fold.height())
    assert a.custom_fold.content.height()==a.custom_fold.full
    assert a.available().adjusted(-2,-2,2,2).contains(a.client_rect())
a.custom_button.click()
a.custom_fold.animation.pause()
for tick in (0,18,40,66,95,120):
    a.custom_fold.animation.setCurrentTime(tick)
    verify_editor_frame()
assert a.custom_fold.wash.isVisible()
a.custom_button.click()
wait(lambda:a.custom_fold.animation.state()==Q.QAbstractAnimation.Stopped)
QTest.qWait(35)
assert not a.custom_fold.wash.isVisible() and a.client_rect()==normal_rect
verify_editor_frame()
a.custom_button.click()
wait(lambda:a.custom_fold.animation.state()==Q.QAbstractAnimation.Stopped)
QTest.qWait(45)
verify_editor_frame()
assert a.custom_fold.content.y()==0 and not a.custom_fold.wash.isVisible()
assert a.custom_fold.full==a.custom_fold.height()
fits()
if a.h0>=590:compact()
a.custom_edit.setText("999")
a.apply.click()
assert len(written)==2 and "872" in a.message.text()
a.custom_edit.setText("360")
a.apply.click()
wait(lambda:not a.busy and a.value==360000)
a.tiers["default"].click()
wait(lambda:not a.busy and a.value is None)
a.custom_button.click()
wait(lambda:a.custom_fold.animation.state()==Q.QAbstractAnimation.Stopped)
QTest.qWait(35)
if a.available().height()>=a.h0+a.custom_fold.full:
    # At the bottom the title should rise into the transparent reserve.
    # The native top and the controls below the editor stay anchored.
    a.move(a.x(),a.available().bottom()+1-a.height())
    QTest.qWait(70)
    a.fit_content()
    tight_frame()
    foot=a.client_rect().topLeft()+layout_sample(a.help_button).topLeft()
    a.custom_button.click()
    a.custom_fold.animation.pause()
    base=a.geometry().topLeft()
    for tick in (10,46,87,128,147):
        a.custom_fold.animation.setCurrentTime(tick)
        verify_editor_frame()
        assert a.geometry().topLeft()==base
        assert a.client_rect().topLeft()+layout_sample(a.help_button).topLeft()==foot
    a.custom_button.click()
    wait(lambda:a.custom_fold.animation.state()==Q.QAbstractAnimation.Stopped)
    a.move(normal_rect.topLeft()-a.client.pos())
    QTest.qWait(70)
    a.fit_content()
    assert a.client_rect()==normal_rect
print("custom editor stable spacing, first frame, reversal and bottom docking OK")
before_plan=a.client_rect()
tight_frame()
assert a.testAttribute(Q.Qt.WA_TranslucentBackground)
left=a.help_button
assert left.geometry().left()==0 and left.geometry().right()<a.plan.x()<a.motion.x()
assert left.mapTo(a.home,Q.QPoint()).x()==a.compare.mapTo(a.home,Q.QPoint()).x()
idle=left.grab().toImage()
def stationary_home():
    # Render the top level so fractional translations of its children are visible.
    img=a.grab().toImage()
    scale=a.devicePixelRatioF()
    return img.copy(img.width()-round(w.HOME*scale)+15,round((a.client.y()+115)*scale),
                    round(340*scale),round(175*scale))
reference=stationary_home()
left.click()
native_before=a.geometry()
assert a.client.x()==w.HOME and a.caption_bar.x()==w.HOME
assert a.grab().toImage().pixelColor(60,round((a.client.y()+60)*a.devicePixelRatioF())).alpha()==0
for tick in (17,29,38,49,63,78,90):
    a.guide.animation.setCurrentTime(tick)
    # Do not call fit_content or pump timers to repair a late frame.
    assert a.home.x()==a.client.width()-w.HOME==a.plan_extent(a.guide.progress)
    assert a.client_rect().topLeft()+a.home.pos()==before_plan.topLeft()
    assert a.geometry().x()==native_before.x() and a.geometry().width()==native_before.width()
    assert a.caption_bar.x()==a.client.x() and a.caption_bar.width()==a.client.width()
    assert a.client.x()+a.home.x()==w.HOME
    assert stationary_home()==reference,("Home repainted at a fractional offset",tick,a.devicePixelRatioF())
assert 0.<left.phase<1. and left.phase==a.guide.progress and a.plan_wash.isVisible()
assert a.guide.content.x()>0 and idle!=left.grab().toImage()
left.click()
wait(lambda:a.guide.animation.state()==Q.QAbstractAnimation.Stopped)
QTest.qWait(40)
assert not a.extra.isVisible() and not a.plan_wash.isVisible() and a.client_rect()==before_plan
tight_frame()
# Hold the first quota observation until the initial layout has painted.
original_overview=c.overview
allow_overview=threading.Event()
def delayed_overview(*args,**kwargs):
    allow_overview.wait(4)
    return original_overview(*args,**kwargs)
c.overview=delayed_overview
left.click()
wait(lambda:a.guide.animation.state()==Q.QAbstractAnimation.Stopped and a.guide.height()>150)
assert left.phase==1. and a.guide.content.x()==0 and not a.plan_wash.isVisible()
def guide_layout():
    return (a.client_rect(),a.plan_table.mapTo(a,Q.QPoint()).y(),a.usage_tab.mapTo(a,Q.QPoint()).y())
initial_layout=guide_layout()
wait(lambda:a.panel.state and not a.panel.loading and a.panel.running)
fits()
contained(a.plan_table)
assert guide_layout()==initial_layout,(guide_layout(),initial_layout)
allow_overview.set()
wait(lambda:not a.panel.loading and "整周约" in a.billing.text())
QTest.qWait(40)
assert guide_layout()==initial_layout,(guide_layout(),initial_layout)
assert not a.expanded and a.panel.isHidden()
assert "已用 35%" in a.plan_period.text() and "剩余 65%" in a.plan_period.text()
assert [a.plan_table.item(i,2).text() for i in (2,3,4)]==["10× Plus","20× Plus","50× Plus"]
assert [a.plan_table.item(i,3).text() for i in (2,3,4)]==["无","6.2 Sol","4 款"]
# Re-opening must not flash a cache/loading card during a same-period refresh.
amount_before=a.billing.text()
period_before=a.plan_period.text()
left.click()
wait(lambda:a.guide.animation.state()==Q.QAbstractAnimation.Stopped)
allow_overview.clear()
left.click()
wait(lambda:a.guide.animation.state()==Q.QAbstractAnimation.Stopped and not a.panel.loading and a.panel.running)
assert guide_layout()==initial_layout
assert (a.plan_period.text(),a.billing.text())==(period_before,amount_before)
assert a.plan_period.isVisible()
allow_overview.set()
wait(lambda:not a.panel.running)
c.overview=original_overview
assert guide_layout()==initial_layout and "整周约" in a.billing.text()
assert a.panel.ready_version==a.panel.version
assert a.panel.reports[c.ASTRA]["values"][0]+" 轮" in a.billing.text()
amount_before=a.billing.text()
print("stable home pixels, cold/warm plan layout and delayed estimate delivery OK")
a.speed_tab.click()
QTest.qWait(50)
fits()
assert a.speed_table.isVisible() and not a.plan_table.isVisible()
assert "不支持 Ultrafast" in a.speed_hint.text() and "Fast" in a.speed_hint.text()
assert a.speed_table.item(0,2).text()=="6×" and a.speed_table.item(3,2).text()=="8×"
assert amount_before==a.billing.text()
a.usage_tab.click()
QTest.qWait(50)
assert a.plan_table.isVisible() and not a.speed_table.isVisible()
assert amount_before==a.billing.text() and not a.expanded and len(written)==4
assert "6.3 Astra" in a.guide_title.text()
assert a.panel.results[c.ASTRA][1] in a.billing.text() and a.panel.reports[c.ASTRA]["values"][0]+" 轮" in a.billing.text()
assert a.panel.ratio_label.text()=="6.3 Astra = 1×"
assert "30天" in a.panel.models_table.item(1,1).text()
assert "历史" in a.panel.models_table.item(4,1).text()
assert "近 7 天仅 0 次" in a.panel.models_table.item(1,1).toolTip()
assert a.panel.results[c.ASTRA][0]=="1.00×" and a.panel.results["gpt-6.2-astra"][0]=="0.33×"
QTest.qWait(70)
fits()
assert a.client.x()==0 and a.geometry().x()==native_before.x()
assert a.grab().toImage().pixelColor(60,round((a.client.y()+60)*a.devicePixelRatioF())).alpha()==255
assert a.client.width()==2*w.HOME and a.extra.geometry().right()<a.home.x()
assert a.client_rect().topLeft()+a.home.pos()==before_plan.topLeft(),(a.client_rect(),before_plan)
# A stable refresh must never mask a smaller balance, lockout or account change.
previous=dict(a.panel.state)
period,_,reset=previous["windows"][0]
for change in (dict(windows=[(period,40,reset)]),dict(windows=[(period,0,reset)]),
               dict(blocked=True),dict(scope="b"*64),dict(windows=[(period,65,reset+1000)]),
               dict(windows=[(period,65,clock[0]-1)]),dict(unverified=True)):
    a.panel.accept(dict(previous,**change))
    assert "整周约" not in a.billing.text() and "剩余 65%" not in a.plan_period.text(),change
    a.panel.accept(dict(previous))
    wait(lambda:not a.panel.running and "整周约" in a.billing.text())
fits()
print("changed balance, exhausted window, reset and identity clear stale usage immediately")
a.custom_button.click()
wait(lambda:a.custom_fold.animation.state()==Q.QAbstractAnimation.Stopped)
QTest.qWait(45)
fits()
contained(a.custom_edit)
a.custom_button.click()
a.help_button.click()
wait(lambda:a.guide.animation.state()==Q.QAbstractAnimation.Stopped and a.guide.height()==0)
assert not a.guide.isVisible() and a.help_button.phase==0.
QTest.qWait(60)
assert a.client_rect()==before_plan
fits()
a.warning.setText("长提示示例，窗口超过当前模型限制。" * 5)
a.warning.show()
QTest.qWait(110)
fits()
contained(a.warning)
a.warning.hide()
QTest.qWait(60)
fits()
print("no scrolling or clipped controls after refresh, plan, long warning, and custom input")
print('queued preset, custom bounds, plan and fold OK')
def timed(fn,done):
    start=time.perf_counter()
    fn()
    wait(done)
    return round((time.perf_counter()-start)*1000)
assert a.compare.height()>=60,("入口图标和说明文字必须放得下",a.compare.height())
normal=a.client_rect()
opens=[];closes=[];folds=[]
def check_panel_sections():
    # Nothing jumps when a new viewport becomes visible at zero height.
    # While it opens, only the clip and the lower controls may move.
    def rect(widget):
        return Q.QRect(widget.mapTo(p,Q.QPoint()),widget.size())
    def reference():
        return [rect(widget) for widget in (p.range_button,p.models_table,p.meter,p.more_button,p.costs)]
    for section in p.sections:
        if not section.trigger.isVisible():continue
        original=reference()
        tight_frame()
        section.trigger.click()
        section.animation.pause()
        native_top=a.geometry().top()
        app.processEvents()
        assert reference()==original,(section.names,original,reference())
        previous=0
        for tick in (20,52,83,115):
            section.animation.setCurrentTime(tick)
            app.processEvents()
            assert section.height()>=previous
            previous=section.height()
            assert section.content.height()==section.full
            assert section.content.y()+section.full==section.height()
            assert section.wash.isVisible() and section.wash.rect()==section.rect()
            assert a.geometry().top()==native_top
            assert rect(p.costs)==original[4]
            assert p.models_table.rowHeight(p.first)==p.models_table.row_height
            assert rect(p.models_table).top()==original[1].top()+(section.height() if section is p.ranges else 0)
            assert a.available().adjusted(-2,-2,2,2).contains(a.client_rect())
        # Reverse the animation without waiting for the open state.
        section.trigger.click()
        wait(lambda:section.animation.state()==Q.QAbstractAnimation.Stopped)
        QTest.qWait(40)
        assert not section.isVisible() and not section.wash.isVisible()
        assert reference()==original
        section.trigger.click()
        wait(lambda:section.animation.state()==Q.QAbstractAnimation.Stopped)
        QTest.qWait(30)
        assert section.content.y()==0 and not section.wash.isVisible()
        fits()
        section.trigger.click()
        wait(lambda:section.animation.state()==Q.QAbstractAnimation.Stopped)
        QTest.qWait(40)
        assert reference()==original
    print("fixed-size panel reveals, no first-frame displacement, reversals and stable rows OK")
def settled():return a.transition.state()==Q.QAbstractAnimation.Stopped
for i in range(3):
    opens.append(timed(a.compare.click,settled))
    p=a.panel
    assert p.isVisible() and a.expanded and a.client.width()>normal.width()
    assert p.x()==a.home.geometry().right()+1 and a.home.x()==0
    if normal.x()+a.client.width()<=a.available().right()+1:assert a.client_rect().x()==normal.x()
    wait(lambda:not p.loading and p.uses[0].text()!='—')
    QTest.qWait(45)
    if i==0:check_panel_sections()
    size=a.client_rect()
    a.setFocus()
    QTest.qWait(340)
    image=a.grab().toImage()
    assert '子代理' in p.agent.text() and '12 轮' in p.details.text()
    for visible in [True,False]:
        folds.append(timed(p.range_button.click,lambda:p.ranges.animation.state()==Q.QAbstractAnimation.Stopped))
        QTest.qWait(35)
        assert p.ranges.isVisible()==visible
        fits()
        if not visible:assert a.client_rect()==size
        assert p.range_button.phase==float(visible)
        assert not a.veil.isVisible()
    a.setFocus()
    QTest.qWait(65)
    assert image==a.grab().toImage(),"预测范围收起后保留了不同的像素"
    closes.append(timed(a.compare.click,settled))
    assert not p.isVisible() and a.client_rect()==normal and not a.veil.isVisible()
    if a.h0>=590:compact()
print('milliseconds: open',opens,'close',closes,'forecast',folds)
assert max(folds)<550 and max(opens+closes)<800
for pause in [30,85,130]:
    a.compare.click()
    QTest.qWait(pause)
    a.compare.click()
    wait(settled)
    assert not a.expanded and not a.panel.isVisible() and a.client_rect()==normal
a.motion.setCurrentIndex(2)
a.compare.click()
assert a.expanded and settled() and a.progress==1.
wait(lambda:not p.loading and not p.running)
# Empty and invalid input should retain table geometry but never stale prices.
assert p.right.isAncestorOf(p.restore)
assert p.detail_model.text()==c.model_line(p.models[p.key])[0]
original_input=p.fields[0].text()
original_cost=(p.costs.height(),p.costs.rowCount())
for invalid in ("","101"):
    p.fields[0].setText(invalid)
    QTest.qWait(100)
    assert (p.costs.height(),p.costs.rowCount())==original_cost
    assert all(p.costs.item(r,3).text()=="—" for r in range(p.costs.rowCount()))
    assert p.note.objectName()=="noteError"
p.fields[0].setText(original_input)
QTest.qWait(100)
assert p.note.objectName()=="muted" and p.costs.item(0,1).text()!="—"
p.models_table.mark_hover(2)
assert p.models_table.hover_row==2 and p.key==c.ASTRA
p.models_table.mark_hover(-1)
p.effort.setCurrentIndex(1)
wait(lambda:'6 轮' in p.details.text())
assert '20' in p.effort_mean.text()
p.fields[0].setText('42')
p.fields[4].setText('720')
p.models_table.selectRow(1)
assert p.key=="gpt-6.2-astra" and p.fields[0].text()!='42'
assert "近 30 天" in p.source.text() and "35 次" in p.source.text()
p.models_table.selectRow(0)
assert p.key==c.ASTRA and p.fields[0].text()=='42' and p.fields[4].text()=='720'
p.compare_size.setCurrentIndex(3)
assert p.window==800000 and a.value is None
assert "800K" in p.costs.item(p.costs.emphasis,0).text()
p.restore.click()
assert p.fields[0].text()!='42'
p.cal_button.click()
p.bases[0].setText('0.1')
wait(lambda:bool(p.anchors))
p.clear_base.click()
assert not p.anchors
p.more_button.click()
assert p.more.isVisible() and p.more_button.phase==1. and p.more.animation.state()==Q.QAbstractAnimation.Stopped
p.range_button.click()
a.help_button.click()
assert a.guide.animation.state()==Q.QAbstractAnimation.Stopped and not a.plan_wash.isVisible() and a.guide.content.x()==0
QTest.qWait(85)
fits()
if a.available().width()>=2*w.HOME+w.SIDE:
    assert a.extra.x()==0 and a.extra.geometry().right()+1==a.home.x()
    assert p.x()==a.home.geometry().right()+1 and p.geometry().right()+1==a.client.width()
    if normal.x()+w.HOME+w.SIDE<=a.available().right()+1:
        assert abs(a.client_rect().x()+a.home.x()-normal.x())<=1
    for control in (p.range_table,p.models_table,p.fields[6],a.plan_table):contained(control)
    if a.available().height()>=745:contained(p.bases[0])
    else:assert not p.baseline.opened
    if a.available().height()>=1040:assert p.capacity==len(models)
a.help_button.click()
if not a.expanded:a.compare.click()
p.range_button.click()
p.methods[1].click()
p.methods[2].click()
p.methods[0].click()
p.effort.setCurrentIndex(3)
assert '无样本' in p.effort_mean.text() or '无样本' in p.effort_hint.text()
c.cache_identity=lambda:'session-B'
p.check_login()
assert not p.trials.get(c.ASTRA) or not p.trials[c.ASTRA].edits
assert not errors,errors
wait(lambda:not p.loading and not p.running)
a.compare.click()
assert not p.isVisible()
a.pick_chat()
a.picker.search.setText('an unmatched search')
assert a.picker.empty.isVisible() and a.picker.list.isHidden()
QTest.keyClick(a.picker.search,Q.Qt.Key_Return)
assert a.picker.isVisible()
a.picker.search.setText('two')
assert not a.picker.empty.isVisible()
assert a.picker.list.count()==1
QTest.keyClick(a.picker.search,Q.Qt.Key_Return)
wait(lambda:a.selected=='n' and a.slug=="gpt-6.2-astra")
assert not a.picker.isVisible()
a.readback(a.read_id,None,RuntimeError("mock read error"))
assert a.slug is None and a.bar.value()==0 and not a.apply.isEnabled()
assert all(cell.text()=="—" for cell in a.numbers) and "失败" in a.verify.text()
a.request()
wait(lambda:not a.busy and a.slug=="gpt-6.2-astra")
assert a.apply.isEnabled() and a.numbers[0].text()!="—"
a.compare.click()
wait(lambda:not p.loading and not p.running)
normal_area=a.available
a.available=lambda:Q.QRect(30,42,1020,normal_area().height()-10)
a.fit_content()
QTest.qWait(70)
assert p.left.isVisible() and p.jump.isVisible() and not p.right.isVisible()
fits()
p.jump.click()
QTest.qWait(65)
assert not p.left.isVisible() and p.right.isVisible()
fits()
p.jump.click()
a.motion.setCurrentIndex(0)
a.help_button.click()
assert not a.expanded and (a.transition.state()!=Q.QAbstractAnimation.Stopped) and a.guide.opened
a.transition.setCurrentTime(a.transition.duration())
assert a.guide.animation.state()==Q.QAbstractAnimation.Running and a.extent==0
a.guide.animation.setCurrentTime(a.guide.animation.duration()//2)
assert 0<a.extent<w.HOME and a.extra.isVisible() and a.home.x()==a.extent
wait(lambda:a.guide.animation.state()==Q.QAbstractAnimation.Stopped and not p.loading and not p.running)
fits()
# The reverse trip must slide the outgoing left side out, not snap it shut.
a.compare.click()
assert a.open_after_plan and (a.guide.animation.state()!=Q.QAbstractAnimation.Stopped) and a.transition.state()==Q.QAbstractAnimation.Stopped
a.guide.animation.setCurrentTime(a.guide.animation.duration()//2)
assert 0<a.extent<w.HOME and not a.expanded
wait(lambda:settled() and a.expanded and not p.loading and not p.running)
assert not a.open_after_plan and a.extent==0
a.motion.setCurrentIndex(2)
a.available=normal_area
a.fit_content()
QTest.qWait(70)
a.compare.click()
QTest.qWait(50)
assert not p.isVisible() and a.client_rect()==normal,(a.client_rect(),normal)
fits()
a.help_button.click()
assert a.guide.opened
QTest.keyClick(a,Q.Qt.Key_Escape)
assert not a.guide.opened and a.client_rect()==normal
a.custom_button.click()
QTest.keyClick(a.custom_edit,Q.Qt.Key_Escape)
assert not a.custom_fold.opened
print("search, keyboard selection, error handling, pending transitions and compact geometry OK")
tight_frame()
a.motion.setCurrentIndex(0)
def drag_paused(track):
    track.setCurrentTime(track.duration()//2)
    here=a.client_rect()
    assert track.state()==Q.QAbstractAnimation.Running
    a.begin_drag()
    assert track.state()==Q.QAbstractAnimation.Paused
    tight_frame()
    assert a.client_rect()==here
    delta=Q.QPoint(6,-6)
    a.move(a.pos()+delta)
    a.fit_content()
    assert a.client_rect()==here.translated(delta)
    tight_frame()
    a.end_drag()
    assert track.state()==Q.QAbstractAnimation.Running
    wait(lambda:track.state()==Q.QAbstractAnimation.Stopped)
    QTest.qWait(35)
    tight_frame()
for trigger,track in ((a.help_button,a.guide.animation),(a.custom_button,a.custom_fold.animation),
                      (a.compare,a.transition)):
    trigger.click()
    drag_paused(track)
    trigger.click()
    wait(lambda:track.state()==Q.QAbstractAnimation.Stopped)
    tight_frame()
    a.move(normal.topLeft()-a.client.pos())
    a.fit_content()
    assert a.client_rect()==normal,(a.client_rect(),normal)
a.begin_drag()
a.end_drag()
tight_frame()
assert a.client_rect()==normal
print("visible drag outline at rest, mid-animation, after moving and after cancellation OK")
# Complete a short flick in Qt. Coalesced movement must not swallow
# the release position, and no late system move should follow.
from unittest.mock import patch
bar=a.caption_bar
start=Q.QPoint(78,15)
pointer=bar.mapToGlobal(start)
delta=Q.QPoint(52,-20)
with patch.object(a,'windowHandle') as handle:
    handle.return_value.startSystemMove.return_value=True
    bar.mousePressEvent(w.G.QMouseEvent(Q.QEvent.MouseButtonPress,start,pointer,
                        Q.Qt.LeftButton,Q.Qt.LeftButton,Q.Qt.NoModifier))
    assert bar.handoff.isActive()
    bar.mouseMoveEvent(w.G.QMouseEvent(Q.QEvent.MouseMove,start+delta/2,pointer+delta/2,
                       Q.Qt.NoButton,Q.Qt.LeftButton,Q.Qt.NoModifier))
    assert a.client_rect()==normal.translated(delta/2)
    bar.mouseReleaseEvent(w.G.QMouseEvent(Q.QEvent.MouseButtonRelease,start+delta,pointer+delta,
                          Q.Qt.LeftButton,Q.Qt.NoButton,Q.Qt.NoModifier))
    QTest.qWait(55)
    handle.return_value.startSystemMove.assert_not_called()
    assert not bar.handoff.isActive()
assert a.client_rect()==normal.translated(delta)
assert bar.drag_offset is None and a.drag_start is None
tight_frame()
a.move(normal.topLeft()-a.client.pos())
a.fit_content()
assert a.client_rect()==normal
print("fast drag before native mouse capture OK")
# Drag an incomplete reveal to the last available pixels of the work area.
# It must stay on screen after release, including the penultimate frame.
def drag_to_edge(reverse=False):
    a.compare.click()
    an=a.transition
    an.setCurrentTime(an.duration()//2)
    a.begin_drag()
    area=a.available()
    a.move(a.pos()+area.bottomRight()-a.client_rect().bottomRight()-Q.QPoint(10,10))
    here=a.client_rect()
    tight_frame()
    a.end_drag()
    assert a.client_rect()==here
    if reverse:
        an.setCurrentTime(an.currentTime()+10)
        pivot=a.client_rect()
        a.compare.click()
        assert a.client_rect()==pivot
    for t in range(an.currentTime(),an.duration(),4):
        an.setCurrentTime(t)
        assert area.adjusted(-1,-1,1,1).contains(a.client_rect()),(t,a.client_rect(),area)
    an.setCurrentTime(an.duration()-1)
    penultimate=a.client_rect()
    an.setCurrentTime(an.duration())
    assert (penultimate.topLeft()-a.client_rect().topLeft()).manhattanLength()<=2
    wait(lambda:not a.panel.loading and not a.panel.running)
    QTest.qWait(65)
    tight_frame()
    assert a.drag_frame is None and a.expanded!=reverse
    if a.expanded:
        a.compare.click()
        wait(lambda:an.state()==Q.QAbstractAnimation.Stopped)
    a.move(normal.topLeft()-a.client.pos())
    a.fit_content()
    assert a.client_rect()==normal
drag_to_edge()
drag_to_edge(True)
print("edge drag during expansion, reversal and last-frame position OK")

# Model short work areas independently of the monitor hosting the test.
def reachable(control):
    contained(control)
    point=control.mapTo(a,control.rect().center())
    hit=a.childAt(point)
    assert hit==control or (hit and control.isAncestorOf(hit)),(control,point,hit)
def short_area(width,height):
    global a
    class SmallWindow(w.Window):
        def available(self):return Q.QRect(10,36,width,height)
    a=SmallWindow()
    a.setAttribute(Q.Qt.WA_DontShowOnScreen,True)
    a.show()
    a.motion.setCurrentIndex(0)
    wait(lambda:not a.busy and a.has_config and len(a.rows)==2)
    page=a.panel
    a.compare.click()
    wait(lambda:a.transition.state()==Q.QAbstractAnimation.Stopped and not page.running and not page.loading and page.range_table.rowCount()==6)
    QTest.qWait(65)
    def reveal(fold):
        fold.trigger.click()
        wait(lambda:fold.animation.state()==Q.QAbstractAnimation.Stopped)
        QTest.qWait(45)
        fits()
    reveal(page.ranges)
    # Delayed refresh can add several lines of notes beneath both tables.
    page.range_note.setText("短期样本较少，结果仅供参考。\n按近期习惯计算。\n任务与请求共用余额。")
    page.plan.setText("测试套餐\n额外积分 0\n校准样本")
    QTest.qWait(90)
    fits()
    contained(page.range_note)
    table=page.range_table
    assert table.viewport().height()>=sum(table.rowHeight(i) for i in range(table.rowCount()))
    reachable(table.viewport())
    assert table.viewport().visibleRegion().boundingRect().height()==table.viewport().height()
    if page.right.isHidden():
        reachable(page.jump)
        page.jump.click()
    reveal(page.more)
    reset=next(b for b in page.more.findChildren(W.QAbstractButton) if b.text()=="重置细项")
    for obj in (*page.fields,reset):
        reachable(obj)
        assert obj.visibleRegion().boundingRect().height()==obj.height()
    page.fields[4].setText("450")
    page.fields[6].setText("11")
    QTest.qWait(85)
    reachable(reset)
    QTest.mouseClick(reset,Q.Qt.LeftButton)
    wait(lambda:page.fields[6].text()!="11")
    fits()
    a.close()
    a.deleteLater()
    QTest.qWait(40)
main_window=a
for size in ((1073,519),(1260,575),(1260,600),(1260,624),(1590,519)):
    short_area(*size)
a=main_window
print("small work areas: all forecast rows, savings, extra tier and reset reachable")
# An explicit last click while a write is completing must survive a close.
pause=threading.Event()
def slow(preset=None,**kw):
    if preset=='500K':pause.wait(2)
    return read(preset,**kw)
w.configure=slow
a.tiers["500K"].click()
a.tiers["800K"].click()
a.close()
pause.set()
wait(lambda:not a.isVisible(),timeout=3)
assert written[-2:]==['500K','800K'] and a.value==800000
print("close during queued writes OK")

QTest.qWait(50)
print("rapid reversal, reduced motion, input isolation, effort, calibration and identity OK")
