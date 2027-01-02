"""RO boss forecast. All datetimes are JST-aware; probabilities are model estimates."""
import datetime as datetime_module
from functools import lru_cache

JST = datetime_module.timezone(datetime_module.timedelta(hours=9))
DELTA = datetime_module.timedelta

def parse_dt(value):
    if isinstance(value, datetime_module.datetime):
        d=value
    else:
        d=datetime_module.datetime.fromisoformat(str(value))
    return d.replace(tzinfo=JST) if d.tzinfo is None else d.astimezone(JST)

def spawn_percent(elapsed, minimum, maximum):
    """User-defined score: 0 before min; 10 at min; 50 at midpoint; 100 at max."""
    if elapsed < minimum:
        return 0.0
    if minimum == maximum:
        return 100.0
    midpoint=(minimum+maximum)/2
    if elapsed <= midpoint:
        return 10.0+40.0*(elapsed-minimum)/(midpoint-minimum)
    if elapsed < maximum:
        return 50.0+50.0*(elapsed-midpoint)/(maximum-midpoint)
    return 100.0

def cdf(elapsed, minimum, maximum):
    return spawn_percent(elapsed,minimum,maximum)/100.0

def conditional(elapsed, minimum, maximum, absent_elapsed=None):
    current=cdf(elapsed,minimum,maximum)
    if absent_elapsed is None or absent_elapsed < minimum:
        return current
    base=cdf(absent_elapsed,minimum,maximum)
    if base>=1.0:
        return None
    return max(0.0,min(1.0,(current-base)/(1.0-base)))

def declining_percent(elapsed, maximum):
    """10 percentage points per 10 minutes after maximum, floor 10."""
    return max(10.0,100.0-(elapsed-maximum))

def maintenance_windows(start, end, exceptions=()):
    """Regular Tuesday 10-15; overrides replace that week's Tuesday.

    `kind=holiday` on a Tuesday moves the window to Wednesday.
    `kind=override` or `rescheduled` specifies exact start/end and replaces
    the regular maintenance in that ISO week. `kind=extra` adds a window.
    """
    start=parse_dt(start);end=parse_dt(end)
    byweek={};extras=[];holidays=set()
    for row in exceptions:
        kind=str(row.get('kind') or 'override').lower()
        try:
            a=parse_dt(row['start_at']);b=parse_dt(row['end_at'])
        except (ValueError,KeyError,TypeError):continue
        if kind=='holiday':
            holidays.add(a.date());continue
        if b<=a:continue
        if kind in ('extra','emergency','臨時'):
            extras.append((a,b))
        else:
            # A Wednesday override replaces the Tuesday in the same ISO week.
            monday=a.date()-DELTA(days=a.weekday())
            byweek[monday]=(a,b)
    monday=(start.date()-DELTA(days=start.weekday()))-DELTA(days=7)
    last=end.date()+DELTA(days=7)
    result=list(extras)
    while monday<=last:
        if monday in byweek:
            result.append(byweek[monday])
        else:
            tuesday=monday+DELTA(days=1)
            actual=tuesday+DELTA(days=1) if tuesday in holidays else tuesday
            a=datetime_module.datetime.combine(actual,datetime_module.time(10),JST)
            result.append((a,a+DELTA(hours=5)))
        monday+=DELTA(days=7)
    return sorted([(a,b) for a,b in result if a<=end and b>=start])

def in_maintenance(t, exceptions=()):
    t=parse_dt(t)
    return any(a<=t<b for a,b in maintenance_windows(t-DELTA(days=2),t+DELTA(days=2),exceptions))

def _adjust_estimate_for_maintenance(estimated_at, maintenance):
    """Move an inferred kill inside a maintenance window to its end."""
    estimated_at=parse_dt(estimated_at)
    windows=maintenance_windows(estimated_at-DELTA(days=2), estimated_at+DELTA(days=2), maintenance)
    for start,end in windows:
        if start<=estimated_at<end:
            return end,True
    return estimated_at,False


def _advance_cycles(anchor, target, maximum, maintenance):
    """Repeat inferred kills until target. At the 10% boundary keep 10%; reset on the next 10-minute tick.

    If a kill estimate was shifted to maintenance end, reset at that end.
    """
    cycles=0
    pending=False
    for _ in range(100000):
        raw=anchor+DELTA(minutes=maximum+90)
        estimate,shifted=_adjust_estimate_for_maintenance(raw,maintenance)
        # The supplied timeline displays 10% at raw and starts the next
        # cycle on the following 10-minute tick.
        if not shifted:
            estimate=raw+DELTA(minutes=10)
        if target<estimate:
            pending=target>=raw
            return anchor,cycles,pending
        anchor=estimate
        cycles+=1
    raise ValueError('Too many estimated cycles; check respawn time and date range')


# Mean survival times (minutes) are INITIAL ASSUMPTIONS, not observed game statistics.
SURVIVAL_HALF_LIFE = {'very_high':15.0, 'high':45.0, 'normal':120.0,
                      'low':360.0, 'very_low':1440.0}

