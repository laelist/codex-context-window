"""Local scenario comparisons. Prices are per million text tokens at standard speed."""
import json
import sqlite3
from contextlib import contextmanager
from fractions import Fraction
from decimal import Decimal, InvalidOperation
from pathlib import Path
import sys

from window_status import catalog, codex_home, read_only_uri, session_path, tokens
from i18n import tr

class _FieldError(ValueError):
    """Keep the field name separate from the localized validation message."""
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


def period_label(name):
    """Quota period names are also history keys. Translate only for display."""
    if name.endswith(" 分钟"):
        return name.removesuffix(" 分钟") + tr(" 分钟")
    return tr(name)


def _extra_label(value):
    """Translate both current and older cached snapshot annotations."""
    def format_item(item):
        if item.startswith("额外积分 "):
            return tr("额外积分 ") + tr(item.removeprefix("额外积分 "))
        if item.startswith("重置余额 ") and item.endswith(" 次"):
            return tr("重置余额 {0} 次").format(item.removeprefix("重置余额 ").removesuffix(" 次"))
        return tr(item)

    return "  ·  ".join(format_item(item) for item in value.split("  ·  "))


def _calibration_label(reason):
    suffix = " 个百分点 · 低可信"
    if reason.endswith(suffix):
        return tr("{0} 个百分点 · 低可信").format(reason.removesuffix(suffix))
    return tr(reason)



def load_prices():
    paths = [Path(__file__).with_name("rates.json")]
    for path in paths:
        try:
            rates = json.loads(path.read_bytes(), parse_float=Decimal).get("standard")
            if isinstance(rates, dict):
                break
        except (ValueError, AttributeError, OSError):
            continue
    else:
        rates = {}
    # Optional, user-owned overlay survives desktop and Linux package upgrades.
    try:
        extra = json.loads((codex_home() / "context-rates.json").read_bytes(),parse_float=Decimal)["standard"]
        if isinstance(extra,dict):
            for key,entry in extra.items():
                if isinstance(entry,dict):
                    rates[key]=entry
    except (KeyError,TypeError,OSError,ValueError):
        pass
    return rates


def triple(values):
    if not isinstance(values,list) or len(values)!=3:
        return None
    if any(type(v) not in (int,Decimal,float) or not Decimal(str(v)).is_finite()
           or not 0<=v<=1000000 for v in values):
        return None
    return tuple(Decimal(str(v)) for v in values)


def rule(prices,slug,api):
    item=prices.get(slug)
    if not isinstance(item,dict):
        item={}
    rate=triple(item.get("usd" if api else "credits"))
    limit=item.get("threshold") if api else None
    factors=triple(item.get("long_multipliers"))
    # Missing API policy is unknown, explicit null means flat pricing.
    if api and ("threshold" not in item or (limit is not None and
            (type(limit)!=int or limit<0 or not factors))):
        rate=None
    return rate,limit,factors


def heading(prices,slug,api):
    rate=rule(prices,slug,api)[0]
    return tr("开销试算   ·   ")+("USD" if api else tr("积分")) if rate else tr("用量试算   ·   tokens")


# Display only. Preserve raw plan IDs for history matching, cache keys and calibration.
# https://github.com/openai/codex/blob/main/codex-rs/tui/src/subscription.rs (Status)
PLAN_NAMES={
    "free":"Free","go":"Go","plus":"Plus","prolite":"Pro 100","pro":"Pro 200","promax":"Pro 500",
    "team":"Business","selfservebusinessprolite":"Business Premium",
    "selfservebusinessusagebased":"Business 按量","business":"Enterprise",
    "enterprise":"Enterprise","ent26":"Enterprise","enterprisecbpusagebased":"Enterprise",
    "enterprisecbpautomation":"Enterprise 自动化","edu":"Edu","eduplus":"Edu Plus","edupro":"Edu Pro",
}
PLAN_ALIASES={"pro100":"prolite","pro200":"pro","pro500":"promax"}
PLAN_GUIDE_DATE="2026-12-16"
PLAN_PRICING="https://learn.chatgpt.com/docs/pricing"
PRO_GUIDE="https://help.openai.com/en/articles/9793128-about-chatgpt-pro-tiers"
# Official *local messages* in 5 hours for Plus and Standard Business only.
# These ranges must never enter model request estimates or a Pro weekly quota.
LOCAL_MESSAGES={
    "gpt-6.3-astra":"18–150","gpt-6.2-astra":"6–50","gpt-6.2-sol":"17–180",
    "gpt-6-astra":"5–45","gpt-6.1-sol":"15–160","gpt-6.1-terra":"35–285",
    "gpt-6-sol":"15–150","gpt-6-luna":"350–3,000",
}


def plan_key(plan):
    key="".join(c for c in plan.lower() if c.isalnum()) if isinstance(plan,str) else ""
    return PLAN_ALIASES.get(key,key)


def plan_name(plan):
    return tr(PLAN_NAMES.get(plan_key(plan),"套餐待确认"))


def plan_caption(state):
    if state.get("signed_out"):return tr("未登录套餐账号")
    if uncertain(state) or state.get("changed_login") or state.get("local_only"):return tr("套餐待核验")
    title=plan_name(state.get("plan"))
    if state.get("cached") or state.get("scope_inherited"):return tr("上次套餐  ")+title
    return title


# Relative weekly allowance vs Plus, reported by Codex lead Tibo on 2026-11-08.
# Also used to project the cost of one percentage point between Pro tiers.
# Live balances and calibrations already belong to their observed tier.
PRO_SOURCE="https://x.com/thsottiaux/status/2119296267545419987"
PRO_USAGE={"prolite":10,"pro":20,"promax":50}
# Pro access and included allowance charge relative to Standard, NOT speedup.
# https://learn.chatgpt.com/docs/agent-configuration/speed
# https://learn.chatgpt.com/docs/pricing
ULTRAFAST={
    "gpt-6.2-sol":(("pro","promax"),6),
    "gpt-6.2-astra":(("promax",),6),
    "gpt-6-astra":(("promax",),8),
    "gpt-6.1-sol":(("promax",),8),
}


def plan_guide(plan,slug):
    key=plan_key(plan)
    estimate=LOCAL_MESSAGES.get(slug)
    local=tr("{0} 条").format(estimate) if estimate else tr("暂无估算")
    def pro(tier):
        models=[m for m,(tiers,_) in ULTRAFAST.items() if tier in tiers]
        access=tr("无") if not models else tr("{0} 款").format(len(models))
        if len(models)==1:access=models[0].removeprefix("gpt-").replace("-"," ").title()
        return ((tier,),PLAN_NAMES[tier],tr("每周"),f"{PRO_USAGE[tier]}× Plus",access)
    rows=[
        (("free","go"),"Free / Go",tr("未公布"),tr("Luna 标准速"),tr("无")),
        (("plus",),"Plus",tr("5 小时+周"),local,tr("无")),
        *(pro(t) for t in PRO_USAGE),
        (("team",),tr("Business 标准"),tr("5 小时+周"),local,tr("无")),
        (("selfservebusinessprolite",),tr("Business 高级"),tr("每周"),tr("周量未公布"),tr("无")),
        (("enterprise","business","enterprisecbpusagebased","enterprisecbpautomation",
          "ent26","edu","eduplus","edupro"),"Enterprise / Edu",tr("按合同"),tr("席位或积分"),tr("需授权")),
    ]
    return [(key in keys,name,period,note,speed) for keys,name,period,note,speed in rows]


def ultrafast_guide():
    from datetime import timezone
    # Midnight March 1, 2027 Pacific time (PST, UTC-8). Only eligible
    # purchased credits for the two 6.2 models are discounted until then.
    promo=time()<datetime(2027,3,1,8,tzinfo=timezone.utc).timestamp()
    rows=[]
    for slug,(tiers,charge) in ULTRAFAST.items():
        name=slug.removeprefix("gpt-").replace("-"," ").title()
        tier=" / ".join(PLAN_NAMES[t].removeprefix("Pro ") for t in tiers)
        credit="3×*" if promo and slug.startswith("gpt-6.2-") else "6×"
        rows.append((name,tier,f"{charge}×",credit))
    note=tr("按同款模型的标准速度计算消耗。套餐扣量 6× 时，同样额度约可发 1/6 的同类请求。")
    if promo:note+=tr("\n* 6.2 两款模型的额外积分按 3× 扣，太平洋时间 2027-03-01 起按 6× 扣。")
    return rows,note


def speed_message(plan,slug):
    tier=plan_key(plan)
    if slug=="gpt-6.3-astra":
        return (tr("6.3 Astra 不支持 Ultrafast。Pro 的 Fast 按标准速度的 2× 扣套餐用量和积分。")
                if tier in PRO_USAGE else tr("6.3 Astra 不支持 Ultrafast，加速可选 Fast，具体权限取决于套餐。"))
    if tier=="prolite":return tr("Pro 100 未包含 Ultrafast，购买积分也不会解锁。")
    if tier=="plus":return tr("Plus 未包含 Ultrafast。")
    if tier not in PRO_USAGE:return tr("下表仅列 Pro 档位。Enterprise / Edu 另需符合合同要求并获管理员授权。")
    tiers,charge=ULTRAFAST.get(slug,((),None))
    if tier in tiers:return tr("{0} 可用当前模型的 Ultrafast，套餐消耗为标准速度的 {1}×。").format(PLAN_NAMES[tier],charge)
    if tier=="pro":return tr("Pro 200 的 Ultrafast 仅支持 6.2 Sol。")
    return tr("当前模型未列入 Pro 500 的 Ultrafast 支持清单。")


def plan_summary(state,row=None,report=None,window=None,effort=None,*,split=False):
    context=[]
    amount=plan_amount(state,row,report,window,effort,context)
    if split:return "\n".join(context),amount
    return "\n".join(context+[amount])


def plan_amount(state,row,report,window,effort,context):
    """The same forecast as the selected home model's row, never trial field values."""
    if not state:return tr("正在读取账号额度和本机任务…")
    if uncertain(state) or state.get("changed_login") or state.get("local_only") or not state.get("scope"):
        return tr("未登录套餐账号") if state.get("signed_out") else tr("账号待核验，暂不显示个人用量")
    if quota_expired(state):return tr("额度已过期，正在重新读取…")
    if state["blocked"]:return tr("当前额度受限，请核对账号用量")
    if not state["windows"]:return tr("尚未取得套餐余额，请在模型与额度中刷新")
    cached=cached_quota(state) or state.get("failed") or state.get("scope_inherited")
    lines=[]
    for name,left,reset in state["windows"]:
        stamp=datetime.fromtimestamp(reset).strftime(tr("%m-%d %H:%M 重置")) if reset else tr("重置时间未知")
        spent=tr("已用 {0:g}% · ").format(100-left) if name=="每周" and not cached else ""
        lines.append((tr("缓存 · ") if cached else "")+spent+tr("{0}剩余 {1:g}% · ").format(period_label(name),left)+stamp)
    if any(left<=0 for _,left,_ in state["windows"]):
        lines.append(tr("当前可用 0 次，需等待已用尽的周期重置"))
    elif row is None:
        lines.append(tr("正在换算请求和任务…"))
    elif row[1]=="—":
        rounds=((report or {}).get("values") or ("—",))[0]
        if rounds!="—":
            if report.get("balance_reference"):lines.append(tr(report["balance_reference"]))
            if report.get("task_plan_reference"):lines.append(tr("任务参考原套餐"))
            context.extend(lines)
            return tr("剩余约 {0} 轮任务 · 请求样本不足").format(rounds)
        if state.get("calibration_gap"):
            lines.append(tr("已读 {0} 轮，连续额度样本不足，可手动校准").format(len(state.get('tasks',()))))
        elif len(state["windows"])>1:
            lines.append(tr("两周期均需有余额，请分别填写单次占比"))
        else:lines.append((report or {}).get("note") or tr("额度样本不足，可手动校准"))
    else:
        report=report or {}
        meta=[tokens(window) if window else tr("默认档"),(tr("思考 ")+tr(EFFORT_NAMES.get(effort,effort))) if effort else tr("平均强度")]
        if report.get("manual"):meta.append(tr("手动校准"))
        elif report.get("short_calibration"):meta.append(tr("{0} 个百分点 · 低可信").format(report['short_calibration']))
        elif report.get("balance_reference"):meta.append(tr(report["balance_reference"]))
        elif report.get("reference") and report.get("request_period",7)==7:meta.append(tr("跨档或跨模型参考"))
        if report.get("request_period",7)!=7:
            meta.append(tr("请求按近 30 天") if report["request_period"]==30 else tr("请求按历史参考"))
        if report.get("request_plan_reference"):meta.append(tr("请求参考原套餐"))
        elif report.get("request_reference"):meta.append(tr("请求为跨模型参考"))
        if report.get("request_effort_reference"):meta.append(tr("请求参考综合强度"))
        if report.get("task_plan_reference") and report.get("values",("—",))[0]!="—":
            meta.append(tr("任务参考原套餐"))
        if len(meta)==2:meta.append(tr("近 7 天估算"))
        lines.append(" · ".join(meta))
        context.extend(lines)
        lines=[]
        rounds=report.get("values",("—",))[0]
        lines.append(tr("剩余约 {0} 次请求").format(row[1])+(tr(" 或 {0} 轮任务").format(rounds) if rounds!="—" else tr(" · 任务样本不足")))
        # Scale the unrounded independent capacities, never the displayed integers.
        if (len(state["windows"])==1 and state["windows"][0][0]=="每周" and not report.get("manual")
                and calibration_valid(state) and report.get("request",{}).get("capacity") is not None):
            scale=Fraction(100)/Fraction(str(state["windows"][0][1]))
            count=int(report["request"]["capacity"]*scale)
            tasks=(report.get("detail") or [{}])[0].get("capacity")
            lines.append(tr("整周约 {0:,} 次请求").format(count)+(tr(" 或 {0:,} 轮任务").format(int(tasks*scale)) if tasks is not None else ""))
    return "\n".join(lines)


def plan_note(prices,slug):
    item=prices.get(slug)
    text=item.get("plan_note") if isinstance(item,dict) else None
    return tr(text) if isinstance(text,str) else ""


def options(current):
    home = codex_home()
    entries = catalog(home, include_bundled=False)
    # The Linux cache can be produced by an older desktop release.
    if not entries or sys.platform.startswith("linux"):
        entries = catalog(home)
    if current and current not in entries:
        bundled = catalog(home)
        if current in bundled:
            entries[current] = bundled[current]
    visible = [s for s, m in entries.items() if m.get("visibility") == "list" and m.get("context_window")]
    if current in entries and current not in visible:
        visible.insert(0, current)
    return {s: entries[s] for s in visible}


def model_line(meta):
    return (meta.get("display_name") or meta["slug"], tokens(meta.get("context_window")),
            tokens(meta.get("max_context_window")))


def number(text, name, upper, decimals=0, lower=0):
    try:
        raw=text.strip()
        if not raw or len(raw)>12 or not raw.replace(".", "", 1).isdigit():
            raise ValueError
        n = Decimal(raw)
        if not n.is_finite() or n < lower or n > upper or n.as_tuple().exponent < -decimals:
            raise ValueError
    except (InvalidOperation, ValueError):
        precision = tr("整数") if not decimals else tr("数值，最多 {0} 位小数").format(decimals)
        raise _FieldError(name,tr("{0}请输入 {1} 至 {2} 的{3}。").format(name,lower,upper,precision)) from None
    return n


def step_value(raw, requests, fixed, meta, direction):
    if requests:
        low,high,places,step=1,100000,0,1
    elif fixed:
        low,high,places,step=0,(meta.get("max_context_window") or 0)//1000,3,10
    else:
        low,high,places,step=0,100,2,5
    try:
        current=number(raw,"",10**12,places,0)
    except ValueError:
        return str(low)
    if not low<=current<=high:return str(max(low,min(high,current)))
    value=max(low,min(high,current+step*direction))
    if current==value:return raw.strip()
    return format(Decimal(value).normalize(),"f")


def detail_summary(meta,fields):
    try:
        limit=(meta.get("max_context_window") or 0)//1000
        cache=number(fields[1],tr("缓存命中率"),100,2)
        output=number(fields[2],tr("每次输出"),limit,3)
        if int(output*1000)>=(meta.get("context_window") or 0)*(meta.get("effective_context_window_percent") or 0)//100:
            return tr("输出超出默认档，见其他档位"),True
        if fields[4].strip():
            number(fields[4],tr("自定义档"),limit,lower=1)
        a=number(fields[5],tr("输入节省率"),100,2)
        b=number(fields[6],tr("输出节省率"),100,2)
    except _FieldError as err:
        return err.field+tr("有误，点击调整"),True
    def short(n):return format(n.normalize(),"f")
    if a or b:
        return tr("输入省 {0}%  ·  输出省 {1}%").format(short(a),short(b)),False
    return tr("缓存 {0}%  ·  每次输出 {1}K").format(short(cache),short(output)),False


def occupancy_input(usable,percent,output):
    target=int(usable*percent/100)
    if target<output:
        minimum=(output*10000+usable-1)//usable
        raise ValueError(tr("目标仅 {0:,} tokens，低于输出 {1:,}。请将占用率调至 {2:.2f}% 以上或减少输出。").format(target,output,minimum/100))
    return target-output


def trial_sizes(meta, custom=None, window=None):
    # Default stays first as the cost baseline. Presets and custom sizes appear once.
    return list(dict.fromkeys(n for n in (meta.get("context_window"),272000,500000,800000,custom,window) if n))


def trial_index(meta,fields,window):
    if not window:return 1
    try:
        custom=int(number(fields[4],tr("自定义（K）"),(meta.get("max_context_window") or 0)//1000,lower=1))*1000 if fields[4].strip() else None
    except ValueError:
        return 0
    return trial_sizes(meta,custom,window).index(window)+1


def estimate(meta, prices, api, fixed, fields, measurements=None, *, window=None, reference_only=False):
    default = meta.get("context_window")
    maximum = meta.get("max_context_window")
    efficiency = meta.get("effective_context_window_percent")
    if not all((default, maximum, efficiency)):
        raise ValueError(tr("缺少窗口参数，请刷新模型目录。"))
    amount, cache, output, count, custom = fields[:5]
    save_in,save_out=fields[5:] or ("0","0")
    in_ratio=1-number(save_in,tr("输入节省率"),100,2)/100
    out_ratio=1-number(save_out,tr("输出节省率"),100,2)/100
    if fixed:
        amount = int(number(amount, tr("输入量（K）"), maximum // 1000, 3) * 1000)
    else:
        amount = number(amount, tr("使用率（%）"), 100, 2)
    cache = number(cache, tr("缓存命中率（%）"), 100, 2) / 100
    output = int(number(output, tr("输出量（K）"), maximum // 1000, 3) * 1000)
    base_output=output
    output=int(base_output*out_ratio)
    count = int(number(count, tr("请求数"), 100000, lower=1))
    baseline_error=None
    extra = None
    if custom.strip():
        extra = int(number(custom, tr("自定义（K）"), maximum // 1000, lower=1))*1000
    sizes = trial_sizes(meta,extra,window)
    rate,limit,factors=rule(prices,meta["slug"],api)
    def fmt(n):
        return f"{n:,.4f}" if rate else tokens(n)
    rows = []
    baseline = None
    clipped = False
    for index, size in enumerate(sizes):
        name=(tr("默认 ") if index==0 else "")+tokens(size)
        usable = size * efficiency // 100
        if size > maximum or output >= usable:
            rows.append((name, tr("超上限") if size > maximum else tr("输出超限"), "—", "—"))
            continue
        available = usable - output
        # Hold the reference task constant when changing output efficiency.
        try:
            before=amount if fixed else occupancy_input(usable,amount,base_output)
        except ValueError as exc:
            if index==0:baseline_error=exc
            rows.append((name,tr("占用不足"),"—",tr("减少输出")))
            continue
        requested=int(before*in_ratio)
        actual=min(requested,available)
        capped=requested>available
        clipped |= capped
        long = rate and limit is not None and actual > limit
        input_label = tokens(actual) + ("*" if capped else "") + (" ↑" if long else "")
        if rate:
            fresh,cached,out=rate
            if long:
                fresh,cached,out=(v*k for v,k in zip(rate,factors))
            total=(actual*((1-cache)*fresh+cache*cached)+output*out)*count/1000000
        else:
            total=(actual+output)*count
        if measurements is not None and not (reference_only and capped):
            measurements[index]=total/count
        if index==0 and not capped:
            baseline=total
        change=tr("基准") if index==0 and not capped else "—"
        if index and not capped and baseline is not None:
            diff = total - baseline
            change = (("+" if diff>0 else "")+fmt(diff)) if diff else "0"
        rows.append((name, input_label, fmt(total), change))
    notes=[]
    if baseline is None:
        if not reference_only and not any(row[2]!="—" for row in rows):
            if baseline_error:raise baseline_error
            raise ValueError(tr("当前各档均无法容纳输出，请减少输出或增大可用窗口。"))
        notes.append(tr("默认档无法容纳当前任务，其他档位单独试算。"))
    if not api and plan_note(prices,meta["slug"]):
        notes.append(plan_note(prices,meta["slug"]))
    if in_ratio!=1 or out_ratio!=1:
        notes.append(tr("调整后每次输出 {0:,} tokens。").format(output))
        if fixed and amount+base_output:
            saved=amount+base_output-int(amount*in_ratio)-output
            notes.append(tr("截断前每次节省 {0:,} tokens（{1:.1f}%）。").format(saved,saved*100/(amount+base_output)))
    if clipped:
        notes.append(tr("* 输入已截断，未计压缩。"))
    if not rate:
        notes.append(tr("费率未配置，合计为输入与输出 token 总量，含缓存。"))
    elif api:
        if limit is not None:
            a,b,c=factors
            notes.append(tr("↑ 输入超过 {0}，整次输入 ×{1}、缓存 ×{2}、输出 ×{3}。").format(tokens(limit),a,b,c))
        notes.append(tr("未计缓存写入。"))
    else:
        notes.append(tr("按标准速度估算积分，套餐扣量以用量页为准。"))
    return rows," ".join(notes)


def initial_size(value, meta):
    limit = (meta.get("max_context_window") or 0)//1000
    if value and value % 1000 == 0 and value not in (500000,800000) and value//1000 <= limit:
        return str(value//1000)
    return ""


from datetime import datetime
from time import time, time_ns

def active_snapshot(item):
    if not isinstance(item,dict):return {}
    stamp=item.get("resetsAt")
    if type(stamp) in (int,float) and 0<stamp<=time():return {}
    return {k:v for k,v in item.items() if v is not None}


def period_snapshot(old,new):
    # Never copy a percentage onto a different reset or period. Prefer the
    # keyed Codex response unless it is incomplete and the old row is valid.
    old,new=active_snapshot(old),active_snapshot(new)
    a,b=old.get("windowDurationMins"),new.get("windowDurationMins")
    first,second=old.get("resetsAt"),new.get("resetsAt")
    name="每周" if a==b==10080 else None
    if (a and b and a!=b) or (first and second and not same_reset(name,first,second)):
        return new if valid_cache_number(new.get("usedPercent")) else old
    merged={**old,**new}
    if any(valid_cache_number(v.get("usedPercent")) and v["usedPercent"]>=100 for v in (old,new)):
        merged["usedPercent"]=100
    return merged


def keep_exhausted(windows,earlier,*,same_response=False):
    # A missing duration is not a release. A fresh reading of that duration
    # (including an explicit reset) takes precedence over an older snapshot.
    current=list(windows)
    for label,left,reset in earlier:
        if left or any(w[0]==label for w in current):continue
        if not same_response and (not reset or reset<=time()):continue
        if len(current)>=2:
            current.sort(key=lambda w:w[1])
            if not current[-1][1]:continue
            current.pop()
        current.append((label,left,reset))
    return current


def quota_window(key,item):
    used=item.get("usedPercent")
    if not valid_cache_number(used):return None
    minutes=item.get("windowDurationMins")
    label={300:"5 小时",10080:"每周",1440:"每日"}.get(minutes,
        str(minutes)+" 分钟" if minutes else ("主周期" if key=="primary" else "次周期"))
    reset=item.get("resetsAt")
    if not valid_cache_number(reset,10**11) or reset<=0:reset=None
    return (label,max(0,float(Decimal(100)-Decimal(str(used)))),reset)


def snapshot(plan,result):
    pools=result.get("rateLimitsByLimitId") or {}
    legacy=result.get("rateLimits") or {}
    # A different product may be exhausted while Codex still has capacity.
    if legacy.get("limitId") not in (None,"codex"):legacy={}
    main=pools.get("codex") or {}
    if main.get("limitId") not in (None,"codex"):main={}
    # The two views can be sparse. A null must not erase a known limit.
    q={**legacy,**{k:v for k,v in main.items() if v is not None}}
    personal=[v for row in (legacy,main) for v in [active_snapshot(row.get("individualLimit"))]
              if v and v.get("limit")!="unlimited"]
    exhausted=any(type(v.get("remainingPercent")) in (int,float) and v["remainingPercent"]<=0 for v in personal)
    plan=q.get("planType") or plan or "未知"
    windows=[]
    extra=[]
    blocked=bool(result.get("ordinaryUsageAllowed") is False or
                 any(row.get("spendControlReached") or row.get("rateLimitReachedType") for row in (legacy,main)) or
                 exhausted)
    keys=("primary","secondary")
    legacy_rows=[active_snapshot(legacy.get(key)) for key in keys]
    keyed_rows=[active_snapshot(main.get(key)) for key in keys]
    # Slots can move between response views. Match known durations before
    # merging a sparse row, keeping both restrictions when slots collide.
    omitted=[]
    for i,row in enumerate(keyed_rows):
        minutes=row.get("windowDurationMins")
        if (minutes and legacy_rows[1-i].get("windowDurationMins")==minutes
                and legacy_rows[i].get("windowDurationMins")!=minutes):
            legacy_rows.reverse()
            break
    for key,old,new in zip(keys,legacy_rows,keyed_rows):
        current=quota_window(key,period_snapshot(old,new))
        if current:windows.append(current)
        if (old.get("windowDurationMins") and new.get("windowDurationMins")
                and old["windowDurationMins"]!=new["windowDurationMins"]):
            displaced=quota_window(key,old)
            if displaced:omitted.append(displaced)
    windows=keep_exhausted(windows,omitted,same_response=True)
    credits=q.get("credits") or {}
    balance="不限" if credits.get("unlimited") else credits.get("balance")
    if balance is None and credits.get("hasCredits") is False:
        balance="0"
    if balance is not None:
        extra.append("额外积分 "+str(balance))
    resets=result.get("rateLimitResetCredits") or {}
    if resets.get("availableCount") is not None:
        extra.append("重置余额 "+str(resets["availableCount"])+" 次")
    if blocked:
        extra.append("存在使用限制")
    if personal:
        extra.append("个人预算另计，请核对用量页")
    if any(key!="codex" for key in pools):
        extra.append("其他额度池另计")
    return dict(plan=str(plan),windows=windows,extra="  ·  ".join(extra),blocked=blocked,at=time())


def cache_file():
    return codex_home()/"cache"/"context-window"/"summary-v5.sqlite3"


# With an external login store, no file metadata can bind two independent
# launches to the same account. Keep the fast path within this process only.
_SESSION_MARKER=time_ns()


def cache_identity():
    # Use file metadata only. Include the home even if the login is managed externally.
    import hashlib
    home=codex_home()
    try:
        meta=(home/"auth.json").stat()
        marker=(str(home),meta.st_ino,meta.st_mtime_ns,meta.st_size)
    except OSError:
        marker=(str(home),"session",_SESSION_MARKER)
    return hashlib.sha256(repr(marker).encode("utf-8")).hexdigest()


CACHE_TTL=86400
WEEK_SECONDS=7*86400
REFRESH_INTERVAL=300
RETRY_DELAYS=(60,120,300)


def calibration_valid(state):
    stamp=state.get("history_at",state["at"])
    if (not state.get("history") or state["blocked"] or len(state["windows"])!=1
            or not valid_cache_number(stamp) or not 0<=time()-stamp<CACHE_TTL or quota_expired(state)):
        return False
    name,_,reset=state["windows"][0]
    origin=state["history"].get("cycle_reset")
    return origin is None or (origin>time() and same_reset(name,origin,reset))


def verified_pro_plan(state):
    return (bool(state.get("scope")) and not uncertain(state) and not state.get("local_only")
            and not state.get("changed_login") and plan_key(state["plan"]) in PRO_USAGE)


def pro_week_reset(state):
    if (not state or not verified_pro_plan(state) or state["blocked"]
            or len(state["windows"])!=1 or quota_expired(state)):
        return None
    name,left,reset=state["windows"][0]
    if name=="每周" and left>0 and reset and 0<reset-time()<=WEEK_SECONDS:
        return reset


def same_reset(name,first,second):
    # Weekly counters can differ by one second across simultaneous replies.
    # Always compare to the original observation, never walk a moving tolerance.
    return first==second or bool(name=="每周" and valid_cache_number(first) and valid_cache_number(second)
                                 and first>0 and second>0 and abs(first-second)<=1)


def quota_reference(state):
    """An earlier weekly baseline bound to this account, plan and live cycle."""
    reset=pro_week_reset(state)
    ref=state.get("quota_reference") if reset else None
    if (ref and ref["target_plan"]==state["plan"] and ref["target_reset"]>time()
            and same_reset("每周",ref["target_reset"],reset)
            and ref["source_plan"] in PRO_USAGE and 0<=time()-ref["at"]<WEEK_SECONDS
            and ref["at"]<ref["source_reset"]<reset-1
            and ref["at"]<reset-WEEK_SECONDS and not calibration_valid(state)):
        return ref


def quota_reference_label(state,ref):
    if ref["source_plan"]==plan_key(state["plan"]):
        return "上期校准参考 · 低可信"
    return "套餐换算 · 低可信"


def quota_per_point(state,prices):
    """Standard-speed, plan-adjusted usage represented by one percent."""
    if not state or uncertain(state) or state.get("local_only") or state.get("changed_login"):
        return None
    if calibration_valid(state):
        basis=state["history"]
        return Fraction(basis["price"])/Fraction(str(basis["span"]))/Fraction(included(prices,basis["model"],state))
    if ref:=quota_reference(state):
        basis=ref["history"]
        previous=ref["source_plan"]
        scale=Fraction(PRO_USAGE[plan_key(state["plan"])],PRO_USAGE[previous])
        unit=Fraction(included(prices,basis["model"],{"plan":previous}))
        return Fraction(basis["price"])*scale/(basis["span"]*unit)


def expire_quota(state):
    if state.get("history") and not calibration_valid(state):
        state["history"]=None
    if not quota_reference(state):
        state.pop("quota_reference",None)
    if quota_expired(state):
        # A short reset invalidates positive estimates but cannot release
        # another exhausted period with a known, later reset.
        keep=[]
        if 0<=time()-state["at"]<CACHE_TTL:
            keep=keep_exhausted([],state["windows"])
        state.update(windows=keep,history=None,blocked=False,extra="")


def cached_quota(state):
    return state.get("cached") or time()-state["at"]>=REFRESH_INTERVAL



def _samples_fresh(state):
    stamp=state.get("samples_at",state["at"])
    return valid_cache_number(stamp) and 0<=time()-stamp<CACHE_TTL


def _has_samples(state):
    return any(state.get(k) for k in ("profiles","tasks","prior_profiles","prior_tasks"))


def samples_valid(state):
    return _has_samples(state) and _samples_fresh(state)


def expire_samples(state):
    if not _has_samples(state) or _samples_fresh(state):return False
    state.update(profiles={},tasks=[],prior_profiles={},prior_tasks=[],sample=None,sample_label="",old_samples=False)
    return True


def changed_login():
    state=snapshot(None,{})
    state.update(identity=cache_identity(),profiles={},history=None,changed_login=True,
                 extra="登录状态已变化，请刷新额度")
    return state


def current_identity(state):
    return not state.get("identity") or state["identity"]==cache_identity()


def valid_cache_number(value,maximum=10**15):
    return type(value) in (int,float) and 0<=value<=maximum


def cached_sample(record,calibration=False):
    model=record["model"]
    if not (model is None or isinstance(model,str) and 0<len(model)<=160):
        raise ValueError
    row={"model":model}
    for key in ("n","inp","cache","out"):
        val=record[key]
        if type(val)!=int or not valid_cache_number(val):raise ValueError
        row[key]=val
    if row["n"]<=0 or row["cache"]>row["inp"] or not row["inp"]+row["out"]:raise ValueError
    if calibration:
        if not model or not valid_cache_number(record["span"],100) or not record["span"]:raise ValueError
        token=str(record["price"])
        if len(token)>180:raise ValueError
        if "/" in token:
            n,d=token.split("/")
            if not n.isdigit() or not d.isdigit() or not int(d):raise ValueError
            price=Fraction(int(n),int(d))
        else:
            amount=Decimal(token)
            if not amount.is_finite() or not Decimal("1e-18")<=amount<=10**15:raise ValueError
            price=Fraction(amount)
        if not Fraction(1,10**18)<=price<=10**15:raise ValueError
        row.update(span=record["span"],price=price)
        if "cycle_reset" in record:
            if not valid_cache_number(record["cycle_reset"],10**11):raise ValueError
            row["cycle_reset"]=record["cycle_reset"]
        if "end_level" in record:
            if type(record["end_level"])!=int or not 0<=record["end_level"]<=100:raise ValueError
            row["end_level"]=record["end_level"]
        if "scatter" in record:
            val=record["scatter"]
            if type(val)!=int or not 0<=val<=10000:raise ValueError
            row["scatter"]=val
        if "checks" in record:
            results=[]
            if not isinstance(record["checks"],list) or len(record["checks"])>128:raise ValueError
            for name,window,count,factor,spread in record["checks"]:
                if not isinstance(name,str) or not 0<len(name)<=160:raise ValueError
                if not all(type(k)==int for k in (window,count,factor,spread)):raise ValueError
                if not (0<window<=10**12 and 0<=count<=20 and 8500<=factor<=11500 and 0<=spread<=10000):raise ValueError
                results.append([name,window,count,factor,spread])
            row["checks"]=results
        if "diagnostics" in record:
            data=record["diagnostics"]
            if not isinstance(data,list) or len(data)>128:raise ValueError
            validated=[]
            for name,w,err,drift in data:
                if not isinstance(name,str) or not 0<len(name)<=160:raise ValueError
                if not all(type(k)==int for k in (w,err,drift)):raise ValueError
                if not (0<w<=10**12 and 0<=err<=10**30 and -100<=drift<=10**30):raise ValueError
                validated.append([name,w,err,drift])
            row["diagnostics"]=validated
    else:
        w=record["window"]
        if w is not None and (type(w)!=int or not 0<w<=10**12):raise ValueError
        row.update(window=w,occupancy=f"{number(record['occupancy'],'',100,2):.2f}")
        if "weighted" in record:
            inp,cache,out=record["weighted"]
            if not all(type(x)==int and valid_cache_number(x) for x in (inp,cache,out)):raise ValueError
            if cache>inp:raise ValueError
            row["weighted"]=[inp,cache,out]
            if "reasoning" in record:
                reason=record["reasoning"]
                if type(reason)!=int or not 0<=reason<=out:raise ValueError
                row["reasoning"]=reason
        if "effort" in record:
            effort=effort_id(record["effort"])
            if not model or not effort:raise ValueError
            row["effort"]=effort
        if "period" in record:
            period=record["period"]
            n=record.get("week_n")
            if type(period)!=int or period not in (0,7,30) or type(n)!=int or not 0<=n<=row["n"]:raise ValueError
            row.update(period=period,week_n=n)
        if "last" in record:
            if not valid_cache_number(record["last"]):raise ValueError
            row["last"]=record["last"]
    return row


def read_cache(*,include_empty=False,connection=None):
    # Readers never create a database. A writer reads its own locked snapshot
    # through the same connection before deciding which observation can win.
    try:
        if connection is None:
            path=cache_file()
            if not path.is_file():return
            db=sqlite3.connect(read_only_uri(path),uri=True,timeout=.15)
            try:return read_cache(include_empty=include_empty,connection=db)
            finally:db.close()
        row=connection.execute("SELECT body FROM summary WHERE id=1 AND length(body)<=1048576").fetchone()
        if not row:return
        data=json.loads(row[0])
        if data["version"]!=5 or data["identity"]!=cache_identity():return
        at=data["at"]
        if not valid_cache_number(at) or at>time():return
        order=data.get("request_ns",0)
        account_order=data.get("account_ns",order)
        if any(type(n)!=int or not 0<=n<10**21 for n in (order,account_order)):return
        scope=data.get("scope")
        if scope is not None and (not isinstance(scope,str) or len(scope)!=64 or
                                  any(c not in "0123456789abcdef" for c in scope)):return
        if not valid_cache_number(data["samples_at"]):return
        if not isinstance(data["plan"],str) or len(data["plan"])>80 or type(data["blocked"])!=bool:return
        state=dict(at=at,plan=data["plan"],blocked=data["blocked"],windows=[],extra="",cached=True,
                   profiles={},history=None,identity=data["identity"],samples_at=data["samples_at"],
                   scope=scope,local_only=data.get("local_only") is True,request_ns=order,account_ns=account_order,
                   invalidated=data.get("invalidated") is True)
        if state["invalidated"]:
            state.update(blocked=False,scope=None,ambiguous=True)
            return state if include_empty else None
        for name,left,reset in data["windows"]:
            if not isinstance(name,str) or len(name)>40 or not valid_cache_number(left,100):return
            if reset is not None and not valid_cache_number(reset,10**11):return
            state["windows"].append((name,left,reset))
        if len(state["windows"])>2:return
        for row in data["profiles"]:
            item=cached_sample(row)
            if "effort" not in item:state["profiles"][item["model"],item["window"]]=item
        # Older builds read only the blended profiles, never a single effort as a default.
        extras=data.get("effort_profiles")
        if isinstance(extras,list):
            for row in extras:
                try:
                    item=cached_sample(row)
                    state["profiles"][item["model"],item["window"],item["effort"]]=item
                except (TypeError,ValueError,KeyError,AttributeError,ArithmeticError):continue
        rows=data.get("completed_v1")
        if isinstance(rows,list) and scope and not state.get("local_only"):
            now=time()
            state["tasks"]=[r for r in rows[-TASK_LIMIT:] if task_row_valid(r,now)]
        if verified_pro_plan(state):
            prior=data.get("prior_profiles")
            if isinstance(prior,list):
                profiles={}
                for row in prior:
                    try:
                        item=cached_sample(row)
                        key=(item["model"],item["window"])
                        if "effort" in item:key+=(item["effort"],)
                        profiles[key]=item
                    except (TypeError,ValueError,KeyError,AttributeError,ArithmeticError):continue
                state["prior_profiles"]=profiles
            prior=data.get("prior_tasks")
            if isinstance(prior,list):
                now=time()
                state["prior_tasks"]=[r for r in prior[-TASK_LIMIT:] if task_row_valid(r,now)]
            if ref:=data.get("weekly_reference_v1"):
                try:
                    history=cached_sample(ref["history"],True)
                    keys=("source_plan","source_reset","at","target_plan","target_reset")
                    if (history["span"]>=4 and history["n"]>=100
                            and isinstance(ref["source_plan"],str) and ref["source_plan"] in PRO_USAGE
                            and all(valid_cache_number(ref[k],10**11) for k in ("at","source_reset","target_reset"))):
                        state["quota_reference"]={k:ref[k] for k in keys}
                        state["quota_reference"]["history"]=history
                except (TypeError,ValueError,KeyError,AttributeError,ArithmeticError):
                    state.pop("quota_reference",None)
        expire_samples(state)
        state["old_samples"]=_has_samples(state) and state["samples_at"]<state["at"]
        # Keep quota and profiles across upgrades, never an older fit that
        # might have counted the same percentage band more than once.
        if data.get("history") and data.get("calibration_revision")==3:
            state["history"]=cached_sample(data["history"],True)
            state["history_at"]=data.get("history_at",at)
        expire_quota(state)
        if data.get("calibration_gap") is True:state["calibration_gap"]=True
        if not _has_samples(state) and not state["windows"] and not state["blocked"] and not include_empty:return
        return state if current_identity(state) else None
    except (OSError,sqlite3.Error,ValueError,TypeError,KeyError,AttributeError,ArithmeticError,RecursionError):
        return None


@contextmanager
def cache_transaction(path):
    import os
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    if not path.exists():
        try:os.close(os.open(path,os.O_CREAT|os.O_EXCL|os.O_RDWR,0o600))
        except FileExistsError:pass
    db=sqlite3.connect(path,timeout=3,isolation_level=None)
    try:
        # Truncation avoids renaming or deleting a file opened by another
        # process on Windows. SQLite handles locking and crash recovery.
        db.execute("PRAGMA journal_mode=TRUNCATE")
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("CREATE TABLE IF NOT EXISTS summary(id INTEGER PRIMARY KEY CHECK(id=1), serial INTEGER NOT NULL, body BLOB)")
        db.execute("INSERT OR IGNORE INTO summary(id,serial) VALUES(1,0)")
        yield db
        db.commit()
    finally:
        db.close()


def request_order():
    # Hold only a short transaction, never across a server call or log scan.
    try:
        with cache_transaction(cache_file()) as db:
            db.execute("UPDATE summary SET serial=max(serial+1,?) WHERE id=1",(time_ns(),))
            return db.execute("SELECT serial FROM summary WHERE id=1").fetchone()[0]
    except (sqlite3.Error,OSError):
        return time_ns()


def supersedes(prior,candidate):
    if not prior:return False
    a,b=prior.get("request_ns",0),candidate.get("request_ns",0)
    if (prior.get("scope"),prior.get("plan"))!=(candidate.get("scope"),candidate.get("plan")) or uncertain(prior) or uncertain(candidate):
        # A workspace read may succeed without the independent quota read.
        # Scope changes outrank timestamps from another account.
        a,b=prior.get("account_ns",a),candidate.get("account_ns",b)
    if a!=b:
        return a>b
    old=(prior["at"],bool(prior.get("invalidated")),prior["blocked"],prior.get("samples_at",0))
    new=(candidate["at"],bool(candidate.get("invalidated")),candidate["blocked"],candidate.get("samples_at",0))
    return old>new


def save_cache(state):
    if not state or state.get("changed_login") or not current_identity(state):return
    try:
        with cache_transaction(cache_file()) as db:
            previous=read_cache(include_empty=True,connection=db)
            winner=previous if supersedes(previous,state) else None
            chosen=winner or state
            if (previous and not uncertain(previous) and not uncertain(state)
                    and previous.get("scope")==state.get("scope") and previous["plan"]==state["plan"]):
                chosen["account_ns"]=max(previous.get("account_ns",0),state.get("account_ns",0))
                # Two refreshes can have started with the same stale snapshot.
                # Reconcile the winner with the other response under the lock.
                other=state if winner else previous
                if (chosen.get("scope") and not chosen.get("local_only") and chosen["windows"]
                        and not other.get("local_only") and not other.get("failed")
                        and 0<=time()-other["at"]<CACHE_TTL):
                    merged=keep_exhausted(chosen["windows"],other["windows"])
                    if merged!=chosen["windows"]:
                        chosen.update(windows=merged,history=None)
            elif winner:
                return winner
            _write_locked(chosen,db)
            return winner
    except (OSError,sqlite3.Error,TypeError,ValueError,KeyError,AttributeError,ArithmeticError):
        state["cache_error"]=True
        return None


def _write_locked(state,db):
    # Empty entries invalidate the old plan after an account change or logout.
    invalidated=any(state.get(k) for k in ("invalidated","ambiguous","signed_out","unverified"))
    data={k:state[k] for k in ("plan","at","windows","blocked")}
    data.update(version=5,request_ns=state.get("request_ns",0),account_ns=state.get("account_ns",state.get("request_ns",0)),invalidated=invalidated,
                scope=state.get("scope"),local_only=bool(state.get("local_only")),identity=state.get("identity") or cache_identity(),
                samples_at=state.get("samples_at",state["at"]),profiles=[])
    # A malformed or missing sample must not suppress a newly observed restriction.
    if not invalidated and samples_valid(state):
        if state.get("tasks") and state.get("scope") and not state.get("local_only"):
            now=time()
            data["completed_v1"]=[r for r in state["tasks"][-TASK_LIMIT:] if task_row_valid(r,now)]
        for row in state.get("profiles",{}).values():
            try:
                item=cached_sample(row)
                data.setdefault("effort_profiles" if "effort" in item else "profiles",[]).append(item)
            except (TypeError,ValueError,KeyError,AttributeError,ArithmeticError):continue
        if verified_pro_plan(state):
            if state.get("prior_tasks"):
                now=time()
                data["prior_tasks"]=[r for r in state["prior_tasks"][-TASK_LIMIT:] if task_row_valid(r,now)]
            for row in state.get("prior_profiles",{}).values():
                try:data.setdefault("prior_profiles",[]).append(cached_sample(row))
                except (TypeError,ValueError,KeyError,AttributeError,ArithmeticError):continue
    if state.get("calibration_gap") and not invalidated:data["calibration_gap"]=True
    if invalidated:data.update(plan="未知",windows=[],blocked=False,scope=None)
    if not invalidated and calibration_valid(state):
        try:
            entry=cached_sample(state["history"],True)
            entry["price"]=str(entry["price"])
            data["calibration_revision"]=3
            data["history"]=entry
            data["history_at"]=state.get("history_at",state["at"])
        except (TypeError,ValueError,KeyError,AttributeError,ArithmeticError):pass
    if not invalidated and (ref:=quota_reference(state)):
        try:
            entry=cached_sample(ref["history"],True)
            entry["price"]=str(entry["price"])
            data["weekly_reference_v1"]=dict(ref,history=entry)
        except (TypeError,ValueError,KeyError,AttributeError,ArithmeticError):pass
    body=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8")
    if len(body)>1024*1024:
        data.pop("prior_profiles",None)
        data.pop("prior_tasks",None)
        body=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8")
    if len(body)>1024*1024 and data.pop("completed_v1",None):
        body=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8")
    if len(body)>1024*1024 and data.pop("effort_profiles",None):
        body=json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode("utf-8")
    if len(body)>1024*1024:
        data["profiles"]=[]
        body=json.dumps(data,ensure_ascii=False,allow_nan=False).encode("utf-8")
    if not current_identity(data):return
    db.execute("UPDATE summary SET body=? WHERE id=1",(body,))


def quota_expired(state):
    # Refresh at five minutes. Hard expiry is the first reset or 24 hours.
    return (bool(state["windows"] or state["blocked"]) and
            (not 0<=time()-state["at"]<CACHE_TTL or
             any(t and t<=time() for _,_,t in state["windows"])))


def _newer_cache(disk,memory):
    # A delayed writer may add an exhausted period to the winning observation
    # without changing its request number or timestamp.
    return disk and (not memory or supersedes(disk,memory) or
                     (not supersedes(memory,disk) and disk["windows"]!=memory["windows"]))


def previous_limits(current):
    memory=None
    if current and current.get("identity")==cache_identity() and not current.get("changed_login"):
        memory=dict(current,cached=True,failed=False,extra="")
        expire_samples(memory)
        expire_quota(memory)
    disk=read_cache(include_empty=True)
    if _newer_cache(disk,memory):
        if current and (uncertain(current) or current.get("scope")!=disk.get("scope")
                        or current.get("identity")!=disk.get("identity")):return None
        return None if disk.get("invalidated") or not (disk.get("windows") or disk.get("blocked") or _has_samples(disk)) else disk
    if memory and any(memory.get(k) for k in ("ambiguous","unverified","signed_out","invalidated")):return None
    return memory


def uncertain(state):
    return any(state.get(k) for k in ("ambiguous","unverified","signed_out","invalidated"))


def compatible_scope(previous,fresh):
    if not previous or uncertain(previous) or uncertain(fresh):return False
    if fresh.get("identity")!=previous.get("identity") or fresh["plan"] not in ("未知",previous["plan"]):return False
    if fresh.get("scope"):return fresh["scope"]==previous.get("scope")
    # Missing attribution is acceptable only for a genuine offline fallback.
    return not previous.get("scope") or not (fresh.get("windows") or fresh.get("blocked"))


def merge_limits(fresh,previous,identity):
    result=dict(fresh,identity=identity)
    if previous and quota_expired(previous):
        previous=dict(previous)
        expire_quota(previous)
    if not result.get("scope") and previous and previous.get("scope") and (result["windows"] or result["blocked"]):
        result["unverified"]=True
    if uncertain(result):
        result.update(profiles={},tasks=[],prior_profiles={},prior_tasks=[],history=None,scope=None)
        result.pop("quota_reference",None)
        if result.get("ambiguous"):result.update(windows=[],blocked=False)
    result.setdefault("profiles",{})
    result.setdefault("samples_at",result["at"])
    result.setdefault("history",None)
    if result["history"]:result.setdefault("history_at",result["at"])
    compatible=compatible_scope(previous,result)
    live=bool(result["windows"] or result["blocked"]) and not quota_expired(result)
    if previous and not compatible and result.get("scope") and not result.get("local_only"):
        result["scope_changed"]=True
    if compatible:
        if result["plan"]=="未知":result["plan"]=previous["plan"]
        if not result.get("scope"):
            result["scope"]=previous.get("scope")
            result["local_only"]=previous.get("local_only",False)
        # A completed scan can produce only tasks, or no valid samples at all.
        # Reuse the previous batch only when the new scan was unavailable.
        if not _has_samples(result) and not result.get("samples_scanned") and samples_valid(previous):
            result.update({k:previous[k] for k in ("profiles","tasks","prior_profiles","prior_tasks") if k in previous})
            result.update(old_samples=True,samples_at=previous.get("samples_at",previous["at"]))
        if live and not quota_expired(previous):
            result["windows"]=keep_exhausted(result["windows"],previous["windows"])
        if not live and (previous["windows"] or previous["blocked"]) and not quota_expired(previous):
            for key in ("at","windows","blocked"):
                result[key]=previous[key]
            result["cached"]=True
        # Profiles, quota readings and calibration age independently. Reuse a price
        # only for the exact same account, plan, cycle and future reset.
        if (not result.get("history") and not result.get("calibration_gap") and not result["blocked"] and calibration_valid(previous)
                and result.get("scope")==previous.get("scope") and len(result["windows"])==1
                and result["plan"]==previous["plan"] and not result.get("local_only")):
            name,_,reset=previous["windows"][0]
            current,_,until=result["windows"][0]
            origin=previous["history"].get("cycle_reset",reset)
            if (origin and reset and until and name==current and same_reset(name,origin,until)
                    and min(origin,reset,until)>time()):
                level=previous["history"].get("end_level")
                if level is not None and not level<=100-result["windows"][0][1]<=level+1:
                    result["calibration_gap"]=True
                else:
                    result.update(history=dict(previous["history"],cycle_reset=origin),
                                  history_at=previous.get("history_at",previous["at"]))
        # Without live windows a local scan cannot fit a weekly reference.
        # Preserve its original age only while reusing that same valid balance.
        if (not live or not result.get("samples_scanned")) and (ref:=quota_reference(previous)):
            result.setdefault("quota_reference",ref)
    expire_samples(result)
    expire_quota(result)
    if not live and not result.get("signed_out"):
        count=(previous.get("failures",0) if compatible else 0)+1
        result.update(failed=True,failures=count,retry_at=time()+RETRY_DELAYS[min(count,len(RETRY_DELAYS))-1])
    return result


def refresh_snapshot(fetch,previous,progress=None):
    for attempt in range(2):
        started=request_order()
        identity=cache_identity()
        if previous and (previous.get("identity")!=identity or uncertain(previous)):previous=None
        def publish(partial):
            if not progress or identity!=cache_identity():return
            state=merge_limits(partial,previous,identity)
            # Another window may have completed a newer read during the scan.
            # Never publish its predecessor, even as a temporary estimate.
            latest=read_cache(include_empty=True)
            if _newer_cache(latest,previous) or (latest and latest["account_ns"]>previous.get("account_ns",0)):return
            if identity!=cache_identity():return
            state.update(pending=True,failed=False)
            progress(state)
        try:
            fresh=fetch(previous,publish) if fetch is fetch_limits else fetch()
        except Exception:
            fresh=snapshot(None,{})
        if identity!=cache_identity():
            previous=None
            continue
        result=merge_limits(fresh,previous,identity)
        # The sequence belongs to the quota observation, not to a newer
        # profile scan. Offline refreshes cannot supersede real restrictions.
        if result.get("failed") and not uncertain(result):
            result["request_ns"]=0 if result.get("scope_changed") else (previous or {}).get("request_ns",0)
        else:
            result["request_ns"]=started
        observed=bool(fresh.get("scope") and not fresh.get("local_only") and not fresh.get("scope_inherited"))
        result["account_ns"]=started if observed or uncertain(result) else (previous or {}).get("account_ns",result["request_ns"])
        winner=save_cache(result)
        if winner:
            if winner.get("invalidated") or winner.get("scope")!=result.get("scope") or winner["plan"]!=result["plan"]:
                return changed_login()
            result=winner
            result.update(superseded=True,retry_at=time()+REFRESH_INTERVAL)
        if current_identity(result):return result
        previous=None
    return changed_login()


def next_expiry(state,loading=False):
    import math
    now=time()
    deadlines=[] if loading else [state.get("retry_at",state["at"]+REFRESH_INTERVAL)]
    if _has_samples(state):deadlines.append(state.get("samples_at",state["at"])+CACHE_TTL)
    if ref:=quota_reference(state):deadlines.append(ref["at"]+WEEK_SECONDS)
    if state.get("history"):deadlines.append(state.get("history_at",state["at"])+CACHE_TTL)
    if state["windows"] or state["blocked"]:deadlines.append(state["at"]+CACHE_TTL)
    deadlines.extend(t for _,_,t in state["windows"] if t)
    return max(1,math.ceil(min(deadlines)-now)) if deadlines else None


def read_quota():
    from switch_window import configure,AccountConflict
    try:
        plan,response=configure(limits=True)
        result=snapshot(plan,response)
        result.update(scope=response.get("_scope"),signed_out=bool(response.get("_signed_out")))
        if not result["signed_out"] and not result["scope"]:
            result.update(unverified=True,extra="账号未核验，已停用历史校准和旧额度")
        return result
    except AccountConflict:
        return dict(snapshot(None,{}),ambiguous=True,extra="账号信息不一致，已清除旧额度和校准")
    except (RuntimeError,OSError,ValueError,TypeError,KeyError,AttributeError):
        return snapshot(None,{})


def fetch_limits(previous=None,publish=None):
    """Publish whichever finishes first. Only the joined result goes to disk."""
    from queue import Queue,Empty
    from threading import Thread
    queue=Queue()
    def collect(name,read):
        try:value=read()
        except Exception:value=None
        queue.put((name,value))
    for name,read in (("quota",read_quota),("events",usage_events)):
        Thread(target=collect,args=(name,read),daemon=True).start()
    first,value=queue.get()
    if first=="quota":
        state=value or snapshot(None,{})
        if publish and queue.empty() and (state["windows"] or state["blocked"] or uncertain(state)):
            publish(dict(state,scanning=True))
        _,events=queue.get()
    else:
        events=value
        if publish and queue.empty() and events and not (previous or {}).get("signed_out"):
            partial=snapshot(None,{})
            use_events(partial,previous,events)
            if _has_samples(partial):publish(partial)
        try:_,state=queue.get(timeout=16)
        except Empty:state=None
        if not state:state=snapshot(None,{})
    if events is not None:use_events(state,previous,events)
    return state


ASTRA="gpt-6.3-astra"


def weighted_values(samples):
    # Linear recency weights, from 1 to 2. Keep raw totals separately for audit.
    n=len(samples)
    weights=range(n,2*n)
    total=sum(weights)
    columns=list(zip(*samples))
    return [sum(w*v for w,v in zip(weights,column))/total for column in columns]


EFFORT_NAMES={"none":"关闭","minimal":"极低","low":"低","medium":"中","high":"高",
              "xhigh":"超高","max":"最高","ultra":"Ultra","persistent":"持续"}


def effort_id(value):
    # Keep future catalog IDs, never free-form text from a session.
    if (isinstance(value,str) and 0<len(value)<=32 and value.isascii()
        and all(ch.isalnum() or ch in "-_" for ch in value)):
        return value.lower()


def effort_options(meta,state):
    """Model-specific options. Only use observed IDs if the catalog omits the list."""
    default=effort_id(meta.get("default_reasoning_level"))
    options={}
    levels=meta.get("supported_reasoning_levels")
    if isinstance(levels,list):
        for spec in levels:
            key=effort_id(spec.get("effort") if isinstance(spec,dict) else spec)
            if key:options[key]=tr(EFFORT_NAMES.get(key,key))
    if not options:
        groups=[(state or {}).get("profiles",{})]
        if state and verified_pro_plan(state) and _samples_fresh(state):
            groups.append(state.get("prior_profiles",{}))
        for key in [default]+[row.get("effort") for profiles in groups for row in profiles.values()
                             if row["model"]==meta["slug"]]:
            if key:options[key]=tr(EFFORT_NAMES.get(key,key))
    if default in options:options[default]+=tr("（默认）")
    return {None:tr("综合均值"),**options}


PROFILE_MIN=20
PROFILE_LIMIT=1500


def usage_profiles(rows,*,asof=None):
    from collections import defaultdict,deque
    groups=defaultdict(lambda:deque(maxlen=PROFILE_LIMIT))
    for ts,slug,window,used,inp,cache,out,*detail in sorted(rows,key=lambda row:row[0]):
        if asof is not None and not 0<=ts<=asof:continue
        if (not isinstance(slug,str) or not slug or slug=="codex-auto-review" or type(window)!=int or type(used)!=int
            or not 0<used<=window or not 0<=cache<=inp or not 0<=out<window or inp+out<=0):
            continue
        effort=effort_id(detail[0]) if detail else None
        reasoning=detail[1] if len(detail)>1 else None
        # Reasoning is a subset of output, never an additional charge.
        if type(reasoning)!=int or not 0<=reasoning<=out:reasoning=None
        point=(ts,used/window,inp,cache,out,reasoning)
        for key in ((slug,window),(slug,None),(None,None)):
            groups[key].append(point)
        if effort:
            for key in ((slug,window,effort),(slug,None,effort)):
                groups[key].append(point)
    result={}
    for key,samples in groups.items():
        model,window=key[:2]
        # Decide independently for each model/window/effort. The last 1,500
        # samples are sufficient for every horizon, even on long-lived accounts.
        period=7
        if asof is not None:
            week=[r for r in samples if asof-r[0]<604800]
            if len(week)>=PROFILE_MIN:
                samples=week
            else:
                month=[r for r in samples if asof-r[0]<2592000]
                if len(month)>=PROFILE_MIN:
                    samples=month
                    period=30
                elif len(samples)>len(month):period=0
                elif len(month)>len(week):period=30
        n=len(samples)
        ts,rates,inp,cache,out,reasoning=zip(*samples)
        occ,*means=weighted_values(list(zip(rates,inp,cache,out)))
        row=dict(model=model,window=window,n=n,inp=sum(inp),
                 cache=sum(cache),out=sum(out),occupancy=f"{100*occ:.2f}",
                 weighted=[round(v*n) for v in means],last=ts[-1])
        if asof is not None:
            row["period"]=period
            row["week_n"]=len(week)
        if len(key)==3:row["effort"]=key[2]
        if None not in reasoning:
            row["reasoning"]=round(weighted_values(list(zip(reasoning)))[0]*n)
        result[key]=row
    return result


def auto_window(meta,value):
    size=value or meta.get("context_window") or meta.get("max_context_window")
    return min(size,meta.get("max_context_window") or size)


def best_profile(profiles,keys):
    candidates=[profiles[k] for k in keys if k in profiles]
    # Prefer the requested window, but don't fall back to very old
    # history if a reliable 7/30-day pooled sample is available.
    if candidates:
        good=[v for v in candidates if v["n"]>=PROFILE_MIN]
        return next((v for v in good if v.get("period",7)),good[0] if good else candidates[0])


def select_profile(state,meta,window,effort=None):
    if state is None:return
    slug=meta["slug"]
    actual=window*(meta.get("effective_context_window_percent") or 100)//100
    profiles=state.get("profiles",{})
    # Preserve the existing mixed average. Do not borrow effort from another model.
    prior=state.get("prior_profiles",{}) if verified_pro_plan(state) and _samples_fresh(state) else {}
    by_effort=[(slug,actual,effort),(slug,None,effort)] if effort else []
    same=[(slug,actual),(slug,None)]
    cross=[(ASTRA,actual),(ASTRA,None),(None,None)]
    # Prefer the requested model and effort, even when its previous Pro tier
    # has the only usable sample. Keep records from different tiers apart.
    choices=[]
    for keys in (by_effort,same,cross):
        if sample:=best_profile(profiles,keys):choices.append(sample)
        if sample:=best_profile(prior,keys):choices.append(dict(sample,prior_plan=True))
    sample=next((x for x in choices if x["n"]>=PROFILE_MIN),choices[0] if choices else None)
    state["effort"]=effort
    state["sample"]=sample
    state["sample_label"]=""
    if sample:
        name=(sample["model"] or tr("本机综合")).removeprefix("gpt-").replace("-"," ").title()
        if sample["window"]:name+=" "+tokens(window)
        else:name+=tr(" 跨档推算") if sample["model"] else ""
        if sample["model"]!=slug:name=tr("参考 ")+name
        if sample["n"]<PROFILE_MIN:name+=tr(" 小样本")
        if effort:name+=" "+(tr(EFFORT_NAMES.get(effort,effort)) if sample.get("effort")==effort else tr("综合参考"))
        state["sample_label"]=name


def effort_tag(effort,source):
    if source==tr("实测"):source=tr("7天")
    if not effort:return tr("均值·")+source
    label=EFFORT_NAMES.get(effort,effort[:4])
    if effort=="minimal":return tr("极低·{0}").format(source)
    if effort=="persistent":return tr("持续·{0}").format(source)
    if effort=="xhigh":return tr("超高·{0}").format(source)
    return tr(label)+"·"+source


def effort_summary(state,prices,manual=False):
    """Historical averages for the chosen model. Compare credit costs over like windows."""
    if state is None:return tr("读取用量中…"),tr("仅用于试算")
    sample=reference(state)
    effort=state.get("effort")
    if not sample:return tr("暂无历史样本"),tr("使用示例参数")
    out=sample.get("weighted",[0,0,sample["out"]])[2]
    n=sample["n"]
    line=tr("平均输出 {0:,.0f}").format(out/n)
    if "reasoning" in sample:line+=tr(" · 含推理 {0:,.0f}").format(sample['reasoning']/n)
    else:line+=tr(" · 推理明细未知")
    if effort and sample.get("effort")!=effort:
        count=(state.get("profiles",{}).get((sample["model"],None,effort)) or {}).get("n",0)
        return line,(tr("该强度仅 {0} 次，参考均值").format(count) if count else tr("该强度无样本，参考均值"))
    if manual:return line,tr("已手填总输出，须含推理")
    if n<PROFILE_MIN:return line,tr("仅 {0} 次请求，样本较少").format(n)
    if not effort:return line,tr("按请求时间加权")
    # Actual per-request credit means, including different input sizes and cache hits.
    profiles=state.get("prior_profiles",{}) if sample.get("prior_plan") else state["profiles"]
    base=profiles.get((sample["model"],sample["window"]))
    rates=rule(prices,sample["model"],False)[0]
    if base and rates and base.get("weighted"):
        def price(row):
            a,b,c=row["weighted"]
            return ((a-b)*rates[0]+b*rates[1]+c*rates[2])/row["n"]
        if price(base):
            delta=100*(price(sample)/price(base)-1)
            if abs(delta)<Decimal("0.05"):return line,tr("样本积分与综合均值相近")
            return line,tr("样本积分较均值 {0:+.1f}%").format(delta)
    return line,tr("同强度样本加权")


def sample_period(state):
    sample=reference(state) or {}
    period=sample.get("period",7)
    text={7:tr("近 7 天"),30:tr("近 30 天"),0:tr("历史参考")}[period]
    if sample.get("prior_plan"):text+=tr(" · 原套餐样本")
    if state.get("old_samples"):return tr("上次样本 · ")+text
    if state.get("local_only"):return tr("本机记录 · ")+text
    return text


def profile_info(local,slug):
    if local is None:return "…",tr("正在读取用量记录")
    sample=reference(local)
    if not sample:return tr("示例"),tr("暂无样本，使用 50% 示例占用率")
    if local.get("effort") and not sample.get("effort"):tag=tr("缺样")
    elif sample["model"]!=slug:tag=tr("参考")
    elif sample.get("prior_plan"):tag=tr("原套餐")
    elif sample["n"]<PROFILE_MIN:tag=tr("少量")
    elif sample.get("period")==30:tag=tr("30天")
    elif sample.get("period")==0:tag=tr("历史")
    elif not sample["window"]:tag=tr("跨档")
    else:tag=tr("实测")
    prefix=sample_period(local)
    hint=tr("{0}  ·  {1} {2:,} 次  ·  平均占用 {3}%").format(local['sample_label'],prefix,sample['n'],sample['occupancy'])
    if sample.get("period",7)!=7:
        hint+=tr("  ·  近 7 天仅 {0} 次").format(sample['week_n'])
    return tag,hint


def reference(state):
    return (state or {}).get("sample")


def typical_task(state):
    sample=reference(state)
    if not sample:return ["50","0","2"]
    return [sample["occupancy"],*mean_task(state)[1:3]]


class TrialInputs:
    """Keep only explicit edits. Unedited fields always read the current sample."""
    def __init__(self):
        self.fixed=False
        self.edits={}

    def edit(self,index,value):
        key="input_k" if index==0 and self.fixed else index
        self.edits[key]=value

    def reset_details(self):
        for i in (1,2,5,6):
            self.edits.pop(i,None)

    def values(self,state,meta,window):
        occ,cache,out=typical_task(state)
        if self.fixed:
            eff=meta.get("effective_context_window_percent") or 100
            default=mean_task(state)[0] if reference(state) else f"{window*eff/200000:.3f}"
            amount=self.edits.get("input_k",default)
        else:
            amount=self.edits.get(0,occ)
        return {0:amount,1:self.edits.get(1,cache),2:self.edits.get(2,out),
                5:self.edits.get(5,"0"),6:self.edits.get(6,"0")}


def matches_typical(state,values):
    # Comparing values never normalizes the user's text or clears edits.
    try:
        return len(values)>=3 and all(number(v,"",10**9,places)==Decimal(default)
            for v,default,places in zip(values,typical_task(state),(2,2,3)))
    except ValueError:
        return False


def _enough_calls(sample):
    return sample is not None and sample["n"]>=PROFILE_MIN


def _sparse_notice():
    return tr("请求记录不足 {0} 次，不自动推算剩余请求。可手动填写试算参数。").format(PROFILE_MIN)


def _manual_baseline(state,readings):
    # Ignore a leftover secondary baseline when only one period is active.
    periods=(state or {}).get("windows")
    return any(v.strip() for v in (readings[:len(periods)] if periods else readings))


def _sparse_trial(meta,state,fixed,fields,window):
    """Calibration prices the quota, but does not supply a typical workload."""
    size=auto_window(meta,window)
    sample=reference(state)
    if "sample" not in state:
        # Non-UI callers may pass an unselected snapshot.
        local=dict(state)
        select_profile(local,meta,size,state.get("effort"))
        sample=reference(local)
    if _enough_calls(sample):return False
    # Switching input modes or editing the batch count alone is not a workload
    # edit. Compare the validated numbers with the same defaults the UI supplied.
    trial=TrialInputs()
    trial.fixed=fixed
    defaults=trial.values(state,meta,size)
    return all(Decimal(fields[i])==Decimal(value) for i,value in defaults.items() if i<len(fields))


def source_text(state,fixed,values):
    if state is None:
        return tr("临时示例  ·  正在读取近 7 天记录…") if not fixed and matches_typical(state,values) else tr("正在读取近 7 天记录…")
    sample=reference(state)
    try:
        savings=any(number(v,tr("节省率"),100,2) for v in values[5:7])
    except ValueError:
        savings=True
    actual=not fixed and not savings and matches_typical(state,values)
    if not sample:
        return tr("暂无有效记录  ·  示例占用 50%") if actual else tr("暂无有效记录  ·  手动试算")
    tag=tr("加权占用") if actual else tr("自定义  ·  加权均值")
    return tr("{0} {1}%  ·  {2}  ·  {3} {4:,} 次").format(tag,sample['occupancy'],state['sample_label'],sample_period(state),sample['n'])



def summary(state):
    if state is None:
        return tr("正在读取当前套餐…")
    title=plan_caption(state)+"   ·   "+datetime.fromtimestamp(state["at"]).strftime(tr("%H:%M 更新"))
    lines=[title]
    for label,left,reset in state["windows"]:
        when=datetime.fromtimestamp(reset).strftime("%m-%d %H:%M") if reset else tr("未知")
        if reset and reset<=time():
            lines.append(period_label(label)+tr("已到重置时间，请刷新"))
        else:
            lines.append(tr("{0}剩 {1:g}%  ·  {2} 重置").format(period_label(label),left,when))
    if quota_expired(state):
        lines.append(tr("快照已过期，请刷新"))
    elif cached_quota(state):lines.append(tr("缓存额度"))
    if not state["windows"]:
        lines.append(tr("未获取周期，可手填一个周期试算"))
    if state["extra"]:
        lines.append(_extra_label(state["extra"]))
    h=state.get("history")
    if h and calibration_valid(state) and (state["windows"][0][2] or 0)>time():
        if state["windows"][0][1] and not any(_enough_calls(v) for name in ("profiles","prior_profiles")
                                               for v in state.get(name,{}).values()):
            return chr(10).join([*lines,_sparse_notice()])
        k=state["windows"][0][1]/h["span"]
        lines.append(tr("{0} · 近 {1} 个百分点 / {2:,} 次").format(tr("多模型") if h["model"]=="mixed" else h["model"],h["span"],h["n"]))
        lines.append(tr("按历史约剩 {0} tokens · {1:,} 次").format(short_tokens((h["inp"]+h["out"])*k),int(h["n"]*k)))
        lines.append(tr("含缓存读取 {0} · 输出 {1}").format(short_tokens(h["cache"]*k),short_tokens(h["out"]*k)))
    return chr(10).join(lines)


def calibration_price(meta,prices,fixed,fields):
    ref={}
    if not rule(prices,meta["slug"],False)[0]:return Decimal(0)
    try:
        # A truncated request cannot serve as a calibration for a full task.
        estimate(meta,prices,False,fixed,fields[:3]+["1","","0","0"],ref,reference_only=True)
    except (ValueError,ArithmeticError):
        return Decimal(0)
    return ref.get(0,Decimal(0))


def display_decimal(value):
    return Decimal(value.numerator)/Decimal(value.denominator)


def budget(meta,prices,fixed,fields,state,readings,anchor=None,*,window=None):
    if not rule(prices,meta["slug"],False)[0]:
        raise ValueError(tr("当前模型缺少积分单价，无法按积分权重估算套餐用量。"))
    values={}
    data,_=estimate(meta,prices,False,fixed,fields,values,window=window)
    baseline=calibration_price(meta,prices,fixed,fields)
    cycles=state["windows"] if state else []
    manual=bool(state and not cycles and len(readings)==2 and readings[1].strip())
    if manual:
        cycles=[(tr("手填"),number(readings[1],tr("手填剩余"),100,2),None)]
    # Store percentage per unit of cost as an exact fraction. The default row
    # is only a display reference, never an intermediate rounded denominator.
    calibrated=[]
    for (label,left,reset),val in zip(cycles,readings):
        if val.strip():
            pct=number(val,period_label(label)+tr("基线占比"),100,4,Decimal("0.0001"))
            basis=anchor if anchor is not None else baseline
            if basis:calibrated.append((label,Fraction(str(left)),Fraction(pct)/Fraction(basis)))
    auto=False
    per_point=quota_per_point(state,prices)
    prior=quota_reference(state)
    if not _manual_baseline(state,readings) and per_point and len(cycles)==1:
        unit=1/(per_point*Fraction(included(prices,meta["slug"],state)))
        calibrated.append((cycles[0][0],Fraction(str(cycles[0][1])),unit))
        auto=True
    ready=bool(cycles) and len(calibrated)==len(cycles)
    stale=state and quota_expired(state)
    exhausted=next((label for label,left,_ in cycles if left==0),None)
    rows=[]
    count=int(number(fields[3],tr("请求数"),100000,lower=1))
    selected=trial_index(meta,fields,window)-1
    selected_size=window or meta["context_window"]
    factors={}
    predicted=None
    effort=(reference(state) or {}).get("effort")
    sparse=auto and _sparse_trial(meta,state,fixed,fields,window)
    if sparse:ready=False
    if auto and not sparse and not fixed and matches_typical(state,fields) and not any(Decimal(v) for v in fields[5:7]):
        custom=int(Decimal(fields[4]))*1000 if fields[4].strip() else None
        factors={i:forecast_factor(state,meta,size,effort)
                 for i,size in enumerate(trial_sizes(meta,custom,window))}
    for i,row in enumerate(data):
        if i not in values:
            rows.append(row)
            continue
        if "*" in row[1]:
            rows.append((row[0],tr("容量不足"),"—",tr("需扩窗")))
            continue
        price=Fraction(values[i])*factors.get(i,1)
        reference_price=Fraction(baseline)*factors.get(0,1) if baseline else None
        ratio=f"{display_decimal(price/reference_price):.3f}×" if reference_price else "—"
        need=remaining="—"
        if ready and not stale and values[i]:
            caps=[(left/(price*unit),label,price*unit*count) for label,left,unit in calibrated]
            capacity,label,amount=min(caps,key=lambda v:v[0])
            n=int(capacity)
            if i==selected and factors:predicted=n
            need=f"{display_decimal(amount):.3f}%"
            if len(caps)>1:
                need=period_label(label.replace("5 小时","5h").replace("每周","周"))+need
            remaining=(tr("不足 ") if 0<n<count else "")+tr("{0:,} 次").format(n)
        if not stale and exhausted:remaining=tr("0 次")
        if state and state["blocked"]:remaining=tr("受限")
        rows.append((row[0],ratio,need,remaining))
    if state and state["blocked"]:
        note=tr("存在额度限制，请在用量页核对。")
    elif stale:
        note=tr("快照已过期，请刷新。")
    elif exhausted:
        note=tr("{0}额度已用尽，其他周期余额不能单独使用。").format(period_label(exhausted))
    elif manual and ready:
        note=tr("手填单周期估算，其他周期或限制可能更早生效。")
    elif sparse:
        note=_sparse_notice()
    elif not ready:
        note=(tr("已读取余额，正在核对本机用量…") if state and state.get("scanning")
              else tr("近期连续样本不足，可手动校准。") if state and state.get("calibration_gap")
              else tr("基线占比＝实测扣减百分点 ÷ 同类请求数。"))
        if any(v.strip() for v in readings) and not (baseline if anchor is None else anchor):
            note=tr("请让默认档容纳完整任务，再清除并重新校准。")
    elif auto:
        basis=tr("按相同输入量") if fixed else tr("按 {0}% 占用率").format(fields[0])
        note=tr("{0}对比各档。").format(basis) + (tr("短样本，低可信。") if (state.get("history") or {}).get("span",4)<4 else "")
        if rows[0][2].endswith("%"):
            batch=tr("单次") if count==1 else tr("本批 {0:,} 次").format(count)
            note+=tr("默认档{0}约占额度 {1}。").format(batch,rows[0][2])
    elif anchor and any(v.strip() for v in readings):
        note=tr("已锁定校准时的单次用量。修改右侧试算不会改变总览。")
    else:
        note=tr("按最先耗尽的周期计算，未合并额外积分和重置。")
    if auto and predicted and not (stale or exhausted or state["blocked"]):
        stats=request_stats(state,meta,selected_size,reference(state),state.get("effort"))
        note+="\n"+tokens(selected_size)+" "+range_text(predicted,stats)
    elif auto and ready and prior:
        note+="\n"+tr(quota_reference_label(state,prior))
    if not baseline:
        note=tr("默认档无完整基准，各档单独试算。")+note
    if any("*" in row[1] for row in data):
        note+=tr(" 容量不足的档位不计完整任务次数。")
    return rows,note


BASE_MODEL=ASTRA
BASE_LABEL=BASE_MODEL.removeprefix("gpt-").replace("-"," ").title()+" = 1×"

def capacity_label(meta,task):
    default=meta.get("context_window")
    limit=meta.get("max_context_window")
    pct=meta.get("effective_context_window_percent")
    if not (pct and default and limit):
        return "未知"
    if task>limit*pct//100:
        return "超上限"
    if task<=default*pct//100:
        return "默认"
    for size in (500000,800000,limit):
        if size<=limit and task<=size*pct//100:
            return "↑ "+tokens(size)
    return "超上限"


def allowance_factor(prices,slug,state):
    # Offline ratios use only credit prices until the plan can be established.
    return included(prices,slug,state or {"plan":"unknown"})


def comparison_task(meta,maximum,fixed,fields,window):
    amount,cache,output,count,custom,save_in,save_out=fields

    cached=number(cache,tr("缓存命中率"),100,2)/100
    out=int(number(output,tr("输出量（K）"),maximum//1000,3)*1000)
    if fixed:
        inp=int(number(amount,tr("输入量（K）"),maximum//1000,3)*1000)
    else:
        usable=window*(meta.get("effective_context_window_percent") or 100)//100
        if usable<out:raise ValueError(tr("所选对比档不足以容纳输出。"))
        inp=occupancy_input(usable,number(amount,tr("窗口占用率"),100,2),out)
    actual=int(inp*(100-number(save_in,tr("输入节省率"),100,2))/100)
    produced=int(out*(100-number(save_out,tr("输出节省率"),100,2))/100)
    task=actual+produced
    if not task:raise ValueError(tr("请填入非零的输入或输出。"))

    return actual,cached,produced


def weight(prices,slug,state,task):
    price=rule(prices,slug,False)[0]
    if not price:return None
    actual,cached,produced=task
    a,b,c=price
    cost=(actual*((1-cached)*a+cached*b)+produced*c)/1000000
    return Fraction(cost)/Fraction(allowance_factor(prices,slug,state))


def allowance_pool(meta,prices,state,readings,fixed,fields,anchor=None):
    key=meta["slug"]
    pool=None
    reason="读取额度中…" if not state else "正在读取本机用量…" if state.get("scanning") else "待校准"
    if state:
        cycles=state["windows"]
        if not cycles and len(readings)>1 and readings[1].strip():
            cycles=[(tr("手填"),number(readings[1],tr("剩余"),100,2),None)]
        inputs=readings[:len(cycles)]
        if state["blocked"]:
            reason="存在限制"
        elif quota_expired(state):
            reason="请刷新额度"
        elif any(left==0 for _,left,_ in cycles):
            pool,reason=Fraction(0),"周期额度已用尽"
        elif cycles and len(inputs)==len(cycles) and all(v.strip() for v in inputs):
            # A hand-entered baseline refers to the selected model's default scenario.
            reference_cost=anchor if anchor is not None else calibration_price(meta,prices,fixed,fields)
            if reference_cost:
                units=min(Fraction(str(left))/Fraction(number(v,tr("基线"),100,4,Decimal("0.0001")))
                          for (_,left,_),v in zip(cycles,inputs))
                pool=units*Fraction(reference_cost)/Fraction(allowance_factor(prices,key,state))
                reason="手动校准"
        elif any(v.strip() for v in inputs):
            reason="请补齐周期基线"
        elif len(cycles)==1 and (per_point:=quota_per_point(state,prices)):
            pool=Fraction(str(cycles[0][1]))*per_point
            if ref:=quota_reference(state):
                reason=quota_reference_label(state,ref)
            else:
                span=state["history"]["span"]
                reason=f'{span} 个百分点 · 低可信' if span<4 else "历史校准"
    return pool,reason


def model_row(meta,prices,state,workload,benchmark,pool):
    # Same input mix for every multiplier. Each forecast uses its own workload.
    slug=meta["slug"]
    task=workload[0]+workload[2]
    need=capacity_label(meta,task)
    cost=weight(prices,slug,state,workload)
    base=weight(prices,BASE_MODEL,state,benchmark)
    same_task=weight(prices,slug,state,benchmark)
    multiple=uses=balance="—"
    if same_task and base:
        ratio=display_decimal(base/same_task)
        multiple=f"{ratio:.2f}×" if ratio>=Decimal(".01") else "<0.01×"
    if cost and pool is not None and need not in ("超上限","未知"):
        n=int(pool/cost)
        uses=f"{n:,}" if n<1000000 else f"{n/1000000:.1f}M"
        balance=short_tokens(n*task)
    return multiple,uses,balance,tr(need)


def sustained_shift(values,block):
    """Require two consecutive shifts against an older, disjoint baseline."""
    if len(values)<4*block:return 0
    base=sum(values[:-2*block])/(len(values)-2*block)
    if not base:return 0
    a=sum(values[-2*block:-block])/block/base-1
    b=sum(values[-block:])/block/base-1
    return round(100*min((a,b),key=abs)) if a*b>0 and min(abs(a),abs(b))>=.2 else 0


def task_mean(batch):
    """Cost per completed turn, plus diagnostics. Input ordered by completion."""
    from collections import Counter
    from math import sqrt
    n=len(batch)
    prices=[float(x) for _,x in batch]
    groups=Counter(row[11] for row,_ in batch if len(row)==14)
    top,repeat=groups.most_common(1)[0] if groups and sum(groups.values())==n else (None,0)
    from datetime import datetime
    days=len({datetime.fromtimestamp(row[0]).date() for row,_ in batch})
    # Don't add a reserve for missing task types when the workload is
    # already homogeneous or explicitly restricted by duration.
    diverse=len({row[1]>=TASK_SECONDS for row,_ in batch})>1
    # A prolific conversation remains part of the workload. Temper its
    # influence gradually, only above a majority share.
    weights=[i*(1-.25*(repeat/n-.5) if diverse and n>=10 and repeat>n/2 and row[11]==top else 1)
             for i,(row,_) in enumerate(batch,n)]
    avg=sum(w*x for w,x in zip(weights,prices))/sum(weights)
    drift=sustained_shift(prices,5)
    correction=0
    # Treat a regime change as uncertainty, not a second recency weight.
    # Small, concentrated samples may omit expensive turns. Scale the reserve
    # by measured dispersion; phase it out as independent evidence accumulates.
    if diverse and repeat>n/2 and 10<=n<30 and avg:
        se=sqrt(sum((v-avg)**2 for v in prices)/(n*(n-1)))/avg
        correction+=min(.10,se/2)*(30-n)/20
    return avg*(1+correction),repeat,days,drift


def mix_change(rows):
    """Flag a major change in task type, without assuming it will persist."""
    if len(rows)<20:return ""
    result=[]
    for name,flag in ((tr("含子代理"),lambda r:r[9]>0),(tr("长任务"),lambda r:r[1]>=TASK_SECONDS)):
        recent=sum(map(flag,rows[-10:]))/10
        prev=sum(map(flag,rows[:-10]))/(len(rows)-10)
        if abs(recent-prev)>=.25:result.append(tr("{0}占比 {1:.0%}→{2:.0%}").format(name,prev,recent))
    return tr("，").join(result)


def task_stats(batch,pool,reference,scatter):
    n=len(batch)
    if n<TASK_MIN:return dict(value="—",samples=n)
    mean,top,days,change=task_mean(batch)
    # Same conversion as production for every historical origin. Withhold
    # overlapping turns until the last linked child has also finished.
    errors=[]
    if top and not reference:
        ordered=sorted(batch,key=lambda x:x[0][12])
        for end in range(n,max(14,n-60),-5):
            start=ordered[end-5][0][12]
            train=[v for v in batch if v[0][13]<start]
            if len(train)<10:continue
            prior=task_mean(train)[0]
            actual=sum(float(x) for _,x in ordered[end-5:end])/5
            errors.append(abs(actual/prior-1))
    rows=[r for r,_ in batch]
    shift=mix_change(rows)
    reliable=(len(errors)>=4 and days>=3 and 0<top<=n/2 and not change and not reference and not shift)
    width=prediction_width(spread80(errors),scatter,2500 if reliable else 5000 if len(errors)>=3 else 7500)
    value=pool/Fraction(format(mean,".14g"))
    return dict(value=f"{int(value):,}" if value>=1 else "<1",capacity=value,samples=n,
                concentration=top,days=days,drift=change,margin=width,checks=len(errors),mix=shift,
                conversations=len({r[11] for r in rows}) if top else 0,
                error=round(100*sum(errors)/len(errors)) if errors else None,
                confidence="中" if reliable and width<=3500 else "低")


def prediction_width(spread,scatter,floor):
    # Cost variance and allowance-pool variance can occur simultaneously.
    # Empirical guidance only, not a calibrated probability interval.
    return min(10000,max(floor,round((spread**2+scatter**2)**.5)))


def task_estimate(state,prices,meta,window,effort,pool,*,balance_reference=False):
    """Replay entire completed turns against the remaining shared allowance.

    Price main inputs at the requested model, preserving each turn's cache
    mix and occupancy across windows. Keep outputs and linked work intact.
    Never scale a whole turn by a correction fit to individual requests.
    """
    missing=dict(values=("—",)*3,counts=(0,)*3,note=tr("等待额度和完整任务记录"),reference=False)
    if not state:return missing
    def unavailable(text):
        return dict(missing,note=text)
    if uncertain(state) or state.get("changed_login") or state.get("local_only") or not state.get("scope"):
        return unavailable(tr("需要核验套餐账号才能估算任务"))
    if quota_expired(state):return unavailable(tr("额度已过期，请刷新"))
    if state["blocked"]:return unavailable(tr("当前额度受限"))
    if pool==0:return dict(missing,values=("0",)*3,note=tr("当前周期额度已用尽"))
    slug=meta["slug"]
    rates=rule(prices,slug,False)[0]
    if not rates:return unavailable(tr("该模型尚无可核对的套餐费率"))
    waiting=None
    if pool is None:
        if state.get("scanning"):waiting=tr("已读取余额，正在核对本机用量…")
        elif state.get("calibration_gap"):waiting=tr("连续额度样本不足，暂无法折算剩余量")
        elif pro_week_reset(state) and state["windows"][0][1]>97:
            used=100-state["windows"][0][1]
            waiting=tr("本周已用 {0:g}% · 本周校准最早从 3% 开始").format(used)
            missing["early_week"]=True
        else:waiting=tr("等待额度校准，缺少基线时可手动校准")
    now=time()
    target=window*(meta.get("effective_context_window_percent") or 100)//100
    def available(key):
        return [r for r in state.get(key,()) if task_row_valid(r,now) and (not effort or r[4]==effort)]
    current=available("tasks") if _samples_fresh(state) else []
    prior=available("prior_tasks") if _samples_fresh(state) and verified_pro_plan(state) else []
    for candidates,from_prior_plan in ((current,False),(prior,True)):
        same=[r for r in candidates if r[2]==slug]
        exact=[r for r in same if r[3]==target]
        if len(exact)>=TASK_MIN:
            rows,basis=exact,"同模型同档"
            break
        if len(same)>=TASK_MIN:
            rows,basis=same,"跨档推算"
            break
    else:
        if effort:
            current=[r for r in current if r[2]==slug]
            prior=[r for r in prior if r[2]==slug]
        from_prior_plan=len(current)<TASK_MIN and len(prior)>len(current)
        rows=prior if from_prior_plan else current
        basis="同模型同档" if all(r[2]==slug and r[3]==target for r in rows) else (
              "跨档推算" if all(r[2]==slug for r in rows) else "跨模型参考")
        if len(rows)<TASK_MIN and not waiting:
            waiting=tr("该模型同强度任务不足 3 轮") if effort else tr("近 7 天")+tr("完整任务不足 3 轮")
    if waiting:
        # Evidence remains visible when the balance cannot yet be priced.
        # These counts are observations, never spendable capacity.
        short=sum(r[1]<TASK_SECONDS for r in rows)
        linked=sum(bool(r[9]) for r in rows)
        counts=(len(rows),short,len(rows)-short)
        return dict(missing,note=waiting,counts=counts,observations=(*counts,len(rows)-linked,linked),
                    reference=basis!="同模型同档",task_plan_reference=from_prior_plan)
    rows.sort(key=lambda r:r[0])
    amounts=[]
    unit=included(prices,slug,state)
    for row in rows:
        _,secs,_,w,_,n,a,b,c,children,extra=row[:11]
        inp=((a-b)*rates[0]+b*rates[1])*target/w
        cost=(inp+c*rates[2])/unit/1000000+Decimal(extra)/1000000000
        if cost<=0:return unavailable(tr("任务单价待核对"))
        amounts.append((row,cost))
    groups=(amounts,[r for r in amounts if r[0][1]<TASK_SECONDS],[r for r in amounts if r[0][1]>=TASK_SECONDS],
            [r for r in amounts if not r[0][9]],[r for r in amounts if r[0][9]])
    ref=basis!="同模型同档"
    scatter=(state.get("history") or {}).get("scatter",0)
    detail=[task_stats(g,pool,ref or from_prior_plan or balance_reference,scatter) for g in groups]
    mean,linked=weighted_values([(r[5]+r[9],r[9]) for r in rows])
    info=tr("近 7 天 · {0} · {1} 轮 · 均 {2:.1f} 次请求/轮").format(tr(basis),len(rows),mean)
    if linked:info+=tr("（含子代理 {0:.1f} 次）").format(linked)
    if from_prior_plan:info+=tr(" · 原套餐样本")
    if len(rows)<10:info+=tr(" · 小样本")
    return dict(values=tuple(v['value'] for v in detail[:3]),counts=tuple(map(len,groups[:3])),
                note=info,reference=ref,task_plan_reference=from_prior_plan,detail=detail)


def task_captions(report):
    n,short,long=report.get("counts",(0,0,0))
    def count(label,amount):
        if not n:return label
        return label+" · "+(tr("样本{0}").format(amount) if amount>=TASK_MIN else tr("样本少"))
    calls=report.get("request_samples",0)
    borrowed=any(report.get(k) for k in ("request_reference","request_window_reference",
                                         "request_plan_reference","request_effort_reference"))
    other=report.get("reference") or report.get("task_plan_reference")
    request=(tr("参考 {0:,} 次") if borrowed else tr("样本 {0:,} 次")).format(calls) if calls else tr("按单次消耗")
    habit=(tr("参考 {0:,} 轮") if other else tr("样本 {0:,} 轮")).format(n) if n else tr("按整轮消耗")
    return (request,habit,count(tr("<10 分"),short),count(tr("≥10 分"),long))


def task_column(report):
    val=report.get("values",("—",))[0]
    reference=any(report.get(key) for key in ("reference","task_plan_reference","balance_reference"))
    return ("≈" if reference and val not in ("—","<1","0") else "")+val


def forecast_panel(report,requests):
    """Display the same numbers in both clients; never add overlapping cases."""
    tasks=report.get("detail",[])
    req=report.get("request",{"samples":report.get("request_samples",0)})
    stats=[req]+(tasks or [{"samples":n} for n in report.get("observations",(0,)*5)])
    values=[requests]+[v.get("value","—") for v in stats[1:]]
    if not tasks and report.get("values")==("0",)*3:values[1:]=["0"]*5
    rows=[(tr("使用方式"),tr("样本"),tr("保守"),tr("常规"),tr("乐观"),tr("误差 / 组"),tr("可信度"))]
    names=(tr("请求 / 次"),tr("习惯 / 轮"),tr("短任务"),tr("长任务"),tr("无子代理"),tr("含子代理"))
    for label,val,r in zip(names,values,stats):
        n=r.get("samples",0)
        err=r.get("error")
        count=r.get("checks",0)
        sample=f"{n:,}" if n else "—"
        error="—" if err is None or not count else f"{err}% / {count}"
        lo=hi=confidence="—"
        if r.get("capacity") is not None and val not in ("—","0"):
            lower,upper=forecast_bounds(r["capacity"],r["margin"])
            lo,hi=f"{lower:,}",f"{upper:,}"
            confidence=tr(r.get("confidence","低"))
        rows.append((label,sample,lo,val,hi,error,confidence))
    if report.get("early_week"):
        return (tr("连续记录足够后自动估算，也可手动校准"),rows,
                tr("样本列是已读记录。首次校准需要连续的额度变化，例如 0% 至 3%，中间两个完整百分点合计至少 40 次请求。"))
    summary=tr("按近期使用习惯估算  ·  详情见预测范围")
    notes=[]
    if tasks:
        def amount(v):
            return v["value"]+tr(" 轮") if v["value"]!="—" else tr("样本不足")
        base=tasks[0]
        reference=any(report.get(key) for key in ("reference","task_plan_reference","balance_reference"))
        message=tr("参考") if reference else tr("可信度{0}").format(tr(base["confidence"]))
        summary=tr("无子代理 ")+amount(tasks[3])+tr("  ·  含子代理 ")+amount(tasks[4])+"  ·  "+message
        if base.get("concentration"):
            notes.append(tr("覆盖 {0} 天、{1} 个对话，单个对话最多占 {2:.0%}").format(base['days'],base['conversations'],base['concentration']/base['samples']))
        if base.get("mix"):notes.append(tr("近 10 轮")+base["mix"])
        if report.get("reference"):notes.append(tr("任务为跨档或跨模型参考"))
        if report.get("task_plan_reference"):notes.append(tr("任务参考原套餐的完整记录"))
    for obj,name in ((req,tr("请求")),(stats[1],tr("任务"))):
        change=obj.get("drift")
        if change:notes.append(name+tr("开销近期连续")+(tr("上升") if change>0 else tr("下降")))
    if report.get("short_calibration")==1:notes.append(tr("仅 1 个完整百分点，已用缺口前的独立样本核对，可信度低"))
    elif report.get("short_calibration"):notes.append(tr("校准样本不足 4 个百分点，可信度低"))
    if report.get("request_period",7)!=7:
        notes.append((tr("请求使用近 30 天") if report["request_period"]==30 else tr("请求使用历史记录"))+tr("，任务仅用近 7 天"))
    if report.get("manual"):notes.append(tr("手动校准，范围仅供参考"))
    if report.get("balance_reference"):notes.append(tr(report["balance_reference"]))
    if report.get("request_plan_reference"):notes.append(tr("请求参考原套餐的实测用量"))
    if report.get("request_effort_reference"):notes.append(tr("请求参考综合强度"))
    tip=" · ".join(notes)
    if tip:tip+=tr("。")
    return summary,rows,tip+tr("每组 100 次请求或 5 轮任务。按折算开销回测，显示平均绝对百分比误差。范围为经验估算，实际可超出。")


def task_cells(report,requests):
    values=report.get("values",("—",)*3)
    def unit(v,suffix):
        return v+" "+suffix if v!="—" else v
    return [unit(requests,tr("次"))]+[unit(v,tr("轮")) for v in values]


def overview(models,prices,state,window=None,calibrations=None,anchors=None,sources=None,efforts=None,tasks=None):
    """No selected key or trial fields. None means each model's own default."""
    def scenario(meta,effort=None):
        size=auto_window(meta,window)
        local=dict(state or {})
        select_profile(local,meta,size,effort)
        if sources is not None:
            sources[meta["slug"]]=profile_info(local if state is not None else None,meta["slug"])
        fields=typical_task(local)+["1","","0","0"]
        task=comparison_task(meta,meta.get("max_context_window") or size,False,fields,size)
        return task,fields,reference(local)
    fallback={"slug":BASE_MODEL,"context_window":272000,"max_context_window":872000,"effective_context_window_percent":95}
    try:
        benchmark=scenario(models.get(BASE_MODEL) or fallback)[0]
    except (ArithmeticError,ValueError,TypeError):
        benchmark=(129000,Decimal(0),200)
    rows={}
    manual=False
    references=0
    common,reason=allowance_pool(fallback,prices,state,("",""),False,[])
    prior=quota_reference(state)
    for slug,meta in models.items():
        if tasks is not None:tasks[slug]=dict(note=tr("当前对比档超出上限或缺少有效参数"))
        maximum=meta.get("max_context_window")
        if window and maximum and window>maximum:
            rows[slug]=("—","—","—",tr("超上限"))
            if sources is not None:
                sources[slug]=(tr("超限"),tr("选择了 {0}，该模型上限为 {1}。").format(tokens(window),tokens(maximum)))
            continue
        try:
            effort=(efforts or {}).get(slug)
            task,fields,sample=scenario(meta,effort)
            fallback=bool(effort and sample and sample.get("effort")!=effort)
            if not sample or sample["model"]!=slug or sample.get("prior_plan") or fallback:references+=1
            readings=(calibrations or {}).get(slug,("",""))
            override=_manual_baseline(state,readings)
            manual|=override
            pool=common
            if override:pool,_=allowance_pool(meta,prices,state,readings,False,fields,(anchors or {}).get(slug))
            size=auto_window(meta,window)
            if tasks is not None:
                balance_reference=bool(prior and not override)
                tasks[slug]=task_estimate(state,prices,meta,size,effort,pool,
                                          balance_reference=balance_reference)
                if balance_reference:tasks[slug]["balance_reference"]=quota_reference_label(state,prior)
                if sample:
                    if (state.get("scope") and not uncertain(state) and not state.get("local_only")
                          and not state.get("changed_login") and _samples_fresh(state)):
                        tasks[slug]["request_samples"]=sample["n"]
                    tasks[slug]["request_window_reference"]=not sample["window"]
                    tasks[slug]["request_period"]=sample.get("period",7)
                    tasks[slug]["request_reference"]=sample["model"]!=slug
                    tasks[slug]["request_plan_reference"]=sample.get("prior_plan",False)
                    tasks[slug]["request_effort_reference"]=fallback
            if not override and pool and not _enough_calls(sample):
                pool=None
                if tasks is not None:
                    tasks[slug]["note"]=tr("请求样本不足 {0} 次，暂停自动推算 · ").format(PROFILE_MIN)+tasks[slug]["note"]
            if pool:
                stats=request_stats(state,meta,size,sample,effort,override)
                if not override:pool/=Fraction(stats["factor"],10000)
            rows[slug]=model_row(meta,prices,state,task,benchmark,pool)
            if tasks is not None:
                report=tasks[slug]
                if override:
                    report["manual"]=True
                elif 0<((state or {}).get("history") or {}).get("span",0)<4:
                    report["short_calibration"]=state["history"]["span"]
                if override or report.get("short_calibration"):
                    for entry in report.get("detail",()):
                        entry.update(confidence="低",margin=max(5000,entry.get("margin",0)))
                if pool and rows[slug][1] not in ("—","0"):
                    capacity=pool/weight(prices,slug,state,task)
                    report["request"]=dict(stats,capacity=capacity,samples=(sample or {}).get("n",0))
            if sources is not None and not override and pool and rows[slug][1] not in ("—","0"):
                tag,hint=sources[slug]
                n=int(pool/weight(prices,slug,state,task))
                sources[slug]=(tag,range_text(n,stats)+"  ·  "+hint)
        except (ArithmeticError,ValueError,TypeError):
            rows[slug]=("—","—","—",tr("待核对"))
    if manual and (reason in ("待校准","历史校准") or "低可信" in reason):reason=tr("含手动校准")
    if state and state["windows"] and cached_quota(state) and not quota_expired(state) and not state["blocked"]:
        cached=tr("缓存 · 刷新失败") if state.get("failed") else tr("缓存 · 已同步") if state.get("superseded") else tr("缓存 · 更新中")
        reason=cached+"  ·  "+tr(reason) if prior else cached
    source=tr("各模型独立估算")
    if state is not None:
        if not (state.get("profiles") or state.get("prior_profiles")):source+=tr("（示例）")
        elif references:source+=tr("（{0} 款用参考样本）").format(references)
    note=tr("≈ 样本或额度参考") if tasks is not None else tr("共享额度，不能相加")
    return rows,f"{source}  ·  {note}  ·  {_calibration_label(reason)}"


def compare_models(models,key,prices,fixed,fields,state,readings,window=500000):
    """One full task for all rows. The selected row never clips the comparison."""
    if window is None:window=auto_window(models[key],None)
    maximum=max((m.get("max_context_window") or 0) for m in models.values())
    scenario=comparison_task(models[key],maximum,fixed,fields,window)
    task=scenario[0]+scenario[2]
    pool,reason=allowance_pool(models[key],prices,state,readings,fixed,fields)
    if pool and not _manual_baseline(state,readings) and _sparse_trial(models[key],state,fixed,fields,window):
        pool=None
        reason=_sparse_notice()
    rows={slug:(("—","—","—",tr("超上限")) if window and meta.get("max_context_window") and window>meta["max_context_window"]
                else model_row(meta,prices,state,scenario,scenario,pool)) for slug,meta in models.items()}
    kind=tr("按积分比") if allowance_factor(prices,ASTRA,state)==1 else tr("含套餐权益")
    legend=tr("每次 {0:,} tokens  ·  {1}  ·  {2}").format(task,kind,_calibration_label(reason))
    return rows,legend


def model_counts(models,key,prices,fixed,fields,state,readings,totals=None,*,window=None):
    rows,legend=compare_models(models,key,prices,fixed,fields,state,readings,window=window)
    if totals is not None:
        totals.update({slug:v[2] for slug,v in rows.items()})
    return {slug:v[1] for slug,v in rows.items()},legend


# A completed user turn is our observable task boundary. IDs exist only
# during the scan, never in the on-disk cache. Each counter belongs once to
# its own file and, independently of the quota calibration, to one root turn.
TASK_SECONDS=600
TASK_MIN=3
TASK_LIMIT=1500


def task_row_valid(row,now):
    # End, seconds, main model/window/effort, main calls/input/cache/output,
    # linked calls and their price in billionths of a plan-adjusted credit.
    if not isinstance(row,(tuple,list)) or len(row) not in (11,14):return False
    end,duration,model,w,effort,n,a,b,c,children,child_cost=row[:11]
    if len(row)==14:
        # Scan-local file ordinal, start and last descendant completion.
        # Never persist conversations, paths, turn IDs or account identifiers.
        cluster,start,ready=row[11:]
        if not (type(cluster)==int and 0<=cluster<10**7 and
                all(valid_cache_number(x) for x in (start,end,ready)) and
                now-604800<=start<=end<=ready<=now):return False
    return (valid_cache_number(end) and 0<=now-end<604800
            and isinstance(model,str) and 0<len(model)<=160 and model.isascii()
            and (effort is None or effort_id(effort)==effort)
            and all(type(v)==int and 0<=v<=10**18 for v in (duration,w,n,a,b,c,children,child_cost))
            and 0<w<=10**9 and duration<=604800 and 0<n<=1000000 and a>=b and a+c>0
            and children<=1000000 and bool(children)==bool(child_cost))


class UsageLog(list):
    """Request records plus a transient join of completed turns and descendants."""
    def __init__(self):
        super().__init__()
        self.groups={}
        self.incomplete=False
        self.extra_samples=[]

    def begin(self,scope,source,d,stamp):
        attr=d.get("turn_attribution") or {}
        turn=d.get("turn_id")
        root=d.get("root_turn_id") or attr.get("root_turn_id")
        if not root and source=="user":root=turn
        if not all(isinstance(k,str) and 0<len(k)<=128 for k in (turn,root)):return
        main=turn==root
        if main and (source not in (None,"user") or attr.get("turn_trigger") not in
                     (None,"composer","queue","edit_user_message")):return
        group=self.groups.setdefault((scope,root),dict(open=set(),seen=set(),plans=set(),
                       main={},sub={},start=None,end=None,bad=False,efforts=set()))
        if turn in group["seen"]:group["bad"]=True
        group["seen"].add(turn)
        group["open"].add(turn)
        if main:group["start"]=stamp
        return group,turn,main

    def finish(self,active,d,stamp):
        group,turn,main=active
        if d.get("turn_id")!=turn:return False
        group["open"].discard(turn)
        group["ready"]=max(group.get("ready",0),stamp)
        if main:
            if d["type"]!="task_complete":group["bad"]=True
            group["end"]=stamp
            duration=d.get("duration_ms")
            group["duration"]=int(duration/1000 if valid_cache_number(duration) else stamp-group["start"])
        return True

    def record(self,active,plan,model,window,effort,a,b,c):
        group,_,main=active
        group["plans"].add(plan)
        if not isinstance(model,str) or not model or (main and (type(window)!=int or window<=0)):
            group["bad"]=True
            return
        if main:group["efforts"].add(effort)
        totals=group["main" if main else "sub"].setdefault((model,window if main else None),[0,0,0,0])
        totals[0]+=1
        totals[1]+=a
        totals[2]+=b
        totals[3]+=c

    def completed(self,state,prices,now,*,prior_plan=False):
        if self.incomplete or not state.get("scope") or uncertain(state):return []
        if prior_plan and not verified_pro_plan(state):return []
        rows=[]
        for (scope,_),g in self.groups.items():
            if len(g["plans"])!=1:continue
            plan=next(iter(g["plans"]))
            if prior_plan:
                if not other_pro_tier(state,plan):continue
            elif plan!=state["plan"]:continue
            if (scope!=state["scope"] or g["open"] or g["bad"]
                or not g["start"] or not g["end"] or not now-604800<=g["start"]<=g["end"]<=now
                or len(g["main"])!=1):continue
            (model,window),counts=next(iter(g["main"].items()))
            effort=next(iter(g["efforts"])) if len(g["efforts"])==1 else None
            children=0
            extra=Decimal(0)
            for (slug,_),(n,inp,cache,out) in g["sub"].items():
                price=rule(prices,slug,False)[0]
                if not price:break
                cost=((inp-cache)*price[0]+cache*price[1]+out*price[2])/included(prices,slug,state)
                if cost<=0:break
                children+=n
                extra+=cost
            else:
                row=[g["end"],g["duration"],model,window,effort,*counts,children,round(extra*1000)]
                if "cluster" in g:row.extend((g["cluster"],g["start"],g["ready"]))
                if task_row_valid(row,now):rows.append(row)
        return sorted(rows,key=lambda r:r[0])[-TASK_LIMIT:]


def _rollout_files(root,files,start):
    """Prefer the current DB path. A prior segment must match both its DB
    thread and owner. Use a common ordinal to deduplicate cumulative counters
    without storing the thread id in profiles or the on-disk cache.
    """
    from switch_window import account_scope
    indexed=set()
    threads={}
    earlier=[]
    for index,(path,model,account,user,source,uid,updated) in enumerate(files):
        scope=account_scope(account,user)
        if not scope or not path or model=="codex-auto-review":continue
        try:
            path=session_path(path)
            if root not in path.parents or path.suffix!=".jsonl":continue
            if path in indexed:continue
            indexed.add(path)
            if uid and isinstance(uid,str):threads[uid]=(index,scope)
            if updated>=start:yield index,path,model,scope,source,None,False
            else:earlier.append((index,path,model,scope,source,uid,True))
        except (OSError,ValueError,TypeError,RuntimeError):continue
    yield from earlier
    if not threads:return
    # A resumed conversation can move the DB pointer to a new rollout.
    # Look only under sessions, never at unrelated or unknown thread files.
    try:
        for candidate in root.rglob("rollout-*.jsonl"):
            try:
                path=session_path(candidate)
                if path in indexed or root not in path.parents or path.suffix!=".jsonl":continue
                # Some filenames have a second UUID after the actual thread ID.
                # Only a matching session header can establish a segment's owner.
                with path.open("rb") as f:
                    header=json.loads(f.readline(1024*1024))
                if header.get("type")!="session_meta":continue
                meta=header.get("payload") or {}
                uid=meta.get("id")
                if not isinstance(uid,str) or uid not in threads or "-"+uid not in candidate.stem:continue
                index,scope=threads[uid]
                if account_scope(meta.get("creator_account_id"),meta.get("creator_user_id"))!=scope:continue
                indexed.add(path)
                yield index,path,None,scope,None,uid,True
            except (OSError,ValueError,RuntimeError,AttributeError,TypeError):continue
    except OSError:return


# Process-local only. Retain a bounded set of immutable counters and turn
# boundaries, never raw JSON, prompts, message text or account credentials.
_SCAN_CACHE=(None,{})
_SCAN_MARKERS=90000
_SCAN_FILES=2048
_QUOTA_FIELDS=("window_minutes","resets_at","used_percent")
_MARKER_KEYS=(b'"token_count"',b'"turn_context"',b'"session_meta"',b'"task_started"',b'"task_complete"',b'"turn_aborted"')


def _usage_markers(stream,scope,required_id):
    from switch_window import account_scope
    def identifier(value):
        return value if isinstance(value,str) and 0<len(value)<=160 else None
    def number(value):
        return value if type(value) in (int,float) else None
    def period(value):
        if isinstance(value,dict):return tuple(number(value.get(k)) for k in _QUOTA_FIELDS)
    verified=not required_id
    # Discard unrelated lines in bounded chunks, even for large attachments.
    while head:=stream.readline(256):
        if not any(k in head for k in _MARKER_KEYS):
            while head and not head.endswith(b"\n"):
                head=stream.readline(65536)
            continue
        if not head.endswith(b"\n"):head+=stream.readline()
        try:
            event=json.loads(head)
            data=event["payload"]
            if event["type"]=="session_meta":
                origin=account_scope(data.get("creator_account_id"),data.get("creator_user_id"))
                if origin and scope!=origin:break
                if required_id:
                    if origin!=scope or data.get("id")!=required_id:break
                    verified=True
                continue
            if not verified:break
            if event["type"]=="turn_context":
                yield "context",0,(identifier(data.get("model")),effort_id(data.get("effort")))
                continue
            if event["type"]!="event_msg":continue
            kind=data.get("type")
            if kind not in ("token_count","task_started","task_complete","turn_aborted"):continue
            ts=datetime.fromisoformat(event["timestamp"].replace("Z","+00:00")).timestamp()
            if kind=="task_started":
                attr=data.get("turn_attribution") or {}
                root=data.get("root_turn_id") or attr.get("root_turn_id")
                trigger=attr.get("turn_trigger")
                if trigger not in (None,"composer","queue","edit_user_message"):trigger="other"
                turn=identifier(data.get("turn_id"))
                if root and not identifier(root):turn=None
                yield kind,ts,(turn,identifier(root),trigger)
                continue
            if kind!="token_count":
                yield kind,ts,(identifier(data.get("turn_id")),number(data.get("duration_ms")))
                continue
            info=data.get("info")
            if not info:continue
            u=info.get("last_token_usage") or {}
            limits=data.get("rate_limits") or {}
            limit=limits.get("limit_id")
            if limit not in (None,"codex"):limit="other"
            yield kind,ts,(number((info.get("total_token_usage") or {}).get("total_tokens")),
                           number(info.get("model_context_window")),identifier(limits.get("plan_type")),limit,
                           number(u.get("input_tokens")),number(u.get("cached_input_tokens",0)),
                           number(u.get("output_tokens")),number(u.get("total_tokens")),
                           number(u.get("reasoning_output_tokens")),period(limits.get("primary")),
                           period(limits.get("secondary")))
        except (KeyError,TypeError,AttributeError,ValueError,OverflowError):
            yield "invalid",0,None


def _file_markers(path,scope,required_id,previous,updated,remaining):
    import os
    with path.open("rb",buffering=512*1024) as stream:
        def stamp():
            st=os.fstat(stream.fileno())
            return (st.st_dev,st.st_ino,st.st_size,st.st_mtime_ns,st.st_ctime_ns)
        key=(path,scope,required_id,stamp())
        cached=previous.get(key)
        if cached is not None:
            if len(cached)<=remaining and len(updated)<_SCAN_FILES:updated[key]=cached
            yield from cached
            return
        markers=[]
        for marker in _usage_markers(stream,scope,required_id):
            if markers is not None:
                if len(markers)<remaining:markers.append(marker)
                else:markers=None
            yield marker
        if markers is not None and stamp()==key[-1] and len(updated)<_SCAN_FILES:
            updated[key]=tuple(markers)


def usage_events():
    """Collect only attributed Codex token counters, never prompt text or account IDs."""
    home=codex_home()
    asof=time()
    start=asof-604800
    databases=sorted(home.glob("state_*.sqlite"),key=lambda f:f.stat().st_mtime,reverse=True)
    files=[]
    for db in databases:
        try:
            conn=sqlite3.connect(read_only_uri(db),uri=True,timeout=.35)
            try:
                columns={r[1] for r in conn.execute("PRAGMA table_info(threads)")}
                source="thread_source" if "thread_source" in columns else "NULL"
                uid="id" if "id" in columns else "NULL"
                files=conn.execute(f"""SELECT rollout_path,model,creator_account_id,creator_user_id,{source},{uid},updated_at
                                      FROM threads WHERE updated_at IS NOT NULL ORDER BY updated_at DESC""").fetchall()
                break
            finally:conn.close()
        except sqlite3.Error as exc:
            # A locked current index must not be replaced by an obsolete one.
            # Still allow a fallback for incompatible schemas.
            if getattr(exc,"sqlite_errorcode",0)&255 in (sqlite3.SQLITE_BUSY,sqlite3.SQLITE_LOCKED):
                raise OSError("Session index busy") from exc
    else:
        # An unreadable index is not evidence that all historical samples vanished.
        # The refresh worker treats a failed scan separately from an empty one.
        if databases:raise OSError("No readable session index")
    root=session_path(home/"sessions")
    records=UsageLog()
    global _SCAN_CACHE
    owner=(home,cache_identity())
    previous=_SCAN_CACHE[1] if _SCAN_CACHE[0]==owner else {}
    updated={}
    remaining=_SCAN_MARKERS
    # Always reapply DB ownership, current file ordinals, the rolling horizon
    # and child attribution. Only parsing an unchanged file may be skipped.
    for index,path,model,scope,source,required_id,extra in _rollout_files(root,files,start):
        try:
            effort=active=None
            counted=set()
            old_counts=set()
            previous_total=None
            for kind,ts,data in _file_markers(path,scope,required_id,previous,updated,remaining):
                if remaining:remaining-=1
                if kind=="context":
                    model,effort=data
                    continue
                if extra and kind!="token_count":continue
                if kind=="invalid":
                    if active:active[0]["bad"]=True
                    continue
                if kind=="task_started":
                    turn,root_id,trigger=data
                    active=records.begin(scope,source,dict(turn_id=turn,root_turn_id=root_id,
                                          turn_attribution={"turn_trigger":trigger}),ts)
                    if active and active[2]:active[0]["cluster"]=index
                    continue
                if kind!="token_count":
                    turn,duration=data
                    end=dict(type=kind,turn_id=turn,duration_ms=duration)
                    if active and records.finish(active,end,ts):active=None
                    continue
                total,window,plan,limit,a,b,c,used,reasoning,primary,secondary=data
                # Carry the cumulative counter across the lookback boundary.
                prev,previous_total=previous_total,total if type(total)==int and total>=0 else None
                if not 0<=ts<=asof:continue
                supplemental=extra or ts<start
                if prev is not None and type(total)==int and total==prev and a==b==c==0:continue
                if not plan or plan=="unknown" or limit not in (None,"codex"):
                    if not supplemental and active and (total not in counted or total!=prev or a or c):
                        active[0]["bad"]=True
                    continue
                if not all(type(v)==int for v in (a,b,c,total)) or min(a-b,b,c)<0 or a+c<=0:
                    if not supplemental and active and not (a==b==c==0 and total in counted):active[0]["bad"]=True
                    continue
                if used is None:used=a+c
                if supplemental:
                    if total!=prev and total not in old_counts:
                        old_counts.add(total)
                        records.extra_samples.append((ts,scope,plan,(index,total),model,window,used,a,b,c,effort,reasoning))
                    continue
                if total not in counted:
                    counted.add(total)
                    if active:records.record(active,plan,model,window,effort,a,b,c)
                limits={name:dict(zip(_QUOTA_FIELDS,row)) for name,row in
                        (("primary",primary),("secondary",secondary)) if row}
                records.append((ts,scope,plan,limit,(index,total),model,window,used,a,b,c,limits,effort,reasoning))
        except (OSError,RuntimeError):continue
    if cache_identity()==owner[1]:_SCAN_CACHE=(owner,updated)
    records.sort(key=lambda event:event[0])
    return records


def use_events(state,previous,events):
    if state.get("signed_out"):
        state["extra"]="请用 ChatGPT 账号登录后读取套餐"
        return
    if uncertain(state):return
    if not state.get("scope") and (state.get("windows") or state.get("blocked")):
        state.update(unverified=True,extra="账号未核验，已停用历史校准和旧额度")
        return
    compatible=previous and not uncertain(previous) and (not state.get("scope") or state["scope"]==previous.get("scope"))
    if compatible and not previous.get("local_only") and not previous.get("signed_out"):
        if not state.get("scope"):
            state["scope"]=previous.get("scope")
            state["scope_inherited"]=True
        if state["plan"]=="未知":state["plan"]=previous["plan"]
    if not state.get("scope"):
        # Cold offline start. A single account active since the login marker may
        # supply a labelled local profile only. Never infer a balance from it.
        try:since=(codex_home()/"auth.json").stat().st_mtime
        except OSError:return
        events=[row for row in events if row[0]>=since]
        scopes={row[1] for row in events}
        if len(scopes)!=1 or not all(scopes):
            if len(scopes)>1:state["ambiguous"]=True
            return
        if state["windows"] or state["blocked"]:return
        state.update(scope=scopes.pop(),local_only=True)
        if state["plan"]=="未知":state["plan"]=events[-1][2]
    if state["plan"] in ("未知","unknown",None):return
    try:
        state["history"]=history(state,events)
    except (ValueError,RuntimeError,KeyError,TypeError,AttributeError,ArithmeticError,OSError):
        state["history"]=None
    state["samples_at"]=time()


def spread80(errors):
    """80th percentile absolute deviation, in basis points, capped at 100%."""
    if not errors:return 0
    return min(10000,round(sorted(errors)[(4*len(errors)-1)//5]*10000))


def backtest_windows(records,history,prices,plan):
    """Replay past 100-request batches per model and effective window.
    No future batch contributes to its own training. Never assign the whole
    quota change to a single model in a mixed band.
    """
    from collections import defaultdict,deque
    from statistics import median
    groups=defaultdict(lambda:deque(maxlen=1500))
    bands=defaultdict(list)
    plan_state={"plan":plan}
    rates={}
    for ts,level,slug,window,inp,cache,out in sorted(records,key=lambda r:r[0]):
        if slug not in rates:
            values=rule(prices,slug,False)[0]
            rates[slug]=[float(v/included(prices,slug,plan_state))/1e6 for v in values] if values else None
        if not rates[slug] or not window:
            bands[level].append((None,0))
            continue
        a,b,c=rates[slug]
        cost=(inp-cache)*a+cache*b+out*c
        key=slug,window
        bands[level].append((key,cost))
        if cost>0:groups[key].append(cost)
    pool=float(history["price"]/history["span"])/float(included(prices,history["model"],plan_state))
    actual=defaultdict(list)
    unit_prices=[]
    for level in sorted(bands):
        band=bands[level]
        keys={k for k,_ in band}
        if None in keys:continue
        price=sum(v for _,v in band)
        if price<=0:continue
        unit_prices.append(price)
        if len(keys)==1 and len(band)>=20:
            actual[next(iter(keys))].append((len(unit_prices)-1,price))
    history["scatter"]=spread80([abs(x/pool-1) for x in unit_prices]) if pool else 0
    results=[]
    diagnostics=[]
    for (slug,window),costs in groups.items():
        costs=list(costs)
        ratios=[]
        for end in range(len(costs),199,-100):
            cut=end-100
            previous=costs[max(cut-1500,0):cut]
            prediction=weighted_values([(v,) for v in previous])[0]
            observed=sum(costs[cut:end])/100
            if prediction>0:ratios.append(observed/prediction)
        # Shrink toward the neutral forecast unless repeated errors agree.
        adjustment=1.0
        if len(ratios)>=6:
            # The last two complete batches are an internal holdout. Only
            # use a correction if it helps both without fitting them.
            validation,train=ratios[:2],ratios[2:]
            center=median(train)
            agreement=sum((x-1)*(center-1)>0 for x in train)
            candidate=1+max(-.10,min(.10,(center-1)/3))
            if (agreement*3>=len(train)*2 and
                    all(abs(x/candidate-1)<abs(x-1) for x in validation)):
                adjustment=candidate
        # A local quota conversion needs exclusive evidence. When all
        # complete bands are this window the shared pool already uses it.
        exclusive=actual[slug,window]
        if len(exclusive)>=4 and exclusive[-2][0]-(len(exclusive)-2)>=3:
            center=median(v for _,v in exclusive[:-2])
            validation=[v for _,v in exclusive[-2:]]
            # Neither holdout nor later mixed bands can influence the candidate.
            cutoff=exclusive[-2][0]
            training_pool=sum(unit_prices[:cutoff])/cutoff
            candidate=1+max(-.05,min(.05,(training_pool/center-1)/3))
            if all(abs(training_pool/candidate-x)<abs(training_pool-x) for x in validation):
                adjustment*=candidate
        drift=sustained_shift(costs,100)
        # A drift signal changes uncertainty. Point corrections still need
        # the independent validation above; do not count a recent swing twice.
        if ratios:
            diagnostics.append([slug,window,round(sum(abs(v-1) for v in ratios)*100/len(ratios)),drift])
        factor=max(8500,min(11500,round(adjustment*10000)))
        # At fixed allowance the count varies inversely with unit cost.
        results.append([slug,window,len(ratios),factor,spread80([abs(1/v-1) for v in ratios])])
    history["checks"]=results[:128]
    history["diagnostics"]=diagnostics[:128]


def forecast_stats(state,meta,window,effort=None):
    if ref:=quota_reference(state):
        return dict(checks=0,factor=10000,margin=5000,
                    source=quota_reference_label(state,ref).split(" · ")[0],confidence="低")
    h=(state or {}).get("history") or {}
    target=window*(meta.get("effective_context_window_percent") or 100)//100
    if effort:
        # The blended backtest did not validate any one effort level.
        local=(state or {}).get("profiles",{}).get((meta["slug"],target,effort))
        recent=local and local["n"]>=PROFILE_MIN and local.get("period",7)==7 and 0<=time()-local.get("last",0)<CACHE_TTL
        return dict(checks=0,factor=10000,margin=max(h.get("scatter",0),3000 if recent else 5000),
                    source="同强度估算" if recent else "同档样本有限",confidence="低")
    checks,scale,spread=0,10000,0
    for model,w,count,factor,width in h.get("checks",()):
        if model==meta["slug"] and w==target:
            checks,scale,spread=count,factor,width
            break
    local=(state or {}).get("profiles",{}).get((meta["slug"],target))
    if local and local["n"]<PROFILE_MIN:
        pooled=state["profiles"].get((meta["slug"],None))
        if pooled and pooled["n"]>=PROFILE_MIN:local=None
    recent=local and 0<=time()-local.get("last",0)<CACHE_TTL
    if not recent or local.get("period",7)!=7:scale=10000
    strong=bool(recent and local.get("period",7)==7 and local["n"]>=100 and checks>=4 and h.get("span",0)>=4
                and (time()-state.get("history_at",state["at"]))<6*3600 and not cached_quota(state))
    err,drift=next(((err,d) for name,w,err,d in h.get("diagnostics",())
                    if name==meta["slug"] and w==target),(None,0))
    if not local:checks,spread,err,drift=0,0,None,0
    margin=prediction_width(spread,h.get("scatter",0),2500 if strong and not drift else
                            4000 if recent and checks>=3 else 5000)
    label=("跨档推算" if (state or {}).get("profiles",{}).get((meta["slug"],None)) else "参考推算") if not local else (
        "样本较旧" if not recent else "样本有限" if not strong else "同档回测")
    return dict(checks=checks,factor=scale,margin=margin,source=label,error=err,drift=drift,
                confidence="中" if strong and margin<=3000 and not drift else "低")


def request_stats(state,meta,window,sample,effort,manual=False):
    """Use one confidence assessment for the card, row tooltip and trial."""
    matched=(sample or {}).get("effort")
    stats=forecast_stats(state,meta,window,matched)
    mixed=effort and effort!=matched
    if manual or mixed or (sample and (sample["model"]!=meta["slug"]
                                       or sample.get("period",7)!=7 or sample.get("prior_plan"))):
        stats.update(confidence="低",margin=max(5000,stats["margin"]))
    if mixed:
        # Mixed-effort backtests do not validate the requested effort.
        stats.update(source="综合参考",checks=0,error=None,drift=0)
    return stats


def forecast_bounds(capacity,margin):
    """Use the displayed whole count in the panel, tooltip and calculator."""
    n=int(capacity)
    if n==0 and capacity>0:return 0,1
    return n*(10000-margin)//10000,(n*(10000+margin)+9999)//10000


def range_text(n,info):
    lower,upper=forecast_bounds(n,info["margin"])
    source=tr(info["source"])
    if info["source"]=="同档回测":source+=tr(" {0} 组").format(info["checks"])
    return tr("参考范围 {0:,}–{1:,} 次  ·  可信度{2}  ·  {3}").format(lower,upper,tr(info["confidence"]),source)


def forecast_factor(state,meta,window,effort=None):
    return Fraction(forecast_stats(state,meta,window,effort)["factor"],10000)


def fit(points,used,prices,plan=None,*,asof=None,selected=None,verify_short=True):
    # Only complete consecutive percentage bands. Exclude both partial edges.
    bands={}
    last=None
    entered=late=0
    before_gap=None
    peak=-1
    ordered=sorted(((i,p) for i,p in enumerate(points) if asof is None or 0<=asof-p[0]<CACHE_TTL),
                   key=lambda row:row[1][0])
    participants=set()
    for pos,(index,point) in enumerate(ordered):
        ts,pct,m,a,b,c=point[:6]
        source=point[6] if len(point)>6 else None
        if pct is not None and pct==int(pct):
            # A repeated run after a rollback must not count the same quota
            # bands twice. Live calibration only accepts the latest run.
            # Concurrent conversations may return a few readings one point
            # behind near a boundary. Only tolerate a bounded overlap of two
            # already observed bands, never a missing or repeated full run.
            overlap=(last is not None and pct==last-1 and pct in bands and ts-entered<=60)
            if overlap and source is not None:
                # A busy client can finish dozens of calls in one minute. A
                # delayed reading must be this stream's first at the boundary.
                # For dense bursts require prompt confirmation by another
                # upper reading and cap the overlap at 10% of the lower band.
                overlap=source not in participants
                if overlap and (late>=4 or len(bands[last])>10):
                    overlap=(len(bands[pct])-late>=max(40,10*(late+1)) and
                             any(p[1]==last and p[0]-ts<=10 for _,p in ordered[pos+1:pos+4]))
            elif overlap:
                # Unattributed legacy readings retain the smaller safety bound.
                overlap=late<4 and len(bands[last])<=10
            if overlap:
                late+=1
            elif last!=pct:
                if last is not None and (pct<last or (asof is not None and pct>last+1)):
                    # A rollback can never supply overlapping support or a repeated band.
                    before_gap=(ts,last) if pct==last+2 and last==peak else None
                    bands.clear()
                peak=max(peak,pct)
                last,entered,late=pct,ts,0
                participants.clear()
            if source is not None:participants.add(source)
            bands.setdefault(int(pct),[]).append((index,m,a,b,c))
    if not 0<=used<100 or int(used)!=used:return
    if asof is not None and last is not None and last>used:return
    # A gap may be another device or an unattributed session. Never bridge it.
    # Try each complete run in descending order, dropping both partial edges.
    high=int(used)
    while high>=(3 if asof is not None else 5):
        if high not in bands:
            if asof is not None and high<int(used):return
            high-=1
            continue
        low=high
        while low-1 in bands and high-low<11:
            low-=1
        span=high-low-1
        samples=[v for p in range(low+1,high) for v in bands[p]]
        if span>=4 and len(samples)>=20:break
        if asof is not None:
            if span>=2 and len(samples)>=40:break
            # One dense, fully bounded point can be checked against a separate
            # same-cycle run. Never train on the missing level or either edge.
            if (verify_short and span==1 and len(samples)>=100 and last==high==used
                    and before_gap and low==before_gap[1]+2):break
            return
        high=low-1
    else:return
    totals={}
    for _,slug,a,b,c in samples:
        if not slug:return
        values=totals.setdefault(slug,[0,0,0])
        values[0]+=a
        values[1]+=b
        values[2]+=c
    # Keep the original price units for single-model history. For a mixture, convert
    # each group to common plan units once, before adding it to the calibration.
    mixed=len(totals)>1
    price=Fraction(0)
    for key,(a,b,c) in totals.items():
        rate=rule(prices,key,False)[0]
        if not rate:return
        cost=((a-b)*rate[0]+b*rate[1]+c*rate[2])/1000000
        price+=Fraction(cost)/Fraction(included(prices,key,{"plan":plan or "未知"})) if mixed else Fraction(cost)
    slug="mixed" if mixed else next(iter(totals))
    inp,cache,out=map(sum,zip(*totals.values()))
    if price<=0:return
    h=dict(model=slug,span=span,n=len(samples),inp=inp,cache=cache,out=out,price=price)
    if span==1:
        boundary,level=before_gap
        prior=fit([row for row in points if row[0]<boundary],level,prices,plan,
                  asof=asof,verify_short=False)
        if not prior or prior["span"]<4 or prior["n"]<100 or prior["bands"][1]!=level:return
        def unit_cost(run):
            factor=included(prices,run["model"],{"plan":plan or "未知"})
            return run["price"]/(run["span"]*Fraction(factor))
        # Reject if normalized costs differ by more than 30% in either direction.
        a,b=unit_cost(h),unit_cost(prior)
        if max(a,b)*10>min(a,b)*13:return
    if selected is not None:selected.extend(row[0] for row in samples)
    if asof is not None:h["bands"]=(low,high)
    return h

def other_pro_tier(state,source_plan):
    tier=plan_key(source_plan)
    return tier in PRO_USAGE and tier!=plan_key(state["plan"])


def _counter_stream(key):
    # Only the per-scan file ordinal is needed. Never persist conversation IDs.
    return key[0] if isinstance(key,tuple) and len(key)==2 and type(key[0])==int else None


def previous_week_reference(state,events,prices,now):
    """Fit one independently observed weekly cycle. Exclude the new cycle."""
    reset=pro_week_reset(state)
    if reset is None or getattr(events,"incomplete",False):return None
    weeks={}
    for ts,scope,plan,limit,key,model,_,_,a,b,c,limits,*_ in events:
        if (scope!=state["scope"] or limit not in (None,"codex") or not 0<=now-ts<WEEK_SECONDS
                or ts>=reset-WEEK_SECONDS or plan_key(plan) not in PRO_USAGE):
            continue
        for window in (limits.get("primary"),limits.get("secondary")):
            if not isinstance(window,dict) or window.get("window_minutes")!=10080:continue
            until=window.get("resets_at")
            level=window.get("used_percent")
            if (valid_cache_number(until,10**11) and until-WEEK_SECONDS<=ts<until<reset-1
                    and valid_cache_number(level,100)):
                weeks.setdefault((plan,until),{}).setdefault(key,(ts,level,model,a,b,c,_counter_stream(key)))
                break
    # Group ±1 second around the most observed fixed reset, as in the live
    # fit. Do not chain neighboring stamps or count a cumulative key twice.
    cycles={}
    for plan,until in sorted(weeks,key=lambda key:len(weeks[key]),reverse=True):
        if (plan,until) not in weeks:continue
        points=weeks.pop((plan,until))
        for offset in (-1,1):
            for key,point in weeks.pop((plan,until+offset),{}).items():
                if until-WEEK_SECONDS<=point[0]<until:
                    points[key]=min(points.get(key,point),point,key=lambda x:x[0])
        cycles[plan,until]=points
    # Prefer a previous cycle of the current plan. Never join quota bands
    # from separate resets or different tiers.
    def order(item):
        (plan,_),points=item
        return plan==state["plan"],max(row[0] for row in points.values())
    for (plan,until),points in sorted(cycles.items(),key=order,reverse=True):
        ordered=sorted(points.values(),key=lambda row:row[0])
        while ordered and ordered[-1][1]==100:ordered.pop()
        if not ordered:continue
        end,used,*_=ordered[-1]
        indices=[]
        measured=fit(ordered,used,prices,plan,asof=end,selected=indices,verify_short=False)
        if not measured or measured["span"]<4 or measured["n"]<100:continue
        stamp=max(ordered[i][0] for i in indices)
        measured.pop("bands")
        return dict(source_plan=plan_key(plan),source_reset=until,at=stamp,history=measured,
                    target_plan=state["plan"],target_reset=reset)


def history(state,events=None):
    reset=None
    minutes=10080
    if not state["blocked"] and len(state["windows"])==1:
        name,left,stamp=state["windows"][0]
        duration={"每周":10080,"5 小时":300,"每日":1440}.get(name)
        if duration and stamp and stamp>time() and left<=97:
            reset,minutes=stamp,duration
    usage,points,records=[],[],[]
    now=time()
    state.pop("calibration_gap",None)
    state.pop("history_at",None)
    state.pop("quota_reference",None)
    observed,seen=set(),set()
    prior_observed,prior_usage=set(),[]
    pro=verified_pro_plan(state)
    expected=state.get("scope")
    if events is None:events=usage_events()
    prices=load_prices()
    state["tasks"]=events.completed(state,prices,now) if isinstance(events,UsageLog) else []
    state["prior_tasks"]=events.completed(state,prices,now,prior_plan=True) if pro and isinstance(events,UsageLog) else []
    for ts,scope,plan,limit,key,model,w,used,a,b,c,limits,*detail in events:
        if not expected or scope!=expected or limit not in (None,"codex") or not 0<=now-ts<WEEK_SECONDS:continue
        own=plan==state["plan"]
        if not own and not (pro and other_pro_tier(state,plan)):continue
        samples,counters=(usage,observed) if own else (prior_usage,prior_observed)
        if key not in counters and type(w)==int and type(used)==int and 0<used<=w and c<w:
            counters.add(key)
            samples.append((ts,model,w,used,a,b,c,*detail))
        if not own:continue
        if not reset or key in seen or not reset-minutes*60<=ts<reset:continue
        window=next((v for v in (limits.get("primary"),limits.get("secondary"))
                     if isinstance(v,dict) and v.get("window_minutes")==minutes
                     and valid_cache_number(v.get("resets_at")) and same_reset(name,v["resets_at"],reset)
                     and v["resets_at"]-minutes*60<=ts<v["resets_at"]),None)
        if not window or not valid_cache_number(window.get("used_percent"),100):continue
        seen.add(key)
        level=window["used_percent"]
        points.append((ts,level,model,a,b,c,_counter_stream(key)))
        records.append((ts,level,model,w if type(w)==int and w>0 else None,a,b,c))
    # Supplementary counters cannot furnish a balance, calibration or tasks.
    # Prefer a counter already attributed by the live scan over a copied one.
    if expected and isinstance(events,UsageLog) and not state.get("local_only"):
        for ts,scope,plan,key,model,w,used,a,b,c,*detail in events.extra_samples:
            if scope!=expected or key in observed or key in prior_observed or not 0<=ts<=now:continue
            own=plan==state["plan"]
            if not own and not (pro and other_pro_tier(state,plan)):continue
            if type(w)!=int or type(used)!=int or not 0<used<=w or c>=w:continue
            samples,counters=(usage,observed) if own else (prior_usage,prior_observed)
            counters.add(key)
            samples.append((ts,model,w,used,a,b,c,*detail))
    state["profiles"]=usage_profiles(usage,asof=now)
    state["prior_profiles"]=usage_profiles(prior_usage,asof=now)
    state["samples_scanned"]=True
    selected=[]
    h=fit(points,100-left,prices,state["plan"],asof=now,selected=selected) if reset else None
    if not h:
        # A successful scan that exposes a gap is different from a failed scan.
        if points:state["calibration_gap"]=True
        if ref:=previous_week_reference(state,events,prices,now):
            state["quota_reference"]=ref
        return
    _,high=h.pop("bands")
    h["end_level"]=high
    h["cycle_reset"]=reset
    training=[records[i] for i in selected]
    state["history_at"]=max(row[0] for row in training)
    backtest_windows(training,h,prices,state["plan"])
    return h


def short_tokens(n):
    for scale,suffix in ((10**9,"B"),(10**6,"M"),(1000,"K")):
        if n>=scale:return f"{n/scale:,.2f}"+suffix
    return str(int(n))

def included(prices,slug,state):
    if slug=="mixed":return Decimal(1)
    # Business Standard and Premium include usage. Metered and Enterprise seats
    # have their own agreements. Pro 500's Codex ID is promax.
    if plan_key(state["plan"]) not in ("pro","prolite","promax","plus","team","selfservebusinessprolite"):
        return Decimal(1)
    v=prices.get(slug,{}).get("included_factor",1)
    return Decimal(str(v)) if type(v) in (int,Decimal) and 0<v<=100 else Decimal(1)

def auto_pct(state,prices,slug,price):
    if per_point:=quota_per_point(state,prices):
        return display_decimal(Fraction(price)/(per_point*Fraction(included(prices,slug,state))))


def mean_task(state):
    h=reference(state)
    inp,cache,out=h.get("weighted",(h["inp"],h["cache"],h["out"]))
    return [f"{inp/h['n']/1000:.3f}",f"{100*cache/max(1,inp):.2f}",
            f"{out/h['n']/1000:.3f}","1","0","0"]


def meter(state):
    if not state:return tr("正在读取套餐…")
    if quota_expired(state):return tr("额度待刷新")
    if state.get("signed_out"):return tr("未登录套餐账号")
    if state.get("ambiguous"):return tr("账号待核验")
    if not state["windows"] and not state["blocked"]:
        return tr("正在读取额度…") if state.get("pending") else tr("未获取额度")
    value="   ·   ".join(tr("{0}剩余 {1:g}%").format(period_label(name),left) for name,left,_ in state["windows"])
    if state["blocked"]:value=tr("存在额度限制")
    return (tr("缓存  ·  ") if cached_quota(state) else "")+value


def details(state):
    if not state:return tr("正在读取额度和本机样本…")
    items=[plan_caption(state)]
    if state["windows"] or state["blocked"]:
        stamp=datetime.fromtimestamp(state["at"])
        items.append(stamp.strftime(tr("%m-%d %H:%M 缓存") if cached_quota(state) else tr("%H:%M 更新")))
    if state.get("failed"):
        when=datetime.fromtimestamp(state["retry_at"]).strftime("%H:%M")
        items.append(tr("额度刷新失败，{0} 重试").format(when))
    elif state.get("scanning") and not uncertain(state):items.append(tr("正在读取本机用量…"))
    elif state.get("pending") or (state.get("cached") and not state.get("superseded")):items.append(tr("额度更新中…"))
    if state.get("local_only"):items.append(tr("本机样本，账号待核验"))
    if state.get("cache_error"):items.append(tr("缓存写入失败，已显示本次查询结果"))
    if state.get("old_samples") or (_has_samples(state) and state.get("failed")):
        items.append(datetime.fromtimestamp(state["samples_at"]).strftime(tr("样本 %m-%d %H:%M")))
    for label,left,reset in state["windows"]:
        if reset and reset>time():
            items.append(period_label(label)+" "+datetime.fromtimestamp(reset).strftime("%m-%d %H:%M")+tr(" 重置"))
    if not state["windows"] and not state["blocked"] and not state.get("signed_out"):items.append(tr("可手填周期剩余"))
    lines=["   ·   ".join(items)]
    if state["extra"]:lines.append(_extra_label(state["extra"]))
    h=state.get("history")
    if ref:=quota_reference(state):
        source=PLAN_NAMES[ref["source_plan"]]
        stamp=datetime.fromtimestamp(ref["at"]).strftime("%m-%d %H:%M")
        sample=ref["history"]
        lines.append(tr("{0} 参考 · {1} · {2:,} 次请求 / {3} 个百分点").format(source,stamp,sample["n"],sample["span"]))
    elif not h and state.get("calibration_gap") and state["windows"] and not state["blocked"]:
        lines.append(tr("已读 {0} 轮任务，连续额度样本不足。刷新后重试，或手动校准。").format(len(state.get('tasks',()))))
    if h and state["windows"] and not quota_expired(state) and (state["windows"][0][2] or 0)>time():
        name=tr("多模型") if h["model"]=="mixed" else h["model"].removeprefix("gpt-").replace("-"," ").title()
        stamp=state.get("history_at",state["at"])
        if h["span"]==1:
            prefix=tr("低可信 · 缺口后独立校准")+datetime.fromtimestamp(stamp).strftime(" %H:%M")
        elif "checks" in h:
            prefix=(tr("短样本") if h["span"]<4 else tr("校准至"))+datetime.fromtimestamp(stamp).strftime(" %m-%d %H:%M")
        else:
            prefix=tr("沿用 ")+datetime.fromtimestamp(stamp).strftime("%H:%M")+tr(" 校准") if stamp<state["at"] else tr("校准样本")
        lines.append(tr("{0}  ·  {1}  ·  {2:,} 次请求消耗 {3} 个百分点").format(prefix,name,h["n"],h["span"]))
    return chr(10).join(lines)