@lru_cache(maxsize=500000)
def _uniform_cdf(age, lo, hi):
    if lo==hi:return float(age>=lo)
    return max(0.0,min(1.0,(age-lo)/(hi-lo)))

def _step(waiting, alive, minutes, lo, hi, half_life, kill_allowed):
    """Probability mass over waiting ages plus currently alive state."""
    next_wait={};spawned=0.0
    for age,mass in waiting.items():
        before=_uniform_cdf(age,lo,hi)
        after=_uniform_cdf(age+minutes,lo,hi)
        chance=(after-before)/(1-before) if before<1 else 1.0
        chance=max(0.0,min(1.0,chance))
        spawned+=mass*chance
        remaining=mass*(1-chance)
        if remaining>1e-12:
            key=round(age+minutes,5)
            next_wait[key]=next_wait.get(key,0.0)+remaining
    alive+=spawned
    if kill_allowed:
        killed=alive*(1-2**(-minutes/half_life))
        alive-=killed
        next_wait[0.0]=next_wait.get(0.0,0.0)+killed
    return next_wait,alive

def _advance(waiting,alive,start,end,lo,hi,half_life,maintenance):
    # Build maintenance intervals once, not twice for each ten-minute step.
    windows=maintenance_windows(start-DELTA(days=2),end+DELTA(days=2),maintenance)
    cursor=start; wi=0
    while cursor<end:
        while wi<len(windows) and windows[wi][1]<=cursor:wi+=1
        nxt=min(cursor+DELTA(minutes=10),end)
        if wi<len(windows):
            a,b=windows[wi]
            if cursor<a<nxt:nxt=a
            if cursor<b<nxt:nxt=b
        midpoint=cursor+(nxt-cursor)/2
        blocked=wi<len(windows) and windows[wi][0]<=midpoint<windows[wi][1]
        waiting,alive=_step(waiting,alive,(nxt-cursor).total_seconds()/60,
                            lo,hi,half_life,not blocked)
        cursor=nxt
    return waiting,alive

def _next_spawn_peak(waiting,alive,now,lo,hi,half_life,maintenance):
    """Find the 60-minute future interval with the most expected spawn events.
    This is a model-based peak window, not a confidence interval.
    """
    w=dict(waiting);a=alive
    horizon=max(24*60,hi*3,round(half_life*3))
    horizon=min(horizon,7*24*60)
    start=now;end=now+DELTA(minutes=horizon)
    windows=maintenance_windows(start-DELTA(days=2),end+DELTA(days=2),maintenance)
    bins=[];wi=0;cursor=start
    while cursor<end:
        while wi<len(windows) and windows[wi][1]<=cursor:wi+=1
        nxt=min(cursor+DELTA(minutes=10),end)
        if wi<len(windows):
            mstart,mend=windows[wi]
            if cursor<mstart<nxt:nxt=mstart
            if cursor<mend<nxt:nxt=mend
        duration=(nxt-cursor).total_seconds()/60
        spawn_mass=0.0;next_w={}
        for age,mass in w.items():
            before=_uniform_cdf(age,lo,hi);after=_uniform_cdf(age+duration,lo,hi)
            chance=max(0.0,min(1.0,(after-before)/(1-before))) if before<1 else 1.0
            spawn_mass+=mass*chance
            remainder=mass*(1-chance)
            if remainder>1e-12:
                key=round(age+duration,5);next_w[key]=next_w.get(key,0)+remainder
        a+=spawn_mass
        midpoint=cursor+(nxt-cursor)/2
        blocked=wi<len(windows) and windows[wi][0]<=midpoint<windows[wi][1]
        if not blocked:
            killed=a*(1-2**(-duration/half_life));a-=killed
            next_w[0.0]=next_w.get(0.0,0.0)+killed
        w=next_w;bins.append((cursor,nxt,spawn_mass));cursor=nxt
    if not bins:return None,None
    # Compare rolling one-hour intervals (six ten-minute bins).
    best=(-1,None,None)
    j=0;rolling=0.0
    for i in range(len(bins)):
        until=bins[i][0]+DELTA(hours=1)
        while j<len(bins) and bins[j][0]<until:
            rolling+=bins[j][2];j+=1
        if rolling>best[0]:best=(rolling,bins[i][0],min(until,end))
        rolling-=bins[i][2]
    return best[1],best[2]

def latest_maintenance_end(t, maintenance):
    """Latest maintenance end before t, using configured exceptions."""
    windows=maintenance_windows(t-DELTA(days=15),t,maintenance)
    ends=[end for start,end in windows if end<=t]
    return max(ends) if ends else None


def predict(place, events, t=None, maintenance=()):
    """Estimated probability boss is alive NOW, accounting for other players.

    Spawn is uniform within the configured min/max. After spawning, the
    time until an unobserved kill is exponential with a configurable half-life.
    Kills reset the respawn clock; observed presence/absence condition state.
    """
    t=parse_dt(t or datetime_module.datetime.now(JST))
    lo=int(place['min_min']);hi=int(place['max_min'])
    if lo<0 or hi<lo:raise ValueError('Invalid respawn range')
    popularity=place.get('popularity') or 'normal'
    half_life=SURVIVAL_HALF_LIFE.get(popularity,SURVIVAL_HALF_LIFE['normal'])
    records=sorted(((parse_dt(e['at']),e) for e in events if int(e['place_id'])==int(place['id'])),
                   key=lambda pair:(pair[0],pair[1].get('id',0)))
    records=[(at,e) for at,e in records if at<=t]
    waiting={};alive=0.0;cursor=None;last_anchor=None;last_kind='不明';observed=False
    window_anchor=None;last_real_kill=None
    maintenance_end=latest_maintenance_end(t,maintenance)
    # A maintenance-end estimate is used only if no recorded kill/absence
    # exists after that maintenance. This is a planning assumption, not proof.
    later_records=[e for at,e in records if maintenance_end and at>=maintenance_end and e['kind'] in ('kill','absent')]
    if maintenance_end and not later_records:
        cursor=maintenance_end;alive=1.0;waiting={};last_kind='メンテナンス'
        window_anchor=maintenance_end-DELTA(minutes=hi)
    for x,e in records:
        if maintenance_end and not later_records and x<maintenance_end:continue
        if cursor is not None and x>cursor:
            waiting,alive=_advance(waiting,alive,cursor,x,lo,hi,half_life,maintenance)
        kind=e['kind']
        if kind=='kill':
            waiting={0.0:1.0};alive=0.0;last_anchor=x;window_anchor=x;last_real_kill=x;observed=True
            last_kind='討伐'
        elif kind=='seen':
            # Confirmed alive at the observation instant.
            waiting={};alive=1.0;observed=True;last_kind='出現'
            # Confirmed present: treat this instant as the latest possible
            # spawn time, then forecast a *future* next respawn using the
            # configured median survival time as the estimated kill delay.
            window_anchor=x+DELTA(minutes=half_life)
        elif kind=='absent':
            # Condition on absence; no fabricated exact kill time.
            total=sum(waiting.values())
            if total>1e-10:
                waiting={age:mass/total for age,mass in waiting.items()}
            else:
                # No plausible waiting state: use an explicitly estimated kill.
                waiting={0.0:1.0}
            alive=0.0;observed=True;last_kind='不在'
            # The exact other-player kill time is unknown; use observation
            # as a conservative reference for the next spawn window.
            window_anchor=x
        cursor=x
    if cursor is None:
        return dict(prob=None,earliest=None,latest=None,status='討伐・確認履歴なし',inferred=False,
                    maintenance=in_maintenance(t,maintenance),confidence='unknown',
                    popularity=popularity,half_life_min=half_life)
    if t>cursor:
        if t-cursor>DELTA(days=30):
            # After a long unobserved period, use a 30-day approximation.
            cursor=t-DELTA(days=30);waiting={0.0:1.0};alive=0.0
        waiting,alive=_advance(waiting,alive,cursor,t,lo,hi,half_life,maintenance)
    # A confirmed kill anchors its original respawn window until its maximum.
    fixed=(last_real_kill is not None and last_kind=='討伐'
           and t<=last_real_kill+DELTA(minutes=hi))
    prob=max(0.0,min(100.0,alive*100.0))
    if fixed:
        earliest=(last_real_kill+DELTA(minutes=lo)).isoformat(timespec='seconds')
        latest=(last_real_kill+DELTA(minutes=hi)).isoformat(timespec='seconds')
        window_mode='confirmed'
        patrol_at=last_real_kill+DELTA(minutes=hi if popularity in ('normal','low','very_low') else lo)
    else:
        window_mode='likely_alive' if prob>=70 else 'possible' if prob>=30 else 'predicted'
        # If likely alive NOW, showing a future respawn date is misleading.
        # The dashboard should recommend checking now, not fabricate a future date.
        if prob>=70:
            earliest=latest=None
        else:
            peak_start,peak_end=_next_spawn_peak(waiting,alive,t,lo,hi,half_life,maintenance)
            earliest=peak_start.isoformat(timespec='seconds') if peak_start else None
            latest=peak_end.isoformat(timespec='seconds') if peak_end else None
        patrol_at=None
    # Badge only for the immediately upcoming cycle anchored by an actual kill.
    # Once the maximum respawn time has passed, this is no longer a known cycle.
    patrol_due=bool(last_real_kill and last_kind=='討伐'
                    and t>=last_real_kill+DELTA(minutes=hi if popularity in ('normal','low','very_low') else lo)
                    and t<last_real_kill+DELTA(minutes=hi+lo)
                    and not in_maintenance(t,maintenance))
    return dict(prob=round(max(0,min(100,alive*100)),1),earliest=earliest,latest=latest,
                  status='現在存在確率（推定）：'+last_kind,inferred=False,
                  maintenance=in_maintenance(t,maintenance),confidence='estimated',
                  popularity=popularity,half_life_min=half_life,window_mode=window_mode,patrol_at=patrol_at.isoformat(timespec='seconds') if patrol_at else None,patrol_due=patrol_due)
